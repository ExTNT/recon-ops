package integration

import (
	"errors"
	"fmt"
	"net/http/httptest"
	"os"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"recon/internal/app"
	"recon/internal/delivery"
	"recon/internal/publish"
	"recon/internal/store/pg"
)

// Use the actual incident SQL under its owner role. Substitutions are fixed
// test arguments. The operator entry point separately verifies authorization.
func interruptedDispatch(t *testing.T, d *pg.DB, c client) {
	t.Helper()
	ctx := t.Context()
	var key string
	must(t, d.QueryRow(ctx, "select artifact from candidate c join report r on c.id=r.candidate_id where r.id=3").Scan(&key))
	path := d.C.Root + "/reports/" + key
	must(t, os.Rename(path, path+".offline"))
	for i := 1; i <= 4; i++ {
		if i > 1 {
			_, err := d.Exec(ctx, "update outbox set next_at=now() where report_id=3")
			must(t, err)
		}
		must(t, delivery.Dispatch(ctx, d))
		if i < 4 {
			count(t, d, fmt.Sprintf("outbox where report_id=3 and tries=%d and state='PENDING' and next_at>now()", i), 1)
		}
	}
	count(t, d, "outbox where report_id=3 and tries=4 and state='UNKNOWN'", 1)
	count(t, d, "delivery where report_id=3", 0)
	count(t, d, "day_control where current_report_id=3 and frozen", 1)
	count(t, d, "receipt", 2)
	// Withdrawal must not erase an unresolved delivery or make the signed
	// operator reconciliation impossible by removing the current pointer.
	c.call("OPS", "reports/3/withdrawals", M{"reason": "withdraw", "version": 1}, "", 200)
	rejected := c.call("REVIEWER", "withdrawals/1/approve", M{"reason": "pending investigation", "version": 1}, "", 409)
	if rejected["code"] != "DELIVERY_REVIEW_REQUIRED" {
		t.Fatalf("ambiguous dispatch response: %v", rejected["code"])
	}
	count(t, d, "withdrawal where report_id=3 and state='PENDING'", 1)
	count(t, d, "approval where object_type='withdrawal'", 0)
	count(t, d, "day_control where current_report_id=3 and frozen", 1)
	count(t, d, "outbox where report_id=3 and state='UNKNOWN'", 1)
	t.Log("UNKNOWN prevented withdrawal without losing the delivery or pending request")
	must(t, os.Rename(path+".offline", path))
	owner := d
	if os.Getenv("RECON_TEST_SOCKET") != "" {
		cfg := d.C
		cfg.DSN = strings.Replace(cfg.DSN, "user=recon_app", "user=recon_owner", 1)
		var e error
		owner, e = pg.Open(ctx, cfg)
		must(t, e)
		defer owner.Close()
	} else {
		_, err := d.Exec(ctx, "reset role")
		must(t, err)
		defer func() { _, err := d.Exec(ctx, "set role recon_app"); must(t, err) }()
	}
	sql := func(query string) { _, err := owner.Exec(ctx, query); must(t, err) }
	sql("update system_gate set frozen=true")
	var version string
	must(t, owner.QueryRow(ctx, "select version::text from day_control where current_report_id=3").Scan(&version))
	review := func(file, change, decision string, ok bool) {
		raw, e := os.ReadFile("../../deploy/backup/" + file + ".sql")
		must(t, e)
		cmd := strings.ReplaceAll(string(raw), "\n\n", "\n")
		for k, v := range map[string]string{"instance": d.C.Instance, "scope": scope, "day": day, "version": version, "outbox_id": "3", "report_id": "3", "recipient": "RECIPIENT", "tries": "4", "change": change, "decision": decision, "evidence": "case-doc", "operator": "operator", "reviewer": "independent"} {
			cmd = strings.ReplaceAll(cmd, ":'"+k+"'", "'"+v+"'")
		}
		// The two fixed psql scripts contain simple statements. Run each
		// under the same connection, including explicit BEGIN/COMMIT.
		conn, err := owner.Acquire(ctx)
		must(t, err)
		defer conn.Release()
		for part := range strings.SplitSeq(cmd, ";") {
			if strings.TrimSpace(part) == "" {
				continue
			}
			_, e = conn.Exec(ctx, part)
			if e != nil {
				break
			}
		}
		if ok {
			must(t, e)
			return
		}
		if e == nil {
			t.Fatal("unsafe decision accepted", file, decision)
		}
		var failure *pgconn.PgError
		if !errors.As(e, &failure) || failure.Code != "23514" {
			t.Fatal("unexpected review failure", e)
		}
		_, err = conn.Exec(ctx, "rollback")
		must(t, err)
	}
	review("review-day", "premature", "", false)
	review("review-outbox", "bad-delivery", "ALREADY_AVAILABLE", false)
	count(t, owner, "outbox where report_id=3 and state='UNKNOWN'", 1)
	review("review-outbox", "restore-key", "NO_DELIVERY", true)
	review("review-outbox", "restore-key", "NO_DELIVERY", false)
	count(t, owner, "audit_event where action='OUTBOX_REVIEWED' and request_id='restore-key'", 1)
	count(t, owner, "outbox where report_id=3 and state='PENDING' and tries=4", 1)
	review("review-day", "resolved", "", true)
	count(t, owner, "day_control where current_report_id=3 and not frozen", 1)
	count(t, owner, "system_gate where frozen", 1)
	count(t, owner, "receipt", 2)
	sql("update system_gate set frozen=false")
	t.Log("unavailable report: bounded retry, UNKNOWN, premature restart rejected, recovery reused original outbox without a new receipt")
}

