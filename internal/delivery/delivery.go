package delivery

import (
	"context"
	"errors"
	"github.com/jackc/pgx/v5"
	"recon/db"
	"recon/internal/report"
	"recon/internal/storage"
	"recon/internal/store/pg"
	"strconv"
)

func Dispatch(ctx context.Context, d *pg.DB) error {
	var id, rid int64
	var user string
	var expected report.Binding
	e := d.QueryRow(ctx, `select o.id,r.id,c.binding,o.recipient from outbox o join report r on r.id=o.report_id
		join (`+db.ReportBindingsSQL+`) c on c.candidate_id=r.candidate_id and c.scope_id=r.scope_id
		join day_control x on x.current_report_id=r.id join scope s on s.id=r.scope_id
		where s.enabled and not x.frozen and o.state='PENDING' and o.next_at<=now()
		order by o.next_at,o.id limit 1`).Scan(&id, &rid, &expected, &user)
	if e != nil {
		return e
	}
	scope, date := expected.ScopeID, expected.BusinessDate
	base := d.C.Root + "/reports"
	check := storage.Check(base, d.C.Instance)
	if check == nil {
		check = expected.Verify(ctx, base)
	}
	return d.Tx(ctx, func(t pgx.Tx) error {
		if e := d.Active(ctx, t, scope); e != nil {
			return e
		}
		x, e := pg.Lock(ctx, t, scope, date)
		if e != nil {
			return e
		}
		if x.Current != rid || x.Frozen {
			return pg.Frozen
		}
		var tries int
		if e = t.QueryRow(ctx, "select tries from outbox where id=$1 and state='PENDING' and next_at<=now() for update skip locked", id).Scan(&tries); e != nil {
			return e
		}
		if errors.Is(check, report.ErrBinding) {
			// No delivery was attempted. Re-reading an unrelated artifact
			// cannot help, so preserve the pending task and stop this day.
			return pg.Alert(ctx, t, scope, date, "ARTIFACT_INVALID", "report/"+strconv.FormatInt(rid, 10), true)
		}
		if check != nil {
			if _, e = t.Exec(ctx, `update outbox set tries=tries+1,state=case when tries>=3 then 'UNKNOWN' else state end,next_at=now()+make_interval(secs=> (array[30,120,600,600])[least(tries+1,4)]) where id=$1`, id); e != nil {
				return e
			}
			return pg.Alert(ctx, t, scope, date, "ARTIFACT_UNAVAILABLE", strconv.FormatInt(rid, 10), tries >= 3)
		}
		// Only a fresh successful read of this exact artifact can clear
		// the transient delivery warning. The day is locked and unfrozen.
		if _, e = t.Exec(ctx, `update alert set state='CLOSED' where scope_id=$1 and business_date=$2::text::date
			and code='ARTIFACT_UNAVAILABLE' and object_key=$3 and closed_at is null`, scope, date, strconv.FormatInt(rid, 10)); e != nil {
			return e
		}
		var did int64
		if e = t.QueryRow(ctx, `insert into delivery(report_id,recipient,deadline)
 select $1,$2,b.deadline from report r join batch b on r.batch_id=b.id join scope s on s.id=r.scope_id where r.id=$1 and s.mode<>'SHADOW' and exists(select 1 from role_grant where username=$2 and scope_id=s.id and role='RECIPIENT')
 on conflict(report_id,recipient) do nothing returning id`, rid, user).Scan(&did); errors.Is(e, pgx.ErrNoRows) {
			return pg.One(ctx, t, "update outbox o set state=case when exists(select 1 from delivery d where d.report_id=o.report_id and d.recipient=o.recipient) then 'SENT' else 'FROZEN' end where id=$1", id)
		} else if e != nil {
			return e
		}
		if e = pg.One(ctx, t, "update outbox set state='SENT',tries=tries+1 where id=$1", id); e != nil {
			return e
		}
		if _, e = t.Exec(ctx, `insert into delivery_event(delivery_id,action,actor) values($1,'AVAILABLE','dispatch')`, did); e != nil {
			return e
		}
		return pg.Audit(ctx, t, scope, "dispatch", pg.Token(), "AVAILABLE", pg.Object{"delivery_id": did, "report_id": rid})
	})
}
func Overdue(ctx context.Context, d *pg.DB) error {
	if err := d.Tx(ctx, func(t pgx.Tx) error {
		if e := d.Gate(ctx, t); e != nil {
			return e
		}
		// Hold only the short delivery row lock. The HTTP writer owns no
		// database connection or gate lock while streaming a report.
		if _, e := t.Exec(ctx, `with needs_check as (
          select d.id,d.report_id from download_attempt a join delivery d on d.id=a.delivery_id
          where a.outcome<>'COMPLETE' and a.confirmation_id is null and a.review_event_id is null
            and (a.outcome<>'IN_PROGRESS' or a.boot_id<>$1 or a.opened_at<now()-interval '15 minutes')
          for update of d,a skip locked
        ) insert into alert(scope_id,business_date,code,object_key)
          select distinct r.scope_id,r.business_date,'DOWNLOAD_UNKNOWN',n.id::text
          from needs_check n join report r on r.id=n.report_id on conflict do nothing`, d.C.Boot); e != nil {
			return e
		}
		_, e := t.Exec(ctx, `with late as(update delivery set state='OVERDUE' where state='AVAILABLE' and deadline<now() returning id,report_id),
 events as(insert into delivery_event(delivery_id,action,actor) select id,'OVERDUE','dispatch' from late)
 insert into alert(scope_id,business_date,code,object_key) select r.scope_id,r.business_date,'OVERDUE',l.id::text from late l join report r on r.id=l.report_id on conflict do nothing`)
		return e
	}); err != nil {
		return err
	}
	// Run separately so a slow reminder pass cannot hold a delivery lock.
	return d.Tx(ctx, func(t pgx.Tx) error {
		if e := d.Gate(ctx, t); e != nil {
			return e
		}
		_, err := t.Exec(ctx, `with due as (
			select id from alert where closed_at is null
			 and coalesce(last_reminded_at,created_at)<=statement_timestamp()-interval '30 minutes'
			 order by coalesce(last_reminded_at,created_at),id limit 1000 for update skip locked)
			update alert a set reminder_count=reminder_count+1 from due
			 where a.id=due.id and a.closed_at is null`)
		return err
	})
}
func Receipt(ctx context.Context, t pgx.Tx, s, u string, rid, did int64) (pg.Object, error) {
	return access(ctx, t, s, u, rid, did, false)
}
func access(ctx context.Context, t pgx.Tx, s, u string, rid, did int64, download bool) (pg.Object, error) {
	var date string
	var id int64
	if e := t.QueryRow(ctx, `select r.business_date::text,d.id from delivery d join report r on d.report_id=r.id where r.id=$1 and r.scope_id=$2 and d.recipient=$3 and ($4::bigint=0 or d.id=$4)`, rid, s, u, did).Scan(&date, &id); e != nil {
		return nil, e
	}
	x, e := pg.Lock(ctx, t, s, date)
	if e != nil {
		return nil, e
	}
	if !download && did == 0 {
		return nil, pg.Invalid
	}
	if !download {
		m, e := pg.Get(ctx, t, "select id,delivery_id,created_at from receipt where delivery_id=$1", id)
		if !errors.Is(e, pgx.ErrNoRows) {
			return m, e
		}
	}
	if x.Frozen || x.Current != rid {
		return nil, pg.Frozen
	}
	var state string
	var received bool
	if e = t.QueryRow(ctx, `select state,exists(select 1 from delivery_event where delivery_id=$1 and action='DOWNLOAD') from delivery where id=$1 for update`, id).Scan(&state, &received); e != nil {
		return nil, e
	}
	if state == "FROZEN" {
		return nil, pg.Frozen
	}
	if download {
		var start int64
		e = t.QueryRow(ctx, `insert into delivery_event(delivery_id,action,actor) values($1,'DOWNLOAD_STARTED',$2) returning id`, id, u).Scan(&start)
		return pg.Object{"id": id, "start_event_id": start}, e
	}
	if !received {
		return nil, pg.Problem{Status: 409, Code: "DOWNLOAD_REQUIRED"}
	}
	if _, e = t.Exec(ctx, "insert into receipt(delivery_id) values($1)", id); e != nil {
		return nil, e
	}
	if e = pg.One(ctx, t, "update delivery set state='ACKED' where id=$1", id); e != nil {
		return nil, e
	}
	var ack int64
	if e = t.QueryRow(ctx, `insert into delivery_event(delivery_id,action,actor) values($1,'ACKED',$2) returning id`, id, u).Scan(&ack); e != nil {
		return nil, e
	}
	// A fresh explicit receipt confirms this exact report/recipient. Never
	// resolve a concurrent active stream or an unpaired historical record.
	if _, e = t.Exec(ctx, `update download_attempt set confirmation_id=$2 where delivery_id=$1
        and outcome='UNKNOWN' and terminal_event_id<$2 and confirmation_id is null and review_event_id is null`, id, ack); e != nil {
		return nil, e
	}
	if e = closeDownloadAlert(ctx, t, s, id); e != nil {
		return nil, e
	}
	if _, e = t.Exec(ctx, `update alert set state='CLOSED',closed_at=now() where scope_id=$1 and code='OVERDUE' and object_key=$2 and closed_at is null`, s, strconv.FormatInt(id, 10)); e != nil {
		return nil, e
	}
	return pg.Get(ctx, t, "select id,delivery_id,created_at from receipt where delivery_id=$1", id)
}
