package schedule

import (
	"context"
	"github.com/jackc/pgx/v5"
	"recon/internal/auth"
	"recon/internal/publish"
	"recon/internal/store/pg"
)

type Replay struct {
	Mode, Date, Reason                      string
	Preview, Current, Snapshot, Version, ID int64
}

// Re-evaluate the same terminal states at preview and at approval. An
// expired grant is retryable only after the takeover limit has ended the batch.
const retryableBatch = `(state='CANCELLED' or state='FAILED'
 and error_code in ('STORAGE_ERROR','RESOURCE_LIMIT','CANCELLED','LEASE_LOST'))`

func Cancel(ctx context.Context, t pgx.Tx, s string, id, version int64) (pg.Object, error) {
	var date string
	if e := t.QueryRow(ctx, "select business_date::text from batch where scope_id=$1 and id=$2", s, id).Scan(&date); e != nil {
		return nil, e
	}
	x, e := pg.Lock(ctx, t, s, date)
	if e != nil {
		return nil, e
	}
	if e = pg.One(ctx, t, `update batch set state='CANCELLED',version=version+1 where id=$1 and version=$2 and revision=$3 and state in ('QUEUED','RUNNING','REVIEW_PENDING')`, id, version, x.Revision); e != nil {
		return nil, e
	}
	if _, e = t.Exec(ctx, `update attempt set state='CANCELLED',finished_at=clock_timestamp() where batch_id=$1 and state='RUNNING'`, id); e != nil {
		return nil, e
	}
	if e = pg.One(ctx, t, `update day_control set version=version+1 where scope_id=$1 and business_date=$2::text::date`, s, date); e != nil {
		return nil, e
	}
	return pg.Object{"id": id, "state": "CANCELLED"}, nil
}
func Request(ctx context.Context, t pgx.Tx, s, u, step string, r Replay) (pg.Object, error) {
	var actor string
	if step == "approve" {
		if e := t.QueryRow(ctx, `select business_date::text,actor,preview_id from replay_request where id=$1 and scope_id=$2 and state='PENDING' and version=$3`, r.ID, s, r.Version).Scan(&r.Date, &actor, &r.Preview); e != nil {
			return nil, e
		}
		if e := auth.Independent(ctx, t, u, actor); e != nil {
			return nil, e
		}
	}
	x, e := pg.Lock(ctx, t, s, r.Date)
	if e != nil {
		return nil, e
	}
	if x.Frozen {
		return nil, pg.Frozen
	}
	var snap int64
	var mode string
	if step == "preview" {
		if r.Mode == "RETRY" {
			e = t.QueryRow(ctx, `select snapshot_id from batch where scope_id=$1 and business_date=$2::text::date and revision=$3 and `+retryableBatch, s, r.Date, x.Revision).Scan(&snap)
		} else if r.Mode == "CORRECTION" {
			snap, _, e = Snapshot(ctx, t, x)
		} else {
			return nil, pg.Invalid
		}
		if e != nil {
			return nil, e
		}
		if r.Mode == "RETRY" {
			if e = pg.CheckSnapshot(ctx, t, x, snap, false); e != nil {
				return nil, e
			}
		}
		if e = t.QueryRow(ctx, `insert into replay_preview(scope_id,business_date,mode,snapshot_id,version,actor,expected_current_report_id,created_at) values($1,$2::text::date,$3,$4,$5,$6,$7,clock_timestamp()) returning id`, s, r.Date, r.Mode, snap, x.Version, u, x.Current).Scan(&r.Preview); e != nil {
			return nil, e
		}
		return pg.Get(ctx, t, "select * from replay_preview where id=$1", r.Preview)
	}
	var creator string
	if e = t.QueryRow(ctx, `select snapshot_id,mode,actor from replay_preview where id=$1 and scope_id=$2 and business_date=$3::text::date and expected_current_report_id=$4 and version=$5`, r.Preview, s, r.Date, x.Current, x.Version).Scan(&snap, &mode, &creator); e != nil {
		if e == pgx.ErrNoRows {
			return nil, pg.Conflict
		}
		return nil, e
	}
	if e = pg.CheckSnapshot(ctx, t, x, snap, mode == "CORRECTION"); e != nil {
		return nil, e
	}
	if step == "request" {
		if creator != u || r.Snapshot != snap || r.Current != x.Current || r.Mode != mode {
			return nil, pg.Conflict
		}
		// Validate the actual request time after all locks and snapshot
		// checks. An early transaction start cannot extend the window.
		if e = t.QueryRow(ctx, `insert into replay_request(scope_id,business_date,preview_id,actor,reason,version,created_at)
 select $1,$2::text::date,$3,$4,$5,$6,submitted
 from replay_preview p cross join (select clock_timestamp() submitted) request_time
 where p.id=$3 and p.created_at<=submitted and p.created_at>submitted-interval '15 minutes'
 returning id`, s, r.Date, r.Preview, u, r.Reason, x.Version).Scan(&r.ID); e != nil {
			if e == pgx.ErrNoRows {
				return nil, pg.Conflict
			}
			return nil, e
		}
		return pg.Object{"id": r.ID, "version": x.Version, "state": "PENDING"}, nil
	}
	if x.Version != r.Version {
		return nil, pg.Conflict
	}
	if mode == "RETRY" {
		if e = pg.One(ctx, t, `update batch set state='QUEUED',available_at=clock_timestamp(),version=version+1,actor=$4 where scope_id=$1 and business_date=$2::text::date and revision=$3 and snapshot_id=$5 and `+retryableBatch, s, r.Date, x.Revision, actor, snap); e != nil {
			return nil, e
		}
		if e = pg.One(ctx, t, `update day_control set version=version+1 where scope_id=$1 and business_date=$2::text::date`, s, r.Date); e != nil {
			return nil, e
		}
	} else if _, e = Queue(ctx, t, x, snap, actor, r.Reason, true); e != nil {
		return nil, e
	}
	if e = publish.Approval(ctx, t, s, u, "replay", "APPROVE", publish.Binding{ID: r.ID, Version: r.Version, Digest: pg.Hash(pg.JSON(r)), Reason: r.Reason}); e != nil {
		return nil, e
	}
	e = pg.One(ctx, t, "update replay_request set state='APPROVED' where id=$1 and state='PENDING'", r.ID)
	return pg.Object{"id": r.ID, "state": "APPROVED"}, e
}
