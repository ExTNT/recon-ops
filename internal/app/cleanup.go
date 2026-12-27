package app

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"strings"

	"github.com/jackc/pgx/v5"
	"recon/internal/storage"
	"recon/internal/store/pg"
)

const expiredScratch = `select b.scope_id from attempt a join batch b on b.id=a.batch_id join input_snapshot i on i.id=b.snapshot_id join rule_version r on r.id=i.rule_id
 where a.id=$1 and a.state in ('LEASE_LOST','CANCELLED','FAILED') and a.lease_until<now()
 and (r.config->>'retention_days')::integer>0 and a.finished_at<now()-make_interval(days=>(r.config->>'retention_days')::integer)
 and not exists(select from candidate where attempt_id=a.id)
 and not exists(select from active_evidence_hold where scope_id=b.scope_id)`

// Cleanup only considers immutable terminal attempts, with no candidate and
// a positive approved retention interval. It never walks the reports volume.
func Cleanup(ctx context.Context, d *pg.DB, apply bool) error {
	root := filepath.Join(d.C.Root, "work")
	if e := storage.Check(root, d.C.Instance); e != nil {
		return e
	}
	entries, e := os.ReadDir(root)
	if e != nil {
		return e
	}
	for _, entry := range entries {
		name := entry.Name()
		if !entry.IsDir() || !strings.HasPrefix(name, "attempt-") {
			continue
		}
		id, e := strconv.ParseInt(strings.TrimPrefix(name, "attempt-"), 10, 64)
		if e != nil || id < 1 || name != fmt.Sprintf("attempt-%d", id) {
			continue
		}
		var scope string
		e = d.QueryRow(ctx, expiredScratch, id).Scan(&scope)
		if e == pgx.ErrNoRows {
			continue
		}
		if e != nil {
			return e
		}
		fmt.Printf("attempt=%d apply=%t\n", id, apply)
		if !apply {
			continue
		}
		req := pg.Token()
		detail := pg.Object{"attempt": id}
		if e = d.Tx(ctx, func(t pgx.Tx) error {
			return pg.Audit(ctx, t, scope, "maintenance", req, "SCRATCH_CLEANUP_REQUESTED", detail)
		}); e != nil {
			return e
		}

		// Keep a durable intent even if the process dies during removal.
		// Do not retry a transaction that may already have touched the disk.
		if e = pgx.BeginTxFunc(ctx, d.Pool, pgx.TxOptions{IsoLevel: pgx.ReadCommitted}, func(t pgx.Tx) error {
			if _, err := t.Exec(ctx, "select pg_advisory_xact_lock(724116,hashtext($1))", scope); err != nil {
				return err
			}
			// Take a new statement snapshot after waiting for a hold or release.
			var current string
			err := t.QueryRow(ctx, expiredScratch, id).Scan(&current)
			if err == pgx.ErrNoRows {
				return pg.Audit(ctx, t, scope, "maintenance", req, "SCRATCH_CLEANUP_SKIPPED", detail)
			}
			if err != nil {
				return err
			}
			if scope != current {
				return fmt.Errorf("scope changed for attempt %d", id)
			}
			if err = storage.Check(root, d.C.Instance); err != nil {
				return err
			}
			path, err := storage.Join(root, name)
			if err != nil {
				return err
			}
			st, err := os.Lstat(path)
			if os.IsNotExist(err) {
				return pg.Audit(ctx, t, scope, "maintenance", req, "SCRATCH_CLEANUP_SKIPPED", detail)
			}
			if err != nil {
				return err
			}
			if !st.IsDir() {
				return fmt.Errorf("unsafe scratch directory for attempt %d", id)
			}
			if err = os.RemoveAll(path); err != nil {
				return err
			}
			if err = storage.Sync(root); err != nil {
				return err
			}
			return pg.Audit(ctx, t, scope, "maintenance", req, "REMOVE_EXPIRED_SCRATCH", detail)
		}); e != nil {
			return e
		}
	}
	return nil
}
