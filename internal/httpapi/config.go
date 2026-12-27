package httpapi

import (
	"context"
	"github.com/jackc/pgx/v5"
	"recon/internal/auth"
	"recon/internal/config"
	"recon/internal/publish"
	"recon/internal/store/pg"
)

type grant struct {
	Username string `json:"username"`
	Role     string `json:"role"`
	Enabled  *bool  `json:"enabled"`
}

func policy(ctx context.Context, t pgx.Tx, u string, b body, id int64) (pg.Object, error) {
	s := b.Scope
	var version int64
	var mode string
	var enabled, frozen bool
	if id != 0 {
		if e := t.QueryRow(ctx, "select frozen from system_gate for share").Scan(&frozen); e != nil {
			return nil, e
		}
	}
	if e := t.QueryRow(ctx, "select mode,version,enabled from scope where id=$1 for update", s).Scan(&mode, &version, &enabled); e != nil {
		return nil, e
	}
	if id == 0 {
		if (b.Config == nil) == (b.Grant == nil) || b.Config != nil && b.Config.Validate() != nil {
			return nil, pg.Invalid
		}
		if b.Grant != nil {
			if b.Grant.Enabled == nil {
				return nil, pg.Invalid
			}
			var ok bool
			if e := t.QueryRow(ctx, `select exists(select 1 from principal where username=$1 and provision_mode=$3) and $2::text in ('ADMIN','REVIEWER','OPS','HANDLER','SOURCE_A','SOURCE_B','RECIPIENT','AUDITOR')`, b.Grant.Username, b.Grant.Role, mode).Scan(&ok); e != nil {
				return nil, e
			}
			if !ok || mode == "SHADOW" && b.Grant.Role == "RECIPIENT" {
				return nil, pg.Invalid
			}
		}
		e := t.QueryRow(ctx, `insert into config_version(scope_id,config,grant_change,reason,actor,version) values($1,nullif($2::jsonb,'null'::jsonb),nullif($3::jsonb,'null'::jsonb),$4,$5,$6) returning id`, s, pg.JSON(b.Config), pg.JSON(b.Grant), b.Reason, u, version).Scan(&id)
		return pg.Object{"id": id, "version": version, "state": "PENDING"}, e
	}
	if b.Version != version {
		return nil, pg.Conflict
	}
	var actor string
	var cfg *config.Rule
	var g *grant
	if e := t.QueryRow(ctx, `select actor,config,grant_change from config_version where id=$1 and scope_id=$2 and version=$3 and state='PENDING' for update`, id, s, version).Scan(&actor, &cfg, &g); e != nil {
		return nil, e
	}
	if e := auth.Independent(ctx, t, u, actor); e != nil {
		return nil, e
	}
	if cfg != nil {
		// The first live enable and any re-enable must go through cutover.
		if mode == "PRODUCTION" && !enabled && cfg.Enabled(mode) && !frozen {
			return nil, pg.Frozen
		}
		if cfg.Validate() != nil {
			return nil, pg.Invalid
		}
		if _, e := t.Exec(ctx, `insert into rule_version(id,scope_id,config) select id,scope_id,config from config_version where id=$1`, id); e != nil {
			return nil, e
		}
		if _, e := t.Exec(ctx, `insert into calendar_day select $1,key::date,value from jsonb_each_text($2::jsonb)`, id, pg.JSON(cfg.Calendar)); e != nil {
			return nil, e
		}
		if e := pg.One(ctx, t, `update scope set rule_id=$2,enabled=$3,version=version+1 where id=$1`, s, id, cfg.Enabled(mode)); e != nil {
			return nil, e
		}
		if _, e := t.Exec(ctx, "update scan_cursor set watermark=null where scope_id=$1", s); e != nil {
			return nil, e
		}
	} else if g != nil {
		if e := auth.Independent(ctx, t, u, g.Username); e != nil {
			return nil, e
		}
		// Serialize grant changes and session revocation with login and
		// credential rotation, including removal of the final grant.
		var locked string
		if e := t.QueryRow(ctx, "select username from principal where username=$1 for update", g.Username).Scan(&locked); e != nil {
			return nil, e
		}
		q := "delete from role_grant where username=$1 and scope_id=$2 and role=$3"
		if g.Enabled != nil && *g.Enabled {
			q = "insert into role_grant values($1,$2,$3)"
		}
		if e := pg.One(ctx, t, q, g.Username, s, g.Role); e != nil {
			return nil, e
		}
		if e := auth.Governance(ctx, t, s); e != nil {
			return nil, e
		}
		if _, e := t.Exec(ctx, "update session set revoked=true where username=$1", g.Username); e != nil {
			return nil, e
		}
		if e := pg.One(ctx, t, "update scope set version=version+1 where id=$1", s); e != nil {
			return nil, e
		}
	}
	if e := pg.One(ctx, t, "update config_version set state='APPROVED' where id=$1", id); e != nil {
		return nil, e
	}
	e := publish.Approval(ctx, t, s, u, "config", "APPROVE", publish.Binding{ID: id, Version: version, Reason: b.Reason, Digest: pg.Hash(pg.JSON(cfg) + pg.JSON(g))})
	return pg.Object{"id": id, "version": version, "state": "APPROVED"}, e
}
