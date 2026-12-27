package httpapi

import (
	"context"
	"github.com/jackc/pgx/v5"
	"recon/internal/auth"
	"recon/internal/publish"
	"recon/internal/store/pg"
)

// resolveAlert confirms an operator's completed investigation. It never
// changes a publication, gate, pending delivery, download or receipt.
func resolveAlert(ctx context.Context, t pgx.Tx, s, u string, b publish.Binding) (pg.Object, error) {
	var date string
	if err := t.QueryRow(ctx, "select business_date::text from alert where id=$1 and scope_id=$2", b.ID, s).Scan(&date); err != nil {
		return nil, err
	}
	// Hold the same day lock as intake, dispatch and publication before
	// checking current eligibility. Some calendar alerts have no day yet.
	var locked bool
	if err := t.QueryRow(ctx, `select exists(select from day_control where scope_id=$1
        and business_date=$2::text::date and not frozen for update)`, s, date).Scan(&locked); err != nil {
		return nil, err
	}
	if !locked {
		return nil, pg.Conflict
	}
	var rowVersion int64
	var actor, code, key string
	var allowed bool
	if err := t.QueryRow(ctx, `select a.version,coalesce(a.actor,''),a.code,a.object_key,q.reviewable
        from alert a join alert_queue q on q.id=a.id
        where a.id=$1 and a.scope_id=$2 for update of a`, b.ID, s).Scan(&rowVersion, &actor, &code, &key, &allowed); err != nil {
		return nil, err
	}
	if !allowed || rowVersion != b.Version {
		return nil, pg.Conflict
	}
	if err := auth.Independent(ctx, t, u, actor); err != nil {
		return nil, err
	}
	b.Digest = pg.Hash(pg.JSON([]any{s, date, b.ID, rowVersion, code, key, actor}))
	if err := publish.Approval(ctx, t, s, u, "alert", "RESOLVED", b); err != nil {
		return nil, err
	}
	if err := pg.One(ctx, t, `update alert set state='CLOSED',resolved_by=$3
        where scope_id=$1 and id=$2 and state='ACKNOWLEDGED' and version=$4`, s, b.ID, u, b.Version); err != nil {
		return nil, err
	}
	return pg.Object{"id": b.ID, "state": "CLOSED"}, nil
}
