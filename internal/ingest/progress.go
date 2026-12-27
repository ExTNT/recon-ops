package ingest

import (
	"context"
	"io"
	"os"
	"strconv"

	"github.com/jackc/pgx/v5"
	"recon/internal/reconcile"
	"recon/internal/store/pg"
)

// Only finished, regular CSV names are useful before a completion list.
// Never open the trade payload or interpret a .part file as an arrival.
func countReady(ctx context.Context, src string, rule permission) (int, error) {
	root, err := os.OpenRoot(src)
	if err != nil {
		return 0, err
	}
	defer root.Close()
	dir, err := root.Open(".")
	if err != nil {
		return 0, err
	}
	defer dir.Close()
	n := 0
	for {
		if err = ctx.Err(); err != nil {
			return 0, err
		}
		entries, e := dir.ReadDir(128)
		if e != nil && e != io.EOF {
			return 0, e
		}
		for _, entry := range entries {
			name := entry.Name()
			if name == "manifest.json" || !Name.MatchString(name) {
				continue
			}
			info, err := root.Lstat(name)
			if os.IsNotExist(err) {
				continue
			}
			if err != nil {
				return 0, err
			}
			if _, err = rule.fingerprint(name, info); err != nil {
				return 0, err
			}
			n++
			if n > reconcile.MaxParts {
				return 0, &reconcile.Error{Code: "RESOURCE_LIMIT"}
			}
		}
		if e == io.EOF {
			return n, nil
		}
	}
}

// ObserveUpload runs under the existing per-directory upload lock, only on
// a new durable receipt. A replay cannot reset an observed missing-part list.
func ObserveUpload(ctx context.Context, t pgx.Tx, a Identity) error {
	var n int
	var manifest bool
	if e := t.QueryRow(ctx, `select count(*) filter(where name<>'manifest.json'),bool_or(name='manifest.json')
        from upload where scope_id=$1 and business_date=$2::text::date and source=$3 and source_version=$4`,
		a.Scope, a.Date, a.Side, a.Version).Scan(&n, &manifest); e != nil {
		return e
	}
	state := "WAITING_MANIFEST"
	if manifest {
		state = "PENDING_SCAN"
	}
	return a.recordObservation(ctx, t, "uploads", state, n, 0, nil)
}

func (a Identity) observe(ctx context.Context, d *pg.DB, channel, state string, n, total int, missing []int, proofCount int, late bool) error {
	return d.Tx(ctx, func(t pgx.Tx) error {
		if e := d.Active(ctx, t, a.Scope); e != nil {
			return e
		}
		if channel == "uploads" {
			dir, err := a.Dir(d.C.Root + "/uploads")
			if err != nil {
				return err
			}
			if _, err = t.Exec(ctx, "select pg_advisory_xact_lock(hashtextextended($1,1))", dir); err != nil {
				return err
			}
			// A new receipt that committed while the scanner was working
			// must not be replaced by an older, less complete observation.
			var current int
			if err := t.QueryRow(ctx, `select count(*) from upload where scope_id=$1 and business_date=$2::text::date
                and source=$3 and source_version=$4`, a.Scope, a.Date, a.Side, a.Version).Scan(&current); err != nil {
				return err
			}
			if current != proofCount {
				return nil
			}
		}
		if _, e := pg.Lock(ctx, t, a.Scope, a.Date); e != nil {
			return e
		}
		if err := a.recordObservation(ctx, t, channel, state, n, total, missing); err != nil {
			return err
		}
		if late && len(missing) > 0 {
			// Intake holds the same day lock. A stale scan must not recreate
			// a missing-part alarm after an exact channel registration.
			var pending bool
			if err := t.QueryRow(ctx, `select exists(select from pending_input
				where scope_id=$1 and business_date=$2::text::date and source=$3 and source_version=$4
				  and channel=$5 and state='WAITING_PARTS')`, a.Scope, a.Date, a.Side, a.Version, channel).Scan(&pending); err != nil {
				return err
			}
			if pending {
				return pg.Alert(ctx, t, a.Scope, a.Date, "MISSING_PART", a.Side+strconv.Itoa(a.Version)+"/part="+strconv.Itoa(missing[0]), false)
			}
		}
		return nil
	})
}

func (a Identity) recordObservation(ctx context.Context, t pgx.Tx, channel, state string, n, total int, missing []int) error {
	if missing == nil {
		missing = []int{}
	}
	_, err := t.Exec(ctx, `insert into pending_input(scope_id,business_date,source,source_version,channel,
        state,observed_parts,manifest_present,part_count,missing_parts)
        select $1,$2::text::date,$3,$4,$5,$6,$7,$6<>'WAITING_MANIFEST',nullif($8::int,0),$9::int[]
        where not exists(select from ingest_cursor where scope_id=$1 and business_date=$2::text::date
            and source=$3 and source_version=$4 and channel=$5)
        on conflict(scope_id,business_date,source,source_version,channel) do update set
        (state,observed_parts,manifest_present,part_count,missing_parts,observed_at)=
        (excluded.state,excluded.observed_parts,excluded.manifest_present,excluded.part_count,
         excluded.missing_parts,clock_timestamp())`, a.Scope, a.Date, a.Side, a.Version, channel, state, n, total, missing)
	return err
}
