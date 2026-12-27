package integration

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"syscall"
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
	// A deferred failure aborts the transaction after rename, precisely
	// between the atomic directory transition and the physical removal.
	_, err = d.Exec(ctx, `create function interrupt_cleanup() returns trigger language plpgsql as $$
        begin raise exception 'interrupted cleanup commit'; end $$;
        create constraint trigger interrupt_cleanup after insert on audit_event deferrable initially deferred
        for each row when (new.action='SCRATCH_CLEANUP_DETACHED') execute function interrupt_cleanup()`)
	must(t, err)
	must(t, os.WriteFile(path+"/spill", []byte("terminal attempt"), 0600))
	if err = app.Cleanup(ctx, runtime, true); err == nil || !strings.Contains(err.Error(), "interrupted cleanup commit") {
		t.Fatalf("unexpected fault result %v", err)
	}
	_, err = d.Exec(ctx, "drop trigger interrupt_cleanup on audit_event; drop function interrupt_cleanup()")
	must(t, err)
	var req string
	must(t, d.QueryRow(ctx, "select request_id from audit_event where action='SCRATCH_CLEANUP_REQUESTED' order by id desc limit 1").Scan(&req))
	pending := filepath.Dir(path) + "/.cleanup-" + req
	data, err := os.ReadFile(pending + "/spill")
	must(t, err)
	if string(data) != "terminal attempt" {
		t.Fatal("lost detached evidence")
	}
	if _, err = os.Stat(path); !os.IsNotExist(err) {
		t.Fatal("old path not detached")
	}
	must(t, app.Cleanup(ctx, runtime, true))
	_, err = os.Stat(pending)
	must(t, err)
	change("case3", "", "HELD")
	if err = app.ResumeCleanup(ctx, runtime, req); err == nil {
		t.Fatal("resumed cleanup during a hold")
	}
	_, err = os.Stat(pending)
	must(t, err)
	change("lift3", "case3", "RELEASED")
	bad := pg.Token()
	wrong := filepath.Dir(path) + "/.cleanup-" + bad
	must(t, os.Mkdir(wrong, 0700))
	for _, token := range []string{"..", bad} {
		if err = app.ResumeCleanup(ctx, runtime, token); err == nil {
			t.Fatal("accepted unapproved interruption")
		}
	}
	must(t, os.Remove(wrong))
	// A different cleaner may still own the volume, and operator-visible
	// names may have been replaced before the incident review.
	dir, err := os.Open(filepath.Dir(path))
	must(t, err)
	must(t, syscall.Flock(int(dir.Fd()), syscall.LOCK_EX|syscall.LOCK_NB))
	if err = app.ResumeCleanup(ctx, runtime, req); err == nil {
		t.Fatal("concurrent cleanup allowed")
	}
	must(t, dir.Close())
	must(t, os.Rename(pending, wrong))
	must(t, os.Symlink(wrong, pending))
	if err = app.ResumeCleanup(ctx, runtime, req); err == nil {
		t.Fatal("followed pending symlink")
	}
	must(t, os.Remove(pending))
	must(t, os.Rename(wrong, pending))
	must(t, os.Mkdir(path, 0700))
	if err = app.ResumeCleanup(ctx, runtime, req); err == nil {
		t.Fatal("ambiguous old and pending directories")
	}
	must(t, os.Remove(path))
	must(t, os.Symlink(filepath.Dir(path)+"/attempt-2", pending+"/outside"))
	must(t, app.ResumeCleanup(ctx, runtime, req))
	if _, err = os.Stat(pending); !os.IsNotExist(err) {
		t.Fatal("detached directory not removed")
	}
	if err = app.ResumeCleanup(ctx, runtime, req); err == nil {
		t.Fatal("repeated completed recovery")
	}
	count(t, d, "audit_event where action='REMOVE_EXPIRED_SCRATCH'", 1)
	t.Log("interrupted commit kept files, protected against a later hold, explicit authenticated retry cleaned once")
	t.Log("scope hold blocked concurrent cleanup, independent holds, immutable events, duplicate release and distinct authority checked")
}