// Exercise the transaction commit boundary and the ordering between a
// late signature and a correction. Never commit staged data on rollback.
func (c client) publicationBoundary(d *pg.DB) {
	t := c.t
	ctx := t.Context()
	correction := func(current int64) (int64, M) {
		preview := c.call("OPS", "replay-previews", M{"mode": "CORRECTION", "business_date": day}, "", 200)
		q := M{"reason": "recover", "business_date": day, "mode": "CORRECTION", "preview_id": preview["id"], "snapshot_id": preview["snapshot_id"], "expected_current_report_id": current}
		req := c.call("OPS", "replay-requests", q, "", 202)
		c.call("REVIEWER", fmt.Sprintf("replay-requests/%.0f/approve", req["id"]), M{"reason": "approved", "version": req["version"]}, "", 200)
		must(t, app.Work(ctx, d))
		var id int64
		must(t, d.QueryRow(ctx, "select c.id from candidate c join batch b on c.batch_id=b.id where b.state='REVIEW_PENDING'").Scan(&id))
		row := c.call("REVIEWER", fmt.Sprintf("candidates/%d", id), nil, "", 200)
		data := M{"reason": "review complete", "scope_id": scope}
		for _, k := range []string{"snapshot_id", "digest", "version", "expected_current_report_id"} {
			data[k] = row[k]
		}
		return id, data
	}
	id, b := correction(0)
	m := c.call("REVIEWER", fmt.Sprintf("candidates/%d/approve", id), b, "", 200)
	rid := int64(m["report_id"].(float64))
	must(t, delivery.Dispatch(ctx, d))
	var did int64
	must(t, d.QueryRow(ctx, "select id from delivery where report_id=$1", rid).Scan(&did))
	download := fmt.Sprintf("reports/%d/download", rid)
	c.call("RECIPIENT", download, nil, "", 200)
	id, b = correction(rid)
	abort := errors.New("abort immediately before commit")
	err := d.Tx(ctx, func(tx pgx.Tx) error {
		if err := d.Active(ctx, tx, scope); err != nil {
			return err
		}
		_, err := publish.Decide(ctx, tx, scope, "REVIEWER", publish.Binding{ID: id, Snapshot: int64(b["snapshot_id"].(float64)), Current: rid, Version: int64(b["version"].(float64)), Digest: b["digest"].(string), Reason: "transaction fault"}, true)
		if err != nil {
			return err
		}
		return abort
	})
	if !errors.Is(err, abort) {
		t.Fatalf("rollback injection: %v", err)
	}
	count(t, d, fmt.Sprintf("day_control where current_report_id=%d", rid), 1)
	count(t, d, "report", 4)
	count(t, d, "outbox", 4)
	count(t, d, fmt.Sprintf("approval where object_type='candidate' and object_id=%d", id), 0)
	c.call("RECIPIENT", download, nil, "", 200)
	t.Log("aborted publication preserved previous report, approvals and outbox")
	post := func(user, path string, body M) int {
		r := httptest.NewRequest("POST", "/v1/"+path, strings.NewReader(pg.JSON(body)))
		r.Header.Set("Authorization", "Bearer "+c.tokens[user])
		r.Header.Set("Idempotency-Key", pg.Token())
		w := httptest.NewRecorder()
		c.h.ServeHTTP(w, r)
		return w.Code
	}
	approve := fmt.Sprintf("candidates/%d/approve", id)
	receipt := M{"scope_id": scope, "report_id": rid, "delivery_id": did}
	var status [3]int
	if os.Getenv("RECON_TEST_SOCKET") != "" {
		start := make(chan struct{})
		done := make(chan struct{}, 3)
		for i, task := range []func() int{
			func() int { return post("REVIEWER", approve, b) },
			func() int { return post("ADMIN", approve, b) },
			func() int { return post("RECIPIENT", "receipts", receipt) },
		} {
			go func() { <-start; status[i] = task(); done <- struct{}{} }()
		}
		close(start)
		for range 3 {
			<-done
		}
	} else {
		status = [3]int{post("REVIEWER", approve, b), post("ADMIN", approve, b), post("RECIPIENT", "receipts", receipt)}
	}
	if !((status[0] == 200 && status[1] == 409) || (status[1] == 200 && status[0] == 409)) {
		t.Fatalf("double decision %+v", status)
	}
	switch status[2] {
	case 200:
		count(t, d, fmt.Sprintf("receipt where delivery_id=%d", did), 1)
		count(t, d, fmt.Sprintf("delivery where id=%d and state='ACKED'", did), 1)
	case 409:
		count(t, d, fmt.Sprintf("receipt where delivery_id=%d", did), 0)
		count(t, d, fmt.Sprintf("delivery where id=%d and state='FROZEN'", did), 1)
	default:
		t.Fatalf("receipt status %+v", status)
	}
	count(t, d, "report where state='CURRENT'", 1)
	count(t, d, "outbox", 5)
	count(t, d, fmt.Sprintf("approval where object_type='candidate' and object_id=%d", id), 1)
	c.call("RECIPIENT", download, nil, "", 404)
	t.Logf("two approval responses and late receipt response %v", status)
}

