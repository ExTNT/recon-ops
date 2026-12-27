package app

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"syscall"

	"github.com/jackc/pgx/v5"
	"recon/internal/storage"
	"recon/internal/store/pg"
)

const expiredScratch = `select b.scope_id from attempt a join batch b on b.id=a.batch_id join input_snapshot i on i.id=b.snapshot_id join rule_version r on r.id=i.rule_id
 where a.id=$1 and a.state in ('LEASE_LOST','CANCELLED','FAILED') and a.lease_until<now()
 and (r.config->>'retention_days')::integer>0 and a.finished_at<now()-make_interval(days=>(r.config->>'retention_days')::integer)
 and not exists(select from candidate where attempt_id=a.id)
 and not exists(select from active_evidence_hold where scope_id=b.scope_id)`

var cleanupRequest = regexp.MustCompile(`^[0-9a-f]{64}$`)

const detachedPrefix = ".cleanup-"

// Cleanup only considers terminal attempts with no candidate beyond a
// positive approved retention interval. It never walks the reports volume.
func Cleanup(ctx context.Context, d *pg.DB, apply bool) error {
	return cleanScratch(ctx, d, apply, "")
}

// ResumeCleanup requires an explicit request. Normal sweeps never silently
// finish a removal interrupted by loss of the database or the host.
func ResumeCleanup(ctx context.Context, d *pg.DB, req string) error {
	if !cleanupRequest.MatchString(req) {
		return pg.Invalid
	}
	return cleanScratch(ctx, d, true, req)
}

type scratchVolume struct {
	*os.Root
	dir *os.File
	db  *pg.DB
}

func cleanScratch(ctx context.Context, d *pg.DB, apply bool, resume string) error {
	path := filepath.Join(d.C.Root, "work")
	if err := storage.Check(path, d.C.Instance); err != nil {
		return err
	}
	root, err := os.OpenRoot(path)
	if err != nil {
		return err
	}
	defer root.Close()
	dir, err := root.Open(".")
	if err != nil {
		return err
	}
	defer dir.Close()
	if apply {
		// No second process may mistake a directory being deleted for
		// an interruption. This lock is local to maintenance on this volume.
		if err = syscall.Flock(int(dir.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
			return err
		}
	}
	volume := scratchVolume{root, dir, d}
	if resume != "" {
		var id int64
		var scope string
		err = d.QueryRow(ctx, `select (detail->>'attempt')::bigint,scope_id
          from audit_event where actor='maintenance' and action='SCRATCH_CLEANUP_REQUESTED' and request_id=$1
          and not exists(select from audit_event where request_id=$1 and actor='maintenance'
              and action in ('SCRATCH_CLEANUP_SKIPPED','REMOVE_EXPIRED_SCRATCH'))`, resume).Scan(&id, &scope)
		if err != nil {
			return err
		}
		if id < 1 {
			return pg.Invalid
		}
		if _, err = root.Lstat(fmt.Sprintf("attempt-%d", id)); !os.IsNotExist(err) {
			return pg.Conflict
		}
		return volume.remove(ctx, id, scope, resume, true)
	}
	entries, err := dir.ReadDir(-1)
	if err != nil {
		return err
	}
	for _, entry := range entries {
		name := entry.Name()
		if !entry.IsDir() {
			continue
		}
		if req, ok := strings.CutPrefix(name, detachedPrefix); ok && cleanupRequest.MatchString(req) {
			fmt.Printf("pending_cleanup=%s manual_review=true\n", req)
			continue
		}
		suffix, ok := strings.CutPrefix(name, "attempt-")
		id, err := strconv.ParseInt(suffix, 10, 64)
		if !ok || err != nil || id < 1 || name != fmt.Sprintf("attempt-%d", id) {
			continue
		}
		var scope string
		err = d.QueryRow(ctx, expiredScratch, id).Scan(&scope)
		if err == pgx.ErrNoRows {
			continue
		}
		if err != nil {
			return err
		}
		fmt.Printf("attempt=%d apply=%t\n", id, apply)
		if apply {
			if err = volume.remove(ctx, id, scope, pg.Token(), false); err != nil {
				return err
			}
		}
	}
	return nil
}

func (v scratchVolume) remove(ctx context.Context, id int64, scope, req string, resume bool) error {
	detached := detachedPrefix + req
	name := fmt.Sprintf("attempt-%d", id)
	if resume {
		name = detached
	} else if _, err := v.Lstat(detached); !os.IsNotExist(err) {
		return pg.Conflict
	}
	before, err := v.Lstat(name)
	if err != nil {
		return err
	}
	if !before.IsDir() {
		return pg.Invalid
	}
	detail := pg.Object{"attempt": id}
	audit := func(t pgx.Tx, action string) error {
		return pg.Audit(ctx, t, scope, "maintenance", req, action, detail)
	}
	if !resume {
		// This intent survives even if the post-rename commit is lost.
		if err = v.db.Tx(ctx, func(t pgx.Tx) error { return audit(t, "SCRATCH_CLEANUP_REQUESTED") }); err != nil {
			return err
		}
	}
	// Only the atomic name change crosses the scope decision. No scan,
	// file transfer, recursive removal or filesystem sync under the DB lock.
	// Never replay a transaction that may have changed the directory name.
	authorized := false
	err = pgx.BeginTxFunc(ctx, v.db.Pool, pgx.TxOptions{IsoLevel: pgx.ReadCommitted}, func(t pgx.Tx) error {
		if _, err := t.Exec(ctx, "select pg_advisory_xact_lock(724116,hashtext($1))", scope); err != nil {
			return err
		}
		var current string
		err := t.QueryRow(ctx, expiredScratch, id).Scan(&current)
		if err == pgx.ErrNoRows {
			if resume {
				return pg.Frozen
			}
			return audit(t, "SCRATCH_CLEANUP_SKIPPED")
		}
		if err != nil {
			return err
		}
		if current != scope {
			return pg.Conflict
		}
		authorized = true
		if resume {
			return audit(t, "SCRATCH_CLEANUP_RESUMED")
		}
		if err = audit(t, "SCRATCH_CLEANUP_DETACHED"); err != nil {
			return err
		}
		return v.Rename(name, detached)
	})
	if err != nil || !authorized {
		return err
	}
	if err = v.dir.Sync(); err != nil {
		return err
	}
	after, err := v.Lstat(detached)
	if err != nil {
		return err
	}
	if !os.SameFile(before, after) || !after.IsDir() {
		return pg.Conflict
	}
	if err = ctx.Err(); err != nil {
		return err
	}
	if err = v.RemoveAll(detached); err != nil {
		return err
	}
	if err = v.dir.Sync(); err != nil {
		return err
	}
	return v.db.Tx(ctx, func(t pgx.Tx) error { return audit(t, "REMOVE_EXPIRED_SCRATCH") })
}
