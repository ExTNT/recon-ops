package cases

import (
	"context"
	"github.com/jackc/pgx/v5"
	"recon/internal/auth"
	"recon/internal/store/pg"
)

func Event(ctx context.Context, t pgx.Tx, s, u string, id, version int64, action, assignee, reason string) (pg.Object, error) {
	var date string
	if e := t.QueryRow(ctx, "select business_date::text from case_work where scope_id=$1 and id=$2", s, id).Scan(&date); e != nil {
		return nil, e
	}
	if _, e := pg.Lock(ctx, t, s, date); e != nil {
		return nil, e
	}
	var state, owner, submitter string
	var current, row int64
	var rev int
	if e := t.QueryRow(ctx, `select state,coalesce(assignee,''),coalesce(submitter,''),version,row_version,current_revision from case_work where id=$1 and scope_id=$2`, id, s).Scan(&state, &owner, &submitter, &current, &row, &rev); e != nil {
		return nil, e
	}
	if version != current {
		return nil, pg.Conflict
	}
	next := state
	switch action {
	case "ASSIGN":
		if state != "OPEN" && state != "REOPENED" && state != "ASSIGNED" {
			return nil, pg.Conflict
		}
		if e := auth.Require(ctx, t, u, s, "HANDLER,REVIEWER"); e != nil {
			return nil, e
		}
		if e := auth.Require(ctx, t, assignee, s, "HANDLER"); e != nil {
			return nil, e
		}
		owner = assignee
		next = "ASSIGNED"
	case "SUBMIT":
		if owner != u || state != "ASSIGNED" {
			return nil, pg.Forbidden
		}
		if e := auth.Require(ctx, t, u, s, "HANDLER"); e != nil {
			return nil, e
		}
		submitter = u
		next = "SUBMITTED"
	case "CLOSE", "RETURN":
		if state != "SUBMITTED" && state != "DISAPPEARED" {
			return nil, pg.Conflict
		}
		if e := auth.Require(ctx, t, u, s, "REVIEWER"); e != nil {
			return nil, e
		}
		if e := auth.Independent(ctx, t, u, submitter); e != nil {
			return nil, e
		}
		next = "CLOSED"
		if action == "RETURN" {
			next = "ASSIGNED"
			if owner == "" {
				next = "OPEN"
			}
		}
	case "REOPEN":
		if e := auth.Require(ctx, t, u, s, "REVIEWER"); e != nil {
			return nil, e
		}
		if state != "CLOSED" {
			return nil, pg.Conflict
		}
		next = "REOPENED"
	case "COMMENT":
		if e := auth.Require(ctx, t, u, s, "HANDLER,REVIEWER"); e != nil {
			return nil, e
		}
	default:
		return nil, pg.Invalid
	}
	// The database captures the pre-change effective state and current
	// publication, including cases last seen on an older report. The event
	// and its matching row update must commit in the same transaction.
	if _, e := t.Exec(ctx, `insert into case_event(case_id,actor,action,reason,version,result_state,assignee,submitter)
		values($1,$2,$3,$4,$5,$6,nullif($7,''),nullif($8,''))`, id, u, action, reason, current, next, owner, submitter); e != nil {
		return nil, e
	}
	if e := pg.One(ctx, t, `update recon_case set state=$2,assignee=nullif($3,''),submitter=nullif($4,''),handled_revision=$5,version=version+1 where id=$1 and version=$6`, id, next, owner, submitter, rev, row); e != nil {
		return nil, e
	}
	// The day lock protects the current revision. A change in an unrelated
	// case must not invalidate another handler's optimistic row version.
	delta := 0
	if state != "CLOSED" && next == "CLOSED" {
		delta = 1
	}
	if state == "CLOSED" && next != "CLOSED" {
		delta = -1
	}
	if delta != 0 {
		if e := pg.One(ctx, t, `update day_control set closed_cases=closed_cases+$3 where scope_id=$1 and business_date=$2::text::date and current_report_id is not null`, s, date, delta); e != nil {
			return nil, e
		}
	}
	return pg.Object{"id": id, "version": version + 1, "state": next}, nil
}