// Confirm a recovered database can be checked without granting writes or
// changing existing reports. A mismatched delivery must not look healthy.
func restoredRelationships(t *testing.T, d *pg.DB) {
	t.Helper()
	ctx := t.Context()
	raw, err := os.ReadFile("../../deploy/backup/relationships.sql")
	must(t, err)
	query := string(raw)
	var perfect bool
	must(t, d.QueryRow(ctx, query).Scan(&perfect))
	if !perfect {
		t.Fatal("consistent recovery set rejected")
	}
	abort := errors.New("end isolated corruption check")
	for _, mutation := range []string{
		"update day_control set published_cases=published_cases+1 where business_date='2026-12-18'",
		"update attempt set new_cases=new_cases-1 where id=(select min(id) from attempt where new_cases>0 and state='SUCCEEDED')",
	} {
		err = d.Tx(ctx, func(tx pgx.Tx) error {
			if e := pg.One(ctx, tx, mutation); e != nil {
				return e
			}
			if e := tx.QueryRow(ctx, query).Scan(&perfect); e != nil {
				return e
			}
			if perfect {
				return errors.New("corrupted case summary accepted")
			}
			return abort
		})
		if !errors.Is(err, abort) {
			t.Fatal(err)
		}
	}
	err = d.Tx(ctx, func(tx pgx.Tx) error {
		if e := pg.One(ctx, tx, "update outbox set state='FROZEN' where report_id=1 and state='SENT'"); e != nil {
			return e
		}
		if e := tx.QueryRow(ctx, query).Scan(&perfect); e != nil {
			return e
		}
		if perfect {
			return errors.New("orphaned delivery accepted")
		}
		return abort
	})
	if !errors.Is(err, abort) {
		t.Fatal(err)
	}
	must(t, d.QueryRow(ctx, query).Scan(&perfect))
	if !perfect {
		t.Fatal("recovery verification after rollback")
	}
	t.Log("recovery references verified and missing SENT outcome rejected")
}
