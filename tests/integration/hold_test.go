package integration

import (
	"context"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"recon/internal/app"
	"recon/internal/store/pg"
)

const changeHold = `select record_evidence_hold($1,$2,$3,nullif($4,''),$5,$6,$7)`

// Start cleanup while the placement is uncommitted. The cleanup must see
// the newly committed hold after it obtains its scope lock.
func testEvidenceHolds(t *testing.T, runtime *pg.DB, path string) {
	t.Helper()
	ctx, cancel := context.WithTimeout(t.Context(), 20*time.Second)
	defer cancel()
	cfg := runtime.C
	cfg.DSN = strings.Replace(cfg.DSN, "user=recon_app", "user=recon_owner", 1)
	d, err := pg.Open(ctx, cfg)
	must(t, err)
	defer d.Close()
	var initial int
	must(t, d.QueryRow(ctx, "select count(*) from evidence_hold").Scan(&initial))
	request := func(id, release string) []any {
		return []any{d.C.Instance, scope, id, release, "operatorA", "reviewerB", pg.Hash(id + "-" + release)}
	}
	tx, err := d.Pool.Begin(ctx)
	must(t, err)
	defer tx.Rollback(ctx)
	var state string
	var pid int
	must(t, tx.QueryRow(ctx, "select pg_backend_pid()").Scan(&pid))
	must(t, tx.QueryRow(ctx, changeHold, request("case1", "")...).Scan(&state))
	if state != "HELD" {
		t.Fatal(state)
	}
	done := make(chan error, 1)
	go func() { done <- app.Cleanup(ctx, runtime, true) }()
	for {
		select {
		case err := <-done:
			t.Fatalf("cleanup did not wait for the pending hold: %v", err)
		case <-ctx.Done():
			t.Fatal("did not observe lock contention")
		case <-time.After(10 * time.Millisecond):
		}
		var blocked bool
		must(t, d.QueryRow(ctx, "select exists(select from pg_stat_activity where $1=any(pg_blocking_pids(pid)))", pid).Scan(&blocked))
		if blocked {
			break
		}
	}
	must(t, tx.Commit(ctx))
	must(t, <-done)
	_, err = os.Stat(path)
	must(t, err)
	change := func(id, release, want string) {
		t.Helper()
		must(t, d.QueryRow(ctx, changeHold, request(id, release)...).Scan(&state))
		if state != want {
			t.Fatalf("%s got %s", id, state)
		}
	}
	count(t, d, "audit_event where action='SCRATCH_CLEANUP_SKIPPED'", 1)
	count(t, d, "audit_event where action='REMOVE_EXPIRED_SCRATCH'", 0)
	change("case1", "", "RECORDED")
	change("case2", "", "HELD")
	count(t, d, "active_evidence_hold", 2)
	for _, args := range [][]any{
		{"wrong-instance", scope, "wrong1", "", "operatorA", "reviewerB", pg.Hash("wrong")},
		{d.C.Instance, scope, "same1", "", "operatorA", "OperatorA", pg.Hash("same")},
		{d.C.Instance, scope, "case1", "", "operatorA", "reviewerB", pg.Hash("mutated")},
		request("lost001", "missing"),
	} {
		if _, err = d.Exec(ctx, changeHold, args...); err == nil {
			t.Fatal("unsafe hold accepted")
		}
	}
	for _, stmt := range []string{"delete from evidence_hold", "update evidence_hold set reviewer='wrong'"} {
		if _, err = d.Exec(ctx, stmt); err == nil {
			t.Fatal("modified evidence history")
		}
	}
	for _, stmt := range []string{"insert into evidence_hold select * from evidence_hold where false", changeHold} {
		err = pgx.BeginFunc(ctx, d.Pool, func(t pgx.Tx) error {
			if _, err := t.Exec(ctx, "set local role recon_app"); err != nil {
				return err
			}
			var args []any
			if stmt == changeHold {
				args = request("unapproved", "case1")
			}
			_, err := t.Exec(ctx, stmt, args...)
			return err
		})
		if err == nil {
			t.Fatal("application changed a hold")
		}
	}
	change("lift1", "case1", "RELEASED")
	change("lift1", "case1", "RECORDED")
	count(t, d, "active_evidence_hold", 1)
	must(t, app.Cleanup(ctx, runtime, true))
	_, err = os.Stat(path)
	must(t, err)
	if _, err = d.Exec(ctx, changeHold, request("lift2", "lift1")...); err == nil {
		t.Fatal("release was released")
	}
	change("lift2", "case2", "RELEASED")
	count(t, d, "active_evidence_hold", 0)
	count(t, d, "evidence_hold", initial+4)
	count(t, d, "audit_event where action in ('EVIDENCE_HELD','EVIDENCE_RELEASED')", initial+4)
	t.Log("scope hold blocked concurrent cleanup, independent holds, immutable events, duplicate release and distinct authority checked")
}
