package ingest

import (
	"context"
	"errors"
	"fmt"
	"github.com/jackc/pgx/v5"
	"os"
	"path/filepath"
	"recon/internal/config"
	"recon/internal/reconcile"
	"recon/internal/storage"
	"recon/internal/store/pg"
	"regexp"
	"strconv"
	"strings"
	"time"
)

type Identity struct {
	Scope, Date, Side string
	Version           int
}

var Name = regexp.MustCompile("^(manifest[.]json|[a-zA-Z0-9][a-zA-Z0-9._-]{0,119}[.]csv)$")

func (a Identity) Valid() bool {
	_, e := time.Parse(time.DateOnly, a.Date)
	return e == nil && config.ID.MatchString(a.Scope) && (a.Side == "A" || a.Side == "B") && a.Version > 0 && a.Version <= 2147483647
}
func (a Identity) Dir(base string) (string, error) {
	if !a.Valid() {
		return "", pg.Invalid
	}
	return storage.Join(base, a.Scope, a.Date, a.Side, strconv.Itoa(a.Version))
}

// Archive copies each source file through a non-following descriptor exactly once.
// The directory name also covers corrupted bytes, preserving conflicting evidence.
func Archive(base, src string, a Identity) (string, error) {
	dir, e := a.Dir(base)
	if e != nil {
		return "", e
	}
	if e = os.MkdirAll(dir, 0750); e != nil {
		return "", e
	}
	tmp, e := os.MkdirTemp(dir, ".pending-")
	if e != nil {
		return "", e
	}
	defer os.RemoveAll(tmp)
	copyOne := func(name string, max int64) (string, error) {
		f, e := reconcile.OpenFile(filepath.Join(src, name))
		if e != nil {
			return "", e
		}
		defer f.Close()
		return storage.Put(filepath.Join(tmp, name), f, max)
	}
	digest, e := copyOne("manifest.json", reconcile.MaxManifest)
	if e != nil {
		return "", e
	}
	m, err := reconcile.ReadManifest(tmp)
	if err == nil {
		for _, p := range m.Parts {
			h, e := copyOne(p.Name, reconcile.MaxPartBytes)
			if e != nil {
				return "", e
			}
			digest += h
		}
	}
	target := filepath.Join(dir, pg.Hash(digest))
	if e = storage.Sync(tmp); e != nil {
		return "", e
	}
	if e = os.Rename(tmp, target); e != nil {
		if st, check := os.Lstat(target); check != nil || !st.IsDir() {
			return "", e
		}
	}
	if e = storage.Sync(dir); e != nil {
		return "", e
	}
	return filepath.Rel(base, target)
}
func Register(ctx context.Context, d *pg.DB, a Identity, key, actor string) error {
	path := filepath.Join(d.C.Root, "archive", key)
	digest, e := reconcile.Digest(path + "/manifest.json")
	if e != nil {
		return e
	}
	m, invalid := reconcile.Validate(ctx, path, a.Scope, a.Date, a.Side, a.Version)
	if errors.Is(invalid, context.Canceled) || reconcile.Code(invalid) == "STORAGE_ERROR" {
		return invalid
	}
	return d.Tx(ctx, func(t pgx.Tx) error {
		if e := d.Gate(ctx, t); e != nil {
			return e
		}
		if _, e := pg.Lock(ctx, t, a.Scope, a.Date); e != nil {
			return e
		}
		var existing bool
		if e := t.QueryRow(ctx, "select exists(select 1 from input_manifest where archive_key=$1)", key).Scan(&existing); e != nil || existing {
			return e
		}
		var prev int
		if e := t.QueryRow(ctx, `select coalesce(max(source_version),0) from input_manifest where scope_id=$1 and business_date=$2::text::date and source=$3 and state='VALIDATED'`, a.Scope, a.Date, a.Side).Scan(&prev); e != nil {
			return e
		}
		code := reconcile.Code(invalid)
		if prev > 0 && a.Version <= prev {
			code = "VERSION_CONFLICT"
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
			if _, e := t.Exec(ctx, `update alert set closed_at=now(),state='CLOSED' where scope_id=$1 and business_date=$2::text::date and code='MISSING' and object_key=$3 and closed_at is null`, a.Scope, a.Date, a.Side); e != nil {
				return e
			}
		} else if e := pg.Alert(ctx, t, a.Scope, a.Date, code, a.Side+strconv.Itoa(a.Version), code == "VERSION_CONFLICT"); e != nil {
			return e
		}
		if _, e := t.Exec(ctx, "update input_manifest set state=$2 where id=$1", id, state); e != nil {
			return e
		}
		if _, e := t.Exec(ctx, `update expected_delivery set state=$4 where scope_id=$1 and business_date=$2::text::date and source=$3 and state<>'VALIDATED'`, a.Scope, a.Date, a.Side, state); e != nil {
			return e
		}
		return pg.Audit(ctx, t, a.Scope, actor, key, state, pg.Object{"file_id": id, "code": code})
	})
}
func Scan(ctx context.Context, d *pg.DB, scope string) error {
	archive := d.C.Root + "/archive"
	for _, v := range []string{"archive", "uploads", "inbox"} {
		if e := storage.Check(d.C.Root+"/"+v, d.C.Instance); e != nil {
			return e
		}
	}
	for _, v := range []string{"archive", "inbox", "uploads"} {
		base := d.C.Root + "/" + v
		dir, e := storage.Join(base, scope)
		if e != nil {
			return e
		}
		dates, e := os.ReadDir(dir)
		if os.IsNotExist(e) {
			continue
		}
		if e != nil {
			return e
		}
		for _, date := range dates {
			if !date.IsDir() {
				continue
			}
			for _, side := range []string{"A", "B"} {
				p, e := storage.Join(dir, date.Name(), side)
				if e != nil {
					return e
				}
				versions, e := os.ReadDir(p)
				if os.IsNotExist(e) {
					continue
				}
				if e != nil {
					return e
				}
				for _, ver := range versions {
					n, e := strconv.Atoi(ver.Name())
					a := Identity{scope, date.Name(), side, n}
					if e != nil || !ver.IsDir() || !a.Valid() || strconv.Itoa(n) != ver.Name() {
						continue
					}
					var expected bool
					if e = d.QueryRow(ctx, `select exists(select 1 from expected_delivery where scope_id=$1 and business_date=$2::text::date and source=$3)`, scope, a.Date, side).Scan(&expected); e != nil {
						return e
					}
					if !expected {
						continue
					}
					path := filepath.Join(p, ver.Name())
					if v == "archive" {
						entries, e := os.ReadDir(path)
						if e != nil {
							return e
						}
						for _, ent := range entries {
							if !ent.IsDir() || len(ent.Name()) != 64 || strings.HasPrefix(ent.Name(), ".") {
								continue
							}
							key, _ := filepath.Rel(archive, filepath.Join(path, ent.Name()))
							var done bool
							if e = d.QueryRow(ctx, "select exists(select 1 from input_manifest where archive_key=$1)", key).Scan(&done); e != nil {
								return e
							}
							if !done {
								if e = Register(ctx, d, a, key, "recovery"); e != nil {
									return e
								}
							}
						}
						continue
					}
					if _, e = os.Lstat(path + "/manifest.json"); os.IsNotExist(e) {
						continue
					}
					actor := "source:" + side
					if v == "uploads" {
						if e = d.QueryRow(ctx, `select actor from upload where scope_id=$1 and business_date=$2::text::date and source=$3 and source_version=$4 and name='manifest.json'`, scope, a.Date, side, n).Scan(&actor); errors.Is(e, pgx.ErrNoRows) {
							continue
						} else if e != nil {
							return e
						}
					}
					key, e := Archive(archive, path, a)
					if os.IsNotExist(e) {
						continue
					}
					if e != nil {
						if err := d.Tx(ctx, func(t pgx.Tx) error {
							return pg.Alert(ctx, t, scope, a.Date, reconcile.Code(e), fmt.Sprint(side, n), false)
						}); err != nil {
							return err
						}
						continue
					}
					var done bool
					if e = d.QueryRow(ctx, "select exists(select 1 from input_manifest where archive_key=$1)", key).Scan(&done); e != nil {
						return e
					}
					if !done {
						if e = Register(ctx, d, a, key, actor); e != nil {
							return e
						}
					}
				}
			}
		}
	}
	return nil
}
