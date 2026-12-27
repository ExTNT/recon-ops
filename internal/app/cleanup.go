package app

import (
	"context"
	"fmt"
	"github.com/jackc/pgx/v5"
	"os"
	"path/filepath"
	"recon/internal/storage"
	"recon/internal/store/pg"
	"strconv"
	"strings"
)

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
		e = d.QueryRow(ctx, `select b.scope_id from attempt a join batch b on b.id=a.batch_id join input_snapshot i on i.id=b.snapshot_id join rule_version r on r.id=i.rule_id
 where a.id=$1 and a.state in ('LEASE_LOST','CANCELLED','FAILED') and a.lease_until<now()
 and (r.config->>'retention_days')::integer>0 and a.finished_at<now()-make_interval(days=>(r.config->>'retention_days')::integer)
 and not exists(select from candidate where attempt_id=a.id)`, id).Scan(&scope)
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
		path, e := storage.Join(root, name)
		if e != nil {
			return e
		}
		if e = d.Tx(ctx, func(t pgx.Tx) error {
			return pg.Audit(ctx, t, scope, "maintenance", pg.Token(), "REMOVE_EXPIRED_SCRATCH", pg.Object{"attempt": id})
		}); e != nil {
			return e
		}
		if e = os.RemoveAll(path); e != nil {
			return e
		}
		if e = storage.Sync(root); e != nil {
			return e
		}
	}
	return nil
}
