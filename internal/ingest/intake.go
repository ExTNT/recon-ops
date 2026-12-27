package ingest

import (
	"context"
	"errors"
	"path/filepath"
	"recon/internal/domain"
	"regexp"
	"strconv"

	"github.com/jackc/pgx/v5"
	"recon/internal/config"
	"recon/internal/reconcile"
	"recon/internal/storage"
	"recon/internal/store/pg"
)

type Identity struct {
	Scope, Date, Side string
	Version           int
}

var keyRE = regexp.MustCompile("^[0-9a-f]{64}$")
var Name = regexp.MustCompile("^(manifest[.]json|[a-zA-Z0-9][a-zA-Z0-9._-]{0,119}[.]csv)$")

func (a Identity) Valid() bool {
	return domain.BusinessDate(a.Date) && config.ID.MatchString(a.Scope) && (a.Side == "A" || a.Side == "B") && a.Version > 0 && a.Version <= 2147483647
}
func (a Identity) Dir(base string) (string, error) {
	if !a.Valid() {
		return "", pg.Invalid
	}
	return storage.Join(base, a.Scope, a.Date, a.Side, strconv.Itoa(a.Version))
}

func Register(ctx context.Context, d *pg.DB, a Identity, key, actor string) error {
	if !a.Valid() || !keyRE.MatchString(filepath.Base(key)) || key != filepath.Join(a.Scope, a.Date, a.Side, strconv.Itoa(a.Version), filepath.Base(key)) {
		return pg.Invalid
	}
	path := filepath.Join(d.C.Root, "archive", key)
	if err := verifyArchive(path); err != nil {
		return err
	}
	return register(ctx, d, a, key, actor, nil)
}
func register(ctx context.Context, d *pg.DB, a Identity, key, actor string, mark *cursor) error {
	path := filepath.Join(d.C.Root, "archive", key)
	digest, e := reconcile.Digest(path + "/manifest.json")
	if e != nil {
		return e
	}
	m, invalid := reconcile.Validate(ctx, path, a.Scope, a.Date, a.Side, a.Version)
	if errors.Is(invalid, context.Canceled) || errors.Is(invalid, context.DeadlineExceeded) || reconcile.Code(invalid) == "STORAGE_ERROR" {
		return invalid
	}
	return d.Tx(ctx, func(t pgx.Tx) error {
		if e := d.Gate(ctx, t); e != nil {
			return e
		}
		if _, e := pg.Lock(ctx, t, a.Scope, a.Date); e != nil {
			return e
		}
		save := func() error {
			if mark == nil {
				return nil
			}
			if mark.Recovered {
				_, err := t.Exec(ctx, "select retire_pending_input($1,$2)", key, mark.Channel)
				return err
			}
			_, e := t.Exec(ctx, `insert into ingest_cursor(scope_id,business_date,source,source_version,channel,stamp,names,archive_key)
 values($1,$2::text::date,$3,$4,$5,$6,$7::jsonb,$8)
 on conflict(scope_id,business_date,source,source_version,channel) do update
 set stamp=excluded.stamp,names=excluded.names,archive_key=excluded.archive_key,updated_at=clock_timestamp()`, a.Scope, a.Date, a.Side, a.Version, mark.Channel, mark.Stamp, pg.JSON(mark.Names), key)
			return e
		}
		var existing bool
		if e := t.QueryRow(ctx, "select exists(select 1 from input_manifest where archive_key=$1)", key).Scan(&existing); e != nil {
			return e
		}
		if existing {
			return save()
		}
		var prev int
		if e := t.QueryRow(ctx, `select coalesce(max(source_version) filter(where `+pg.ChainMember+`),0),coalesce(bool_or(source_version=$4),false) from input_manifest where scope_id=$1 and business_date=$2::text::date and source=$3`, a.Scope, a.Date, a.Side, a.Version).Scan(&prev, &existing); e != nil {
			return e
		}
		code := reconcile.Code(invalid)
		if existing {
			code = "VERSION_CONFLICT"
		} else if a.Version < prev {
			code = "STALE_VERSION"
		} else if invalid == nil && m.CorrectsVersion > prev {
			if mark != nil {
				if e := a.recordObservation(ctx, t, mark.Channel, "WAITING_PREDECESSOR", m.PartCount, m.PartCount, nil); e != nil {
					return e
				}
			}
			return pg.Alert(ctx, t, a.Scope, a.Date, "MISSING_PREDECESSOR", a.Side+strconv.Itoa(a.Version), false)
		} else if invalid == nil && m.CorrectsVersion != prev {
			code = "INVALID_CORRECTION"
		}
		state := "VALIDATED"
		var part int
		var line int64
		if code != "" {
			state = "QUARANTINED"
			var detail *reconcile.Error
			if errors.As(invalid, &detail) {
				part, line = detail.PartNo, detail.Line
			}
		}
		var id int64
		if e := t.QueryRow(ctx, `insert into input_manifest(scope_id,business_date,source,source_version,digest,archive_key,actor,manifest,state,error_code,part_no,line)
 values($1,$2::text::date,$3,$4,$5,$6,$7,$8::jsonb,'RECEIVED',$9,$10,$11) returning id`, a.Scope, a.Date, a.Side, a.Version, digest, key, actor, pg.JSON(m), code, part, line).Scan(&id); e != nil {
			return e
		}
		if e := pg.Audit(ctx, t, a.Scope, actor, key, "RECEIVED", pg.Object{"file_id": id}); e != nil {
			return e
		}
		if code == "" {
			for _, p := range m.Parts {
				if _, e := t.Exec(ctx, `insert into input_file values($1,$2,$3,$4,$5,$6)`, id, p.PartNo, p.Name, p.SHA256, p.Bytes, p.Records); e != nil {
					return e
				}
			}
			if _, e := t.Exec(ctx, `update alert set closed_at=now(),state='CLOSED' where scope_id=$1 and business_date=$2::text::date and code='MISSING' and (object_key=$3 or starts_with(object_key,$3||'/')) and closed_at is null`, a.Scope, a.Date, a.Side); e != nil {
				return e
			}
		} else if e := pg.Alert(ctx, t, a.Scope, a.Date, code, a.Side+strconv.Itoa(a.Version), code == "VERSION_CONFLICT"); e != nil {
			return e
		}
		if _, e := t.Exec(ctx, "update input_manifest set state=$2 where id=$1", id, state); e != nil {
			return e
		}
		if _, e := t.Exec(ctx, `update expected_delivery set state=$4 where scope_id=$1 and business_date=$2::text::date and source=$3
 and (state<>'VALIDATED' or exists(select from input_manifest where id=$5 and `+pg.ChainMember+`))`, a.Scope, a.Date, a.Side, state, id); e != nil {
			return e
		}
		if e := save(); e != nil {
			return e
		}
		if _, e := t.Exec(ctx, `update alert set state='CLOSED',closed_at=now() where scope_id=$1 and business_date=$2::text::date and code in ('MISSING_PREDECESSOR','MISSING_PART','SOURCE_CHANGED','STORAGE_ERROR','RESOURCE_LIMIT') and (object_key=$3 or starts_with(object_key,$3||'/')) and closed_at is null`, a.Scope, a.Date, a.Side+strconv.Itoa(a.Version)); e != nil {
			return e
		}
		return pg.Audit(ctx, t, a.Scope, actor, key, state, pg.Object{"file_id": id, "code": code})
	})
}
