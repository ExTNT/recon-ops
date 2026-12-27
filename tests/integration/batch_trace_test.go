package integration

import (
	"errors"
	"fmt"
	"testing"

	"github.com/jackc/pgx/v5"
	"recon/internal/app"
	"recon/internal/schedule"
	"recon/internal/store/pg"
)

// Exercise real claims, failed attempts, takeovers and previously sealed snapshots.
// No clock in the browser is used for elapsed measurements.
func TestBatchTrace(t *testing.T) {
	ctx := t.Context()
	d, c, now, _, approve := calendarFixture(t, "recon_trace_test")
	approve("OPEN")
	place(t, d, "A")
	place(t, d, "B")
	scan := func() { t.Helper(); must(t, schedule.Scan(ctx, d, scope, now)) }
	sql := func(q string) { t.Helper(); _, err := d.Exec(ctx, q); must(t, err) }
	get := func(path string) M { t.Helper(); return c.call("OPS", path, nil, "", 200) }
	eq := func(row M, k string, v any) {
		t.Helper()
		if got, ok := row[k]; !ok || got != v {
			t.Fatalf("field %s (present=%t) got %v, want %v", k, ok, got, v)
		}
	}
	present := func(row M, keys ...string) {
		t.Helper()
		for _, k := range keys {
			if row[k] == nil {
				t.Fatalf("missing %s", k)
			}
		}
	}
	scan()
	sql("update batch set created_at=created_at-interval '5 seconds' where id=1")
	first := get("batches/1")
	for _, row := range []M{first, get("batches")["items"].([]any)[0].(M)} {
		eq(row, "scope_queued", float64(1))
		eq(row, "source_a_version", float64(1))
		eq(row, "source_b_version", float64(1))
		eq(row, "attempt_state", nil)
		eq(row, "last_failure_code", nil)
		eq(row, "lease_until", nil)
		present(row, "rule_id", "source_a_digest", "source_b_digest", "first_wait_ms", "snapshot_at")
		if row["first_wait_ms"].(float64) < 5000 {
			t.Fatal("wrong elapsed before first claim")
		}
		for _, k := range []string{"archive_key", "artifact", "manifest", "summary", "path", "trades"} {
			if _, ok := row[k]; ok {
				t.Fatalf("batch metadata includes %s", k)
			}
		}
	}
	lease, e := schedule.Claim(ctx, d)
	must(t, e)
	count(t, d, "attempt where created_at=heartbeat_at and lease_until=created_at+interval '90 seconds'", 1)
	running := get("batches/1")
	eq(running, "scope_queued", float64(0))
	eq(running, "attempt_state", "RUNNING")
	eq(running, "progress", float64(0))
	present(running, "attempt_started_at", "heartbeat_at", "lease_until", "first_wait_ms")
	must(t, lease.Fail(ctx, d, "STORAGE_ERROR", nil))
	retry := get("batches/1")
	eq(retry, "state", "QUEUED")
	eq(retry, "last_failure_code", "STORAGE_ERROR")
	eq(retry, "last_failure_no", float64(1))
	eq(retry, "lease_until", nil)
	present(retry, "last_failure_at", "available_at")
	sql("update batch set available_at=clock_timestamp() where id=1")
	_, e = schedule.Claim(ctx, d)
	must(t, e)
	renewed := get("batches/1")
	eq(renewed, "last_failure_code", "STORAGE_ERROR")
	eq(renewed, "attempt_no", float64(2))
	eq(renewed, "first_wait_ms", running["first_wait_ms"])
	sql("update attempt set lease_until=clock_timestamp()-interval '1 second' where attempt_no=2")
	eq(get("batches/1"), "lease_until", nil)
	must(t, app.Work(ctx, d))
	ready := get("batches/1")
	eq(ready, "state", "REVIEW_PENDING")
	eq(ready, "last_failure_code", "LEASE_LOST")
	eq(ready, "last_failure_no", float64(2))
	eq(ready, "attempt_no", float64(3))
	eq(ready, "attempt_state", "SUCCEEDED")
	eq(ready, "progress", float64(2))
	eq(ready, "lease_until", nil)
	eq(ready, "first_wait_ms", running["first_wait_ms"])
	count(t, d, "attempt a join attempt p on p.batch_id=a.batch_id and p.attempt_no=a.attempt_no-1 where p.finished_at<=a.created_at", 2)
	path := "batches/1/attempts?scope_id=TEST01&limit=1"
	next := ""
	for i, want := range []string{"SUCCEEDED", "LEASE_LOST", "FAILED"} {
		page := get(path + next)
		rows := page["items"].([]any)
		if len(rows) != 1 {
			t.Fatal("trace paged incorrectly")
		}
		item := rows[0].(M)
		eq(item, "state", want)
		eq(item, "attempt_no", float64(3-i))
		present(item, "created_at", "finished_at", "elapsed_ms", "wait_ms", "build", "progress")
		next = "&cursor=" + page["next_cursor"].(string)
	}
	if next != "&cursor=" {
		t.Fatal("unexpected extra attempts")
	}
	// Pre-upgrade takeovers could have used a transaction timestamp for
	// the new claim, before the recorded end. Do not invent a duration.
	sql("update attempt set finished_at=(select created_at+interval '1 second' from attempt where attempt_no=3) where attempt_no=2")
	eq(get(path)["items"].([]any)[0].(M), "wait_ms", nil)
	correction(t, d, "B", 2, nil)
	scan()
	second := get("batches/2")
	old := get("batches/1")
	eq(old, "target_revision", float64(2))
	eq(old, "scope_queued", float64(1))
	eq(old, "source_b_version", float64(1))
	eq(second, "source_a_version", float64(1))
	eq(second, "source_b_version", float64(2))
	eq(second, "source_a_digest", old["source_a_digest"])
	if second["source_b_digest"] == old["source_b_digest"] || second["snapshot_id"] == old["snapshot_id"] {
		t.Fatal("revisions not bound to original input")
	}
	for _, row := range []M{old, second} {
		for _, side := range []string{"a", "b"} {
			f := get(fmt.Sprintf("files/%.0f", row["source_"+side+"_id"]))
			eq(row, "source_"+side+"_digest", f["digest"])
			eq(row, "source_"+side+"_version", f["source_version"])
		}
	}
	// A transaction may have opened before a concurrent claim. Its grant
	// of the day lock is what orders cancellation or replacement.
	for i, action := range []string{"supersede", "cancel"} {
		must(t, d.Tx(ctx, func(tx pgx.Tx) error {
			if _, err := tx.Exec(ctx, "select now()"); err != nil {
				return err
			}
			l, err := schedule.Claim(ctx, d)
			if err != nil {
				return err
			}
			if action == "cancel" {
				var version int64
				if err := tx.QueryRow(ctx, "select version from batch where id=$1", l.Batch).Scan(&version); err != nil {
					return err
				}
				_, err = schedule.Cancel(ctx, tx, scope, l.Batch, version)
			} else {
				x, err := pg.Lock(ctx, tx, scope, day)
				if err != nil {
					return err
				}
				_, err = schedule.Queue(ctx, tx, x, l.Snapshot, "OPS", "Compare grant order", true)
				if err != nil {
					return err
				}
			}
			return err
		}))
		count(t, d, "attempt where state='CANCELLED' and finished_at>=created_at", i+1)
	}
	count(t, d, "batch b join attempt a on a.batch_id=2 where b.id=3 and b.created_at>=a.finished_at", 1)
	// An old request transaction must not extend a short-lived preview.
	// Use the socket clock for the interval, independent of the runner clock.
	must(t, d.Tx(ctx, func(tx pgx.Tx) error {
		var id int64
		if err := tx.QueryRow(ctx, `insert into replay_preview(scope_id,business_date,mode,snapshot_id,version,actor,expected_current_report_id,created_at)
			select b.scope_id,b.business_date,'CORRECTION',b.snapshot_id,x.version,'OPS',0,now()-interval '15 minutes'+interval '1 millisecond'
			from batch b join day_control x using(scope_id,business_date) where b.id=3 returning id`).Scan(&id); err != nil {
			return err
		}
		if _, err := tx.Exec(ctx, "select pg_sleep(0.025)"); err != nil {
			return err
		}
		proposal := schedule.Replay{Mode: "CORRECTION", Date: day, Reason: "Verify expiration", Preview: id, Snapshot: int64(second["snapshot_id"].(float64))}
		if _, err := schedule.Request(ctx, tx, scope, "OPS", "request", proposal); !errors.Is(err, pg.Conflict) {
			return fmt.Errorf("expired preview at the actual request time: expected conflict, got %v", err)
		}
		return nil
	}))
	count(t, d, "replay_request", 0)
	// Reject a preview with a timestamp in the future (clock rollback).
	must(t, d.Tx(ctx, func(tx pgx.Tx) error {
		var id int64
		if err := tx.QueryRow(ctx, `insert into replay_preview(scope_id,business_date,mode,snapshot_id,version,actor,expected_current_report_id,created_at)
			select b.scope_id,b.business_date,'CORRECTION',b.snapshot_id,x.version,'OPS',0,clock_timestamp()+interval '1 minute'
			from batch b join day_control x using(scope_id,business_date) where b.id=3 returning id`).Scan(&id); err != nil {
			return err
		}
		proposal := schedule.Replay{Mode: "CORRECTION", Date: day, Reason: "Verify clock rollback", Preview: id, Snapshot: int64(second["snapshot_id"].(float64))}
		if _, err := schedule.Request(ctx, tx, scope, "OPS", "request", proposal); !errors.Is(err, pg.Conflict) {
			return fmt.Errorf("future preview: expected conflict, got %v", err)
		}
		return nil
	}))
	count(t, d, "replay_request", 0)
	t.Log("Scope backlog, stable first wait, retry, lease loss, paginated timings, seal, B2 vs A1+B1 snapshots and cancellation order passed.")
}
