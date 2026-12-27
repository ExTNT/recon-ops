package app

import (
	"context"
	"errors"
	"fmt"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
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
		// Use the inserted IDs directly. Only recurring differences need to
		// search the history. Returning all occurrence rows makes a partial
		// segment an error even when a constraint is changed in a migration.
		return pg.One(ctx, t, `with staged as (
 insert into stage_diff(attempt_id,key,kind,reasons,a,b)
 select $1,key,kind,reasons,a,b from jsonb_to_recordset($2::jsonb) x(key text,kind text,reasons text[],a jsonb,b jsonb)
 returning key,kind,reasons
), created as (
 insert into recon_case(scope_id,business_date,key,kind,reasons,due)
 select $3,$4::text::date,key,kind,reasons,(select deadline from batch where id=$5) from staged
 on conflict (scope_id,business_date,key,kind,reasons) do nothing returning id,key
), linked as (
 insert into case_occurrence(case_id,attempt_id,key)
 select coalesce(n.id,(select h.id from recon_case h where h.scope_id=$3 and h.business_date=$4::text::date
 and h.key=s.key and h.kind=s.kind and h.reasons=s.reasons)),$1,s.key
 from staged s left join created n using(key) returning case_id
)
 update attempt set progress=progress+$6,
 new_cases=new_cases+case
   when (select count(*) from created)=$6 then $6
   else (select count(*) from linked l where
    (select h.id from case_occurrence o join candidate k on k.attempt_id=o.attempt_id
     join report h on h.candidate_id=k.id where o.case_id=l.case_id limit 1) is null)
 end
 where id=$1 and (select count(*) from linked)=$6 and lease_until>clock_timestamp()`, l.Attempt, payload, l.Scope, l.Date, l.Batch, len(rows))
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
	controls := pg.JSON(res.Controls)
	err := d.Tx(ctx, func(t pgx.Tx) error {
		x, e := l.Guard(ctx, d, t)
		if e != nil {
			return e
		}
		s := res.Summary
		if !s.Conserved || res.Digest == "" || res.ContentDigest == "" || !reconcile.ValidAmountControls(res.Controls) {
			return &reconcile.Error{Code: "INVARIANT_FAILED"}
		}
		if e = pg.One(ctx, t, `update attempt set state='SUCCEEDED',finished_at=clock_timestamp() where id=$1 and progress=$2 and lease_until>clock_timestamp()`, l.Attempt, s.Different+s.OnlyA+s.OnlyB); e != nil {
			return e
		}
		// One bounded statement even for a multi-currency snapshot. Validate
		// the difference side independently of the source declarations.
		var inserted int
		e = t.QueryRow(ctx, `with stored as (
 insert into control_total(attempt_id,unit,amount_a,amount_b,delta)
 select $1,c.key,c.a,c.b,c.delta
 from jsonb_to_recordset($2::jsonb) as c(kind text,key text,unit text,a numeric,b numeric,
 diff_a numeric,diff_b numeric,delta numeric)
 where c.kind='AMOUNT' and c.unit='MINOR' and c.a>=0 and c.b>=0
 and c.diff_a between 0 and c.a and c.diff_b between 0 and c.b
 and c.a-c.b=c.delta and c.diff_a-c.diff_b=c.delta returning 1)
 select count(*) from stored`, l.Attempt, controls).Scan(&inserted)
		if e != nil {
			return e
		}
		if inserted != len(res.Controls) {
			return &reconcile.Error{Code: "INVARIANT_FAILED"}
		}
		if _, e = t.Exec(ctx, `insert into candidate(batch_id,attempt_id,artifact,digest,content_digest,summary,version,expected_current_report_id)
 values($1,$2,$3,$4,$5,$6::jsonb,$7,$8)`, l.Batch, l.Attempt, path, res.Digest, res.ContentDigest, pg.JSON(s), x.Version, x.Current); e != nil {
			return e
		}
		if e = pg.One(ctx, t, `update batch set state='REVIEW_PENDING',version=version+1,error_code=null where id=$1`, l.Batch); e != nil {
			return e
		}
		if _, e = t.Exec(ctx, `update alert set state='CLOSED' where scope_id=$1 and business_date=$2::text::date
			and object_key='worker' and code in ('RESOURCE_LIMIT','STORAGE_ERROR','CANCELLED','LEASE_LOST') and closed_at is null`, l.Scope, l.Date); e != nil {
			return e
		}
		return pg.Audit(ctx, t, l.Scope, "worker", pg.Token(), "SEALED", pg.Object{
			"attempt_id": l.Attempt, "digest": res.Digest, "result": s.Result, "sort_peak_bytes": res.SortPeakBytes,
		})
	})
	var pe *pgconn.PgError
	if errors.As(err, &pe) && pe.Code == "23514" && (pe.ConstraintName == "candidate_controls" || pe.ConstraintName == "sealed_currency_set") {
		return &reconcile.Error{Code: "INVARIANT_FAILED"}
	}
	return err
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
