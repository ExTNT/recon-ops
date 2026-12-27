package schedule

import (
	"context"
	"errors"
	"fmt"
	"github.com/jackc/pgx/v5"
	"recon/internal/calendar"
	"recon/internal/config"
	"recon/internal/ingest"
	"recon/internal/store/pg"
	"time"
)

// scan in bounded calendar windows. A gap commits an alert but no watermark beyond it.
func prebuild(ctx context.Context, d *pg.DB, s string, now time.Time) error {
	more := true
	for more {
		if e := d.Tx(ctx, func(t pgx.Tx) error {
			more = false
			if e := d.Active(ctx, t, s); e != nil {
				return e
			}
			var rule config.Rule
			var ver int64
			if e := t.QueryRow(ctx, `select rule_id,r.config from scope s join rule_version r on r.id=s.rule_id where s.id=$1 and enabled for share of s`, s).Scan(&ver, &rule); e != nil {
				return e
			}
			zone, e := time.LoadLocation(rule.Timezone)
			if e != nil {
				return e
			}
			if _, e = t.Exec(ctx, "insert into scan_cursor(scope_id) values($1) on conflict do nothing", s); e != nil {
				return e
			}
			var date string
			if e = t.QueryRow(ctx, `select greatest($2::text::date,coalesce(watermark-1,$2::text::date))::text from scan_cursor where scope_id=$1 for update`, s, rule.Start).Scan(&date); e != nil {
				return e
			}
			// Iterate calendar dates independently of offset transitions. Local
			// midnight may be repeated or not exist at all.
			start, e := time.Parse(time.DateOnly, date)
			if e != nil {
				return e
			}
			today, e := time.Parse(time.DateOnly, now.In(zone).Format(time.DateOnly))
			if e != nil {
				return e
			}
			end := today.AddDate(0, 0, 7).Format(time.DateOnly)
			for i := 0; start.Format(time.DateOnly) <= end; i++ {
				if i >= 90 {
					more = true
					break
				}
				date = start.Format(time.DateOnly)
				day, e := calendar.Resolve(rule, date)
				if e != nil {
					return pg.Alert(ctx, t, s, date, "MISSING_CALENDAR", "calendar", false)
				}
				if day.Open {
					// The calendar governs both sides until the first batch fixes a
					// snapshot. Preserve each intake status, including a side already
					// validated when a later approval temporarily closed this date.
					if _, e = t.Exec(ctx, `insert into day_control(scope_id,business_date) values($1,$2::text::date) on conflict do nothing`, s, date); e != nil {
						return e
					}
					if _, e = t.Exec(ctx, `insert into expected_delivery(scope_id,business_date,source,rule_id,arrival,deadline) select scope_id,$2::text::date,source,$3,$4,$5 from source where scope_id=$1 on conflict(scope_id,business_date,source,file_type) do update
 set retired=false,rule_id=excluded.rule_id,arrival=excluded.arrival,deadline=excluded.deadline
 where (expected_delivery.rule_id<>excluded.rule_id or expected_delivery.retired) and not exists
 (select 1 from day_control d where d.scope_id=$1 and d.business_date=$2::text::date and d.target_revision>0)`, s, date, ver, day.Arrival, day.Deadline); e != nil {
						return e
					}
				} else {
					if _, e = t.Exec(ctx, `update expected_delivery e set retired=true where e.scope_id=$1 and e.business_date=$2::text::date and not retired and not exists(select 1 from day_control d where d.scope_id=e.scope_id and d.business_date=e.business_date and d.target_revision>0)`, s, date); e != nil {
						return e
					}
					if _, e = t.Exec(ctx, `update alert set state='CLOSED',closed_at=now() where scope_id=$1 and business_date=$2::text::date and code='MISSING' and closed_at is null`, s, date); e != nil {
						return e
					}
				}
				if _, e = t.Exec(ctx, `update alert set state='CLOSED',closed_at=now() where scope_id=$1 and business_date=$2::text::date and code='MISSING_CALENDAR' and closed_at is null`, s, date); e != nil {
					return e
				}
				if _, e = t.Exec(ctx, `update scan_cursor set watermark=greatest(watermark,$2::text::date) where scope_id=$1`, s, date); e != nil {
					return e
				}
				start = start.AddDate(0, 0, 1)
			}
			return nil
		}); e != nil {
			return e
		}
	}
	return nil
}
func Snapshot(ctx context.Context, t pgx.Tx, x pg.Day) (int64, string, error) {
	var a, b, r int64
	var actor string
	e := t.QueryRow(ctx, `select a.id,b.id,s.rule_id,case when a.id>b.id then a.actor else b.actor end from scope s
 join lateral (select * from input_manifest where scope_id=s.id and business_date=$2::text::date and source='A' and state='VALIDATED' order by source_version desc limit 1) a on true
 join lateral (select * from input_manifest where scope_id=s.id and business_date=$2::text::date and source='B' and state='VALIDATED' order by source_version desc limit 1) b on true
 where s.id=$1 and s.enabled`, x.Scope, x.Date).Scan(&a, &b, &r, &actor)
	if e != nil {
		return 0, "", e
	}
	var id int64
	e = t.QueryRow(ctx, `select id from input_snapshot where scope_id=$1 and business_date=$2::text::date and a=$3 and b=$4 and rule_id=$5`, x.Scope, x.Date, a, b, r).Scan(&id)
	if errors.Is(e, pgx.ErrNoRows) {
		e = t.QueryRow(ctx, `insert into input_snapshot(scope_id,business_date,a,b,rule_id) values($1,$2::text::date,$3,$4,$5) returning id`, x.Scope, x.Date, a, b, r).Scan(&id)
		if e == nil {
			_, e = t.Exec(ctx, `insert into snapshot_file select $1,m.source,f.part_no,m.id from input_file f join input_manifest m on f.manifest_id=m.id where m.id in ($2,$3) order by m.source,f.part_no`, id, a, b)
		}
	}
	return id, actor, e
}
func Queue(ctx context.Context, t pgx.Tx, x pg.Day, snap int64, actor, reason string, force bool) (int64, error) {
	if x.Frozen {
		return 0, pg.Frozen
	}
	if x.Revision > 0 {
		var old, id int64
		if e := t.QueryRow(ctx, `select id,snapshot_id from batch where scope_id=$1 and business_date=$2::text::date and revision=$3 for update`, x.Scope, x.Date, x.Revision).Scan(&id, &old); e != nil {
			return 0, e
		}
		if !force && snap == old {
			return id, nil
		}
		if _, e := t.Exec(ctx, `update batch set state='SUPERSEDED',version=version+1 where id=$1 and state in ('QUEUED','RUNNING','REVIEW_PENDING')`, id); e != nil {
			return 0, e
		}
		if _, e := t.Exec(ctx, `update attempt set state='CANCELLED',finished_at=now() where batch_id=$1 and state='RUNNING'`, id); e != nil {
			return 0, e
		}
	}
	if e := pg.One(ctx, t, `update day_control set target_revision=target_revision+1,version=version+1 where scope_id=$1 and business_date=$2::text::date and version=$3`, x.Scope, x.Date, x.Version); e != nil {
		return 0, e
	}
	var id int64
	e := t.QueryRow(ctx, `insert into batch(scope_id,business_date,revision,snapshot_id,actor,reason,deadline)
 select scope_id,business_date,$3,$4,$5,$6,deadline from expected_delivery where scope_id=$1 and business_date=$2::text::date and source='A' and not retired returning id`, x.Scope, x.Date, x.Revision+1, snap, actor, reason).Scan(&id)
	if e == nil {
		e = pg.Audit(ctx, t, x.Scope, actor, pg.Token(), "QUEUED", pg.Object{"batch_id": id, "revision": x.Revision + 1, "snapshot_id": snap})
	}
	return id, e
}
func Scan(ctx context.Context, d *pg.DB, scope string, now time.Time) error {
	rows, e := d.Query(ctx, `select id from scope where enabled and ($1='' or id=$1) order by id`, scope)
	if e != nil {
		return e
	}
	scopes, e := pgx.CollectRows(rows, pgx.RowTo[string])
	if e != nil {
		return e
	}
	if scope != "" && len(scopes) == 0 {
		return pg.Missing
	}
	var result error
	for _, s := range scopes {
		if e = scanScope(ctx, d, s, now); e != nil {
			result = errors.Join(result, fmt.Errorf("scan %s: %w", s, e))
		}
	}
	return result
}
func scanScope(ctx context.Context, d *pg.DB, s string, now time.Time) error {
	if e := prebuild(ctx, d, s, now); e != nil {
		return e
	}
	if e := ingest.Scan(ctx, d, s); e != nil {
		return e
	}
	rows, e := d.Query(ctx, `select d.business_date::text from day_control d where scope_id=$1 and not frozen and exists(select from expected_delivery e where e.scope_id=d.scope_id and e.business_date=d.business_date and not e.retired) and
 (target_revision=0 or exists(select 1 from input_manifest m join batch b on b.scope_id=m.scope_id and b.business_date=m.business_date and b.revision=d.target_revision join input_snapshot i on b.snapshot_id=i.id where m.scope_id=d.scope_id and m.business_date=d.business_date and m.state='VALIDATED' and m.id>case when m.source='A' then i.a else i.b end)) order by business_date`, s)
	if e != nil {
		return e
	}
	dates, e := pgx.CollectRows(rows, pgx.RowTo[string])
	if e != nil {
		return e
	}
	for _, date := range dates {
		if e = d.Tx(ctx, func(t pgx.Tx) error {
			if e := d.Active(ctx, t, s); e != nil {
				return e
			}
			x, e := pg.Lock(ctx, t, s, date)
			if e != nil || x.Frozen {
				return e
			}
			snap, actor, e := Snapshot(ctx, t, x)
			if errors.Is(e, pgx.ErrNoRows) {
				return nil
			}
			if e != nil {
				return e
			}
			_, e = Queue(ctx, t, x, snap, actor, "SCAN", false)
			return e
		}); e != nil {
			return e
		}
	}
	return d.Tx(ctx, func(t pgx.Tx) error {
		if e := d.Active(ctx, t, s); e != nil {
			return e
		}
		if _, e := t.Exec(ctx, `insert into alert(scope_id,business_date,code,object_key)
 select scope_id,business_date,'MISSING',source from expected_delivery where scope_id=$1 and not retired and state<>'VALIDATED' and arrival<$2 on conflict(scope_id,business_date,code,object_key) where closed_at is null do update set last_seen=clock_timestamp()`, s, now); e != nil {
			return e
		}
		if _, e := t.Exec(ctx, `insert into alert(scope_id,business_date,code,object_key)
 select scope_id,business_date,'BATCH_OVERDUE',id::text from batch where scope_id=$1 and state in ('RUNNING','QUEUED','REVIEW_PENDING') and deadline<$2 on conflict do nothing`, s, now); e != nil {
			return e
		}
		if _, e := t.Exec(ctx, `update alert a set state='CLOSED',closed_at=clock_timestamp() where scope_id=$1 and code='BATCH_OVERDUE' and closed_at is null and exists(select from batch b where b.id::text=a.object_key and b.state not in ('RUNNING','QUEUED','REVIEW_PENDING'))`, s); e != nil {
			return e
		}
		_, e := t.Exec(ctx, `update scan_cursor set scan_at=clock_timestamp() where scope_id=$1`, s)
		return e
	})
}
