package app

import (
	"context"
	"errors"
	"fmt"
	"github.com/jackc/pgx/v5"
	"log/slog"
	"os"
	"path/filepath"
	"recon/internal/reconcile"
	"recon/internal/report"
	"recon/internal/schedule"
	"recon/internal/storage"
	"recon/internal/store/pg"
	"strconv"
	"time"
)

// Each chunk prepares the identity and occurrence indexes. No staged case
// is visible to a reader until a report references its sealed attempt.
func Stage(ctx context.Context, d *pg.DB, l schedule.Lease, rows []reconcile.Difference) error {
	payload := pg.JSON(rows)
	return d.Tx(ctx, func(t pgx.Tx) error {
		if _, e := l.Guard(ctx, d, t); e != nil {
			return e
		}
		if _, e := t.Exec(ctx, `insert into stage_diff(attempt_id,key,kind,reasons,a,b)
 select $1,key,kind,reasons,a,b from jsonb_to_recordset($2::jsonb) x(key text,kind text,reasons text[],a jsonb,b jsonb)`, l.Attempt, payload); e != nil {
			return e
		}
		if _, e := t.Exec(ctx, `insert into recon_case(scope_id,business_date,key,kind,reasons,due)
 select $1,$2::text::date,key,kind,reasons,(select deadline from batch where id=$4)
 from jsonb_to_recordset($3::jsonb) x(key text,kind text,reasons text[]) on conflict do nothing`, l.Scope, l.Date, payload, l.Batch); e != nil {
			return e
		}
		if _, e := t.Exec(ctx, `insert into case_occurrence(case_id,attempt_id,key)
 select c.id,$1,c.key from jsonb_to_recordset($2::jsonb) x(key text,kind text,reasons text[]) join recon_case c using(key,kind,reasons)
 where c.scope_id=$3 and c.business_date=$4::text::date`, l.Attempt, payload, l.Scope, l.Date); e != nil {
			return e
		}
		return pg.One(ctx, t, `update attempt set progress=progress+$2 where id=$1 and lease_until>clock_timestamp()`, l.Attempt, len(rows))
	})
}
func Execute(ctx context.Context, d *pg.DB, l schedule.Lease) error {
	ctx, cancel := context.WithTimeout(ctx, 2*time.Hour)
	done := make(chan struct{})
	go func() {
		defer close(done)
		tick := time.NewTicker(20 * time.Second)
		defer tick.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-tick.C:
				if e := l.Renew(ctx, d); e != nil {
					cancel()
					return
				}
			}
		}
	}()
	defer func() { cancel(); <-done }()
	m := report.Meta{ScopeID: l.Scope, BusinessDate: l.Date, Revision: l.Revision, AttemptID: strconv.FormatInt(l.Attempt, 10), Build: d.C.Version, SnapshotID: strconv.FormatInt(l.Snapshot, 10)}
	e := d.QueryRow(ctx, `select a.archive_key,b.archive_key,a.digest,b.digest,s.rule_id::text from input_snapshot s join input_manifest a on a.id=s.a join input_manifest b on b.id=s.b where s.id=$1`, l.Snapshot).Scan(&m.DirA, &m.DirB, &m.DigestA, &m.DigestB, &m.RuleVersion)
	if e != nil {
		return e
	}
	for _, v := range []string{"archive", "work", "reports"} {
		if e = storage.Check(d.C.Root+"/"+v, d.C.Instance); e != nil {
			return e
		}
	}
	m.DirA = filepath.Join(d.C.Root, "archive", m.DirA)
	m.DirB = filepath.Join(d.C.Root, "archive", m.DirB)
	base := d.C.Root + "/work"
	free, ok := storage.Space(base)
	if !ok {
		return storage.ErrLimit
	}
	if _, ok = storage.Space(d.C.Root + "/reports"); !ok {
		return storage.ErrLimit
	}
	path := fmt.Sprintf("%s/%s/%d/%d", l.Scope, l.Date, l.Revision, l.Attempt)
	work := filepath.Join(base, "attempt-"+m.AttemptID)
	if e = os.Mkdir(work, 0700); e != nil {
		return e
	}
	defer os.Remove(work)
	opts := reconcile.Options{WorkDir: work, ChunkBytes: d.C.Chunk, DiskBytes: min(d.C.Disk, free/2), FanIn: 12}
	res, e := report.Create(ctx, d.C.Root+"/reports/"+path, m, opts, func(rows []reconcile.Difference) error { return Stage(ctx, d, l, rows) })
	if e != nil {
		return e
	}
	return Seal(ctx, d, l, path, res)
}
func Seal(ctx context.Context, d *pg.DB, l schedule.Lease, path string, res report.Result) error {
	return d.Tx(ctx, func(t pgx.Tx) error {
		x, e := l.Guard(ctx, d, t)
		if e != nil {
			return e
		}
		s := res.Summary
		if !s.Conserved || res.Digest == "" {
			return &reconcile.Error{Code: "INVARIANT_FAILED"}
		}
		if e = pg.One(ctx, t, `update attempt set state='SUCCEEDED',finished_at=clock_timestamp() where id=$1 and progress=$2 and lease_until>clock_timestamp()`, l.Attempt, s.Different+s.OnlyA+s.OnlyB); e != nil {
			return e
		}
		for _, v := range res.Controls {
			if _, e = t.Exec(ctx, `insert into control_total values($1,$2,$3::text::numeric,$4::text::numeric,$5::text::numeric)`, l.Attempt, v.Key, v.A, v.B, v.Delta); e != nil {
				return e
			}
		}
		if _, e = t.Exec(ctx, `insert into candidate(batch_id,attempt_id,artifact,digest,content_digest,summary,version,expected_current_report_id)
 values($1,$2,$3,$4,$5,$6::jsonb,$7,$8)`, l.Batch, l.Attempt, path, res.Digest, res.ContentDigest, pg.JSON(s), x.Version, x.Current); e != nil {
			return e
		}
		if e = pg.One(ctx, t, `update batch set state='REVIEW_PENDING',version=version+1 where id=$1`, l.Batch); e != nil {
			return e
		}
		return pg.Audit(ctx, t, l.Scope, "worker", pg.Token(), "SEALED", pg.Object{"attempt_id": l.Attempt, "digest": res.Digest, "result": s.Result})
	})
}
func Work(ctx context.Context, d *pg.DB) error {
	l, e := schedule.Claim(ctx, d)
	if e != nil {
		return e
	}
	started := time.Now()
	logger := slog.With("scope_id", l.Scope, "business_date", l.Date, "batch_id", l.Batch, "attempt_id", l.Attempt, "revision", l.Revision, "build", d.C.Version)
	if e = Execute(ctx, d, l); e != nil {
		code := reconcile.Code(e)
		if errors.Is(e, storage.ErrLimit) {
			code = "RESOURCE_LIMIT"
		}
		logger.Error("worker_failed", "error_code", code, "elapsed_ms", time.Since(started).Milliseconds())
		var detail *reconcile.Error
		errors.As(e, &detail)
		if fail := l.Fail(ctx, d, code, detail); fail != nil {
			return errors.Join(e, fail)
		}
	} else {
		logger.Info("candidate_ready", "elapsed_ms", time.Since(started).Milliseconds())
	}
	return e
}
