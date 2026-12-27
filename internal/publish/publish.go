package publish

import (
	"context"
	"github.com/jackc/pgx/v5"
	"recon/internal/auth"
	"recon/internal/store/pg"
	"strconv"
)

type Binding struct {
	ID, Snapshot, Current, Version int64
	Digest, Reason                 string
}

func Approval(ctx context.Context, t pgx.Tx, s, u, typ, action string, b Binding) error {
	_, e := t.Exec(ctx, `insert into approval(scope_id,object_type,object_id,action,digest,version,reviewer,reason) values($1,$2,$3,$4,$5,$6,$7,$8)`, s, typ, b.ID, action, b.Digest, b.Version, u, b.Reason)
	return e
}
func Freeze(ctx context.Context, t pgx.Tx, id int64, actor, action, reason string) error {
	// The caller holds the day lock shared with dispatch. Review of an
	// unknown outcome must still be possible against the current pointer.
	var unresolved bool
	if e := t.QueryRow(ctx, "select exists(select from outbox where report_id=$1 and state='UNKNOWN')", id).Scan(&unresolved); e != nil {
		return e
	}
	if unresolved {
		return pg.Problem{Status: 409, Code: "DELIVERY_REVIEW_REQUIRED"}
	}
	if e := pg.One(ctx, t, `update report set state=$2,version=version+1 where id=$1 and state='CURRENT'`, id, action); e != nil {
		return e
	}
	if _, e := t.Exec(ctx, `update outbox set state='FROZEN' where report_id=$1 and state='PENDING'`, id); e != nil {
		return e
	}
	if _, e := t.Exec(ctx, `with changed as (
		update delivery set state='FROZEN' where report_id=$1 and state in ('AVAILABLE','OVERDUE') returning id
	), logged as (
		insert into delivery_event(delivery_id,action,actor) select id,'FROZEN',$2 from changed
	)
	update alert a set state='CLOSED',closed_at=now()
	from changed d,report r where r.id=$1 and a.scope_id=r.scope_id and a.business_date=r.business_date
	and a.code='OVERDUE' and a.object_key=d.id::text and a.closed_at is null`, id, actor); e != nil {
		return e
	}
	// Keep a per-recipient history even for deliveries already signed for.
	if _, e := t.Exec(ctx, `insert into delivery_event(delivery_id,action,actor)
		select id,$2,$3 from delivery where report_id=$1`, id, action, actor); e != nil {
		return e
	}
	_, e := t.Exec(ctx, `insert into report_event(report_id,action,actor,reason) values($1,$2,$3,$4)`, id, action, actor, reason)
	return e
}
func Decide(ctx context.Context, t pgx.Tx, s, u string, b Binding, approve bool) (pg.Object, error) {
	var date string
	if e := t.QueryRow(ctx, `select business_date::text from batch b join candidate c on c.batch_id=b.id where c.id=$1 and scope_id=$2`, b.ID, s).Scan(&date); e != nil {
		return nil, e
	}
	x, e := pg.Lock(ctx, t, s, date)
	if e != nil {
		return nil, e
	}
	if x.Frozen || x.Current != b.Current || x.Version != b.Version {
		return nil, pg.Conflict
	}
	var batch int64
	var submitter, sa, sb string
	if e = t.QueryRow(ctx, `select b.id,b.actor,a.actor,z.actor from candidate c join batch b on b.id=c.batch_id join input_snapshot i on i.id=b.snapshot_id join input_manifest a on i.a=a.id join input_manifest z on z.id=i.b where c.id=$1 and b.revision=$2 and b.state='REVIEW_PENDING' and c.digest=$3 and b.snapshot_id=$4 and c.version=$5 and c.expected_current_report_id=$6
 and not exists(select 1 from input_manifest n where n.scope_id=b.scope_id and n.business_date=b.business_date and n.state='VALIDATED'
  and n.source_version>case when n.source='A' then a.source_version else z.source_version end) for update of b`, b.ID, x.Revision, b.Digest, b.Snapshot, b.Version, b.Current).Scan(&batch, &submitter, &sa, &sb); e != nil {
		if e == pgx.ErrNoRows {
			return nil, pg.Conflict
		}
		return nil, e
	}
	for _, v := range []string{submitter, sa, sb} {
		if e = auth.Independent(ctx, t, u, v); e != nil {
			return nil, e
		}
	}
	action := "REJECTED"
	if approve {
		action = "PUBLISHED"
	}
	if e = Approval(ctx, t, s, u, "candidate", action, b); e != nil {
		return nil, e
	}
	if e = pg.One(ctx, t, "update batch set state=$2,version=version+1 where id=$1", batch, action); e != nil {
		return nil, e
	}
	if !approve {
		return pg.Object{"id": b.ID, "state": action}, nil
	}
	if x.Current != 0 {
		if e = Freeze(ctx, t, x.Current, u, "SUPERSEDED", b.Reason); e != nil {
			return nil, e
		}
	}
	var id int64
	if e = t.QueryRow(ctx, `insert into report(scope_id,business_date,batch_id,candidate_id) values($1,$2::text::date,$3,$4) returning id`, s, date, batch, b.ID).Scan(&id); e != nil {
		return nil, e
	}
	if e = pg.One(ctx, t, `update day_control d set current_report_id=$3,version=d.version+1,
 published_cases=d.published_cases+a.new_cases,closed_cases=0
 from candidate c join attempt a on a.id=c.attempt_id
 where d.scope_id=$1 and d.business_date=$2::text::date and c.id=$4 and a.state='SUCCEEDED'`, s, date, id, b.ID); e != nil {
		return nil, e
	}
	if _, e = t.Exec(ctx, `insert into report_event(report_id,action,actor,reason) values($1,'PUBLISHED',$2,$3)`, id, u, b.Reason); e != nil {
		return nil, e
	}
	if _, e = t.Exec(ctx, `insert into outbox(report_id,recipient) select $1,g.username from role_grant g join scope s on s.id=g.scope_id join principal p using(username) where g.scope_id=$2 and g.role='RECIPIENT' and s.mode<>'SHADOW' and p.enabled`, id, s); e != nil {
		return nil, e
	}
	return pg.Object{"id": id, "report_id": id, "state": action, "revision": x.Revision}, nil
}
func Withdraw(ctx context.Context, t pgx.Tx, s, u string, b Binding, approve bool) (pg.Object, error) {
	var date, actor string
	id := b.ID
	if approve {
		if e := t.QueryRow(ctx, `select business_date::text,actor,report_id from withdrawal where scope_id=$1 and id=$2 and state='PENDING' and version=$3`, s, b.ID, b.Version).Scan(&date, &actor, &id); e != nil {
			return nil, e
		}
		if e := auth.Independent(ctx, t, u, actor); e != nil {
			return nil, e
		}
	} else if e := t.QueryRow(ctx, "select business_date::text from report where scope_id=$1 and id=$2", s, id).Scan(&date); e != nil {
		return nil, e
	}
	x, e := pg.Lock(ctx, t, s, date)
	if e != nil {
		return nil, e
	}
	if x.Current != id {
		return nil, pg.Conflict
	}
	if !approve {
		var request int64
		if e = t.QueryRow(ctx, `insert into withdrawal(scope_id,business_date,actor,report_id,version,reason) select scope_id,business_date,$1,id,version,$3 from report where id=$2 and version=$4 returning id`, u, id, b.Reason, b.Version).Scan(&request); e != nil {
			return nil, e
		}
		return pg.Object{"id": request, "version": b.Version, "state": "PENDING"}, nil
	}
	b.Digest = pg.Hash(strconv.FormatInt(id, 10))
	if e = Approval(ctx, t, s, u, "withdrawal", "APPROVE", b); e != nil {
		return nil, e
	}
	if e = Freeze(ctx, t, id, u, "WITHDRAWN", b.Reason); e != nil {
		return nil, e
	}
	if e = pg.One(ctx, t, "update withdrawal set state='APPROVED' where id=$1 and state='PENDING'", b.ID); e != nil {
		return nil, e
	}
	if e = pg.One(ctx, t, `update day_control set current_report_id=null,closed_cases=0,version=version+1 where scope_id=$1 and business_date=$2::text::date`, s, date); e != nil {
		return nil, e
	}
	e = pg.Alert(ctx, t, s, date, "WITHDRAWN", strconv.FormatInt(id, 10), false)
	return pg.Object{"id": id, "state": "WITHDRAWN"}, e
}
