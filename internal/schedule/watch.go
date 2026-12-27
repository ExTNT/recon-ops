package schedule

import (
	"context"
	"time"

	"github.com/jackc/pgx/v5"
	"recon/internal/store/pg"
)

// Use only non-empty, conserved output produced by the running release.
// A different binary, an aborted attempt or a clock reversal is not a
// comparable observation. A large job has proportionally more weight.
const serviceSample = `with recent as (
    select (c.summary->>'count_a')::bigint+(c.summary->>'count_b')::bigint as n,
        (extract(epoch from a.finished_at-a.created_at)*1000000)::bigint as us
    from attempt a join candidate c on c.attempt_id=a.id and c.batch_id=a.batch_id
    where a.build=$1 and a.state='SUCCEEDED' and a.finished_at>a.created_at
      and a.finished_at between now()-interval '720 hours' and now()
      and c.summary->>'conserved'='true'
      and (c.summary->>'count_a')::bigint+(c.summary->>'count_b')::bigint>0
    order by a.finished_at desc,a.id desc limit 20
)
select count(*)::int, coalesce(sum(n),0)::bigint, coalesce(sum(us),0)::bigint,
       coalesce(min(us),0)::bigint from recent`

// Do not estimate work from attempt.progress: it only counts differences.
// Snapshot files supply the two input row counts, even on a correction.
const workSample = `with holding as (
    select greatest(now(),max(a.lease_until)) ready from attempt a join batch b on b.id=a.batch_id
    join day_control d using(scope_id,business_date) join scope s on s.id=b.scope_id
    where a.state='RUNNING' and a.lease_until>now()
      and (d.frozen or not s.enabled or d.target_revision<>b.revision)
)
select b.id,b.version,
 (select coalesce(sum(f.records),0)::bigint from snapshot_file sf
   join input_file f using(manifest_id,part_no) where sf.snapshot_id=b.snapshot_id),
 greatest(h.ready,case when b.state='QUEUED' then b.available_at else now() end),
 b.deadline,case when b.state='RUNNING' and a.state='RUNNING' and a.lease_until>now()
    then a.created_at end
from batch b join day_control d using(scope_id,business_date)
 join scope s on s.id=b.scope_id cross join holding h
 left join attempt a on a.batch_id=b.id and a.fence_token=b.fence_token
where b.state in ('RUNNING','QUEUED') and s.enabled and not d.frozen and d.target_revision=b.revision
order by b.id`

const recordForecast = `insert into batch_forecast(
 batch_id,batch_version,observed_at,build,input_rows,sample_count,history_rows,history_us,floor_us,
 projected_at,beyond_window,status)
select p.id,p.version,now(),$2,p.input_rows,$3,$4,$5,$6,p.projected_at,p.beyond_window,p.status
from jsonb_to_recordset($1::jsonb) as p(id bigint,version bigint,input_rows bigint,
 projected_at timestamptz,beyond_window boolean,status text)
on conflict(batch_id) do update set
 (batch_version,observed_at,build,input_rows,sample_count,history_rows,history_us,floor_us,
 projected_at,beyond_window,status)=
 (excluded.batch_version,excluded.observed_at,excluded.build,excluded.input_rows,excluded.sample_count,
 excluded.history_rows,excluded.history_us,excluded.floor_us,excluded.projected_at,
 excluded.beyond_window,excluded.status)
where batch_forecast.observed_at<=excluded.observed_at`

const deadlineSignals = `insert into alert(scope_id,business_date,code,object_key)
select b.scope_id,b.business_date,case when f.status='OVERDUE' then 'BATCH_OVERDUE' else 'BATCH_AT_RISK' end,
 b.id::text from batch_forecast f join batch b on b.id=f.batch_id and b.version=f.batch_version
where f.observed_at=now() and f.status in ('AT_RISK','OVERDUE') and b.state in ('QUEUED','RUNNING')
order by b.id
on conflict(scope_id,business_date,code,object_key) where closed_at is null
 do update set last_seen=clock_timestamp()`

const recoverSignals = `update alert a set state='CLOSED'
from batch b left join batch_forecast f on f.batch_id=b.id and f.batch_version=b.version
where a.scope_id=b.scope_id and a.business_date=b.business_date and a.object_key=b.id::text
 and a.code='BATCH_AT_RISK' and a.closed_at is null
 and (b.state not in ('QUEUED','RUNNING')
      or (f.observed_at=now() and f.status='ON_TIME')
      or (b.deadline<now() and exists(
        select from alert late where late.scope_id=b.scope_id and late.business_date=b.business_date
        and late.object_key=b.id::text and late.code='BATCH_OVERDUE' and late.closed_at is null)))`

// Forecast observes the single worker queue in a separate short transaction.
// It never takes the claim lock, advances a scan watermark or changes a job.
// Multiple dispatch instances cannot publish competing snapshots.
func Forecast(parent context.Context, d *pg.DB) error {
	ctx, cancel := context.WithTimeout(parent, 12*time.Second)
	defer cancel()
	return d.Tx(ctx, func(t pgx.Tx) error {
		if _, err := t.Exec(ctx, "set transaction isolation level repeatable read"); err != nil {
			return err
		}
		if err := d.Gate(ctx, t); err != nil {
			return err
		}
		var now time.Time
		var locked bool
		if err := t.QueryRow(ctx, "select now(),pg_try_advisory_xact_lock(937542)").Scan(&now, &locked); err != nil || !locked {
			return err
		}
		rows, err := t.Query(ctx, workSample)
		if err != nil {
			return err
		}
		jobs, err := pgx.CollectRows(rows, func(r pgx.CollectableRow) (work, error) {
			var w work
			var start *time.Time
			err := r.Scan(&w.ID, &w.Version, &w.Rows, &w.Ready, &w.Deadline, &start)
			if start != nil {
				w.Started = *start
			}
			return w, err
		})
		if err != nil {
			return err
		}
		if len(jobs) > 0 {
			var b baseline
			if err := t.QueryRow(ctx, serviceSample, d.C.Version).Scan(&b.Samples, &b.Rows, &b.Micros, &b.Floor); err != nil {
				return err
			}
			estimates := project(now, b, jobs)
			for len(jobs) > 0 {
				n := min(len(jobs), 512)
				chunk := make([]projection, n)
				for i, w := range jobs[:n] {
					chunk[i] = estimates[w.ID]
				}
				if _, err := t.Exec(ctx, recordForecast, pg.JSON(chunk), d.C.Version, b.Samples, b.Rows, b.Micros, b.Floor); err != nil {
					return err
				}
				jobs = jobs[n:]
			}
			if _, err := t.Exec(ctx, deadlineSignals); err != nil {
				return err
			}
		}
		_, err = t.Exec(ctx, recoverSignals)
		return err
	})
}
