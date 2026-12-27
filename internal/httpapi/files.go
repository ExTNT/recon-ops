package httpapi

import (
	"archive/zip"
	"context"
	"errors"
	"fmt"
	"github.com/jackc/pgx/v5"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"recon/internal/delivery"
	"recon/internal/ingest"
	"recon/internal/reconcile"
	"recon/internal/report"
	"recon/internal/storage"
	"recon/internal/store/pg"
	"strconv"
)

type uploaded struct {
	ingest.Identity
	name, hash, temp, final string
}

func receive(d *pg.DB, r *http.Request) (uploaded, error) {
	q := r.URL.Query()
	n, _ := strconv.Atoi(q.Get("source_version"))
	f := uploaded{Identity: ingest.Identity{Scope: q.Get("scope_id"), Date: q.Get("business_date"), Side: q.Get("source"), Version: n}, name: q.Get("name")}
	if !f.Valid() || !ingest.Name.MatchString(f.name) {
		return f, bad
	}
	root := d.C.Root + "/uploads"
	if e := storage.Check(root, d.C.Instance); e != nil {
		return f, e
	}
	if _, ok := storage.Space(root); !ok {
		return f, storage.ErrLimit
	}
	dest, e := f.Dir(root)
	if e != nil {
		return f, e
	}
	if e = os.MkdirAll(dest, 0750); e != nil {
		return f, e
	}
	f.temp = root + "/.upload-" + pg.Token()
	f.final = filepath.Join(dest, f.name)
	limit := int64(256 << 20)
	if f.name == "manifest.json" {
		limit = reconcile.MaxManifest
	}
	f.hash, e = storage.Put(f.temp, r.Body, limit)
	if e == nil && f.hash == pg.Hash("") {
		os.Remove(f.temp)
		return f, pg.Invalid
	}
	return f, e
}
func (f uploaded) register(ctx context.Context, t pgx.Tx, u string) (pg.Object, error) {
	// The bytes are durable before this short transaction. A failed commit leaves
	// an immutable name; a later identical submission can finish registration.
	if e := os.Link(f.temp, f.final); e != nil {
		if !os.IsExist(e) {
			return nil, e
		}
		var existing string
		e = t.QueryRow(ctx, `select digest from upload where scope_id=$1 and business_date=$2::text::date and source=$3 and source_version=$4 and name=$5`, f.Scope, f.Date, f.Side, f.Version, f.name).Scan(&existing)
		if errors.Is(e, pgx.ErrNoRows) {
			existing, e = reconcile.Digest(f.final)
		}
		if e != nil {
			return nil, e
		}
		if existing != f.hash {
			if e = os.Link(f.temp, filepath.Join(filepath.Dir(f.temp), "conflict-"+f.hash)); e != nil && !os.IsExist(e) {
				return nil, e
			}
			if _, e = t.Exec(ctx, `insert into day_control(scope_id,business_date) values($1,$2::text::date) on conflict do nothing`, f.Scope, f.Date); e != nil {
				return nil, e
			}
			if e = pg.Alert(ctx, t, f.Scope, f.Date, "VERSION_CONFLICT", f.Side+strconv.Itoa(f.Version)+"/"+f.hash, true); e != nil {
				return nil, e
			}
			return nil, pg.Conflict
		}
	}
	if e := storage.Sync(filepath.Dir(f.final)); e != nil {
		return nil, e
	}
	args := []any{f.Scope, f.Date, f.Side, f.Version, f.name}
	if _, e := t.Exec(ctx, `insert into upload(scope_id,business_date,source,source_version,name,actor,digest) values($1,$2::text::date,$3,$4,$5,$6,$7) on conflict do nothing`, append(args, u, f.hash)...); e != nil {
		return nil, e
	}
	return pg.Get(ctx, t, `select id,name,digest,source_version,created_at from upload where scope_id=$1 and business_date=$2::text::date and source=$3 and source_version=$4 and name=$5`, args...)
}
func (s *Server) checkArtifact(ctx context.Context, auth func(pgx.Tx) error, scope string, id int64, digest string) error {
	d := s.DB
	var path, date, expected string
	if e := d.Tx(ctx, func(t pgx.Tx) error {
		if e := auth(t); e != nil {
			return e
		}
		return t.QueryRow(ctx, `select c.artifact,b.business_date::text,c.digest from candidate c join batch b on c.batch_id=b.id where b.scope_id=$1 and c.id=$2`, scope, id).Scan(&path, &date, &expected)
	}); e != nil {
		return e
	}
	if digest != expected {
		return pg.Conflict
	}
	root := d.C.Root + "/reports"
	if e := storage.Check(root, d.C.Instance); e != nil {
		return e
	}
	if e := report.Verify(ctx, root+"/"+path, digest); e != nil {
		if ctx.Err() == nil {
			if er := d.Tx(ctx, func(t pgx.Tx) error {
				return pg.Alert(ctx, t, scope, date, "ARTIFACT_INVALID", strconv.FormatInt(id, 10), true)
			}); er != nil {
				return er
			}
		}
		return e
	}
	return nil
}
func (s *Server) download(ctx context.Context, w http.ResponseWriter, req, scope string, id int64, authorize func(pgx.Tx) error, u *string, fail func(error)) {
	d := s.DB
	var path, digest, date string
	if e := d.Tx(ctx, func(t pgx.Tx) error {
		if e := authorize(t); e != nil {
			return e
		}
		return t.QueryRow(ctx, `select c.artifact,c.digest,r.business_date::text from report r join candidate c on r.candidate_id=c.id join delivery d on d.report_id=r.id where r.id=$1 and r.scope_id=$2 and d.recipient=$3 and d.state<>'FROZEN' and r.state='CURRENT'`, id, scope, *u).Scan(&path, &digest, &date)
	}); e != nil {
		fail(e)
		return
	}
	base := d.C.Root + "/reports"
	if e := storage.Check(base, d.C.Instance); e != nil {
		fail(e)
		return
	}
	names := []string{"summary.json", "control-totals.csv", "differences.csv", "manifest.json"}
	var files []*os.File
	for _, n := range names {
		f, e := report.OpenVerified(ctx, base+"/"+path, digest, n)
		if e != nil {
			if ctx.Err() == nil {
				_ = d.Tx(ctx, func(t pgx.Tx) error {
					return pg.Alert(ctx, t, scope, date, "ARTIFACT_INVALID", strconv.FormatInt(id, 10), true)
				})
			}
			fail(e)
			return
		}
		defer f.Close()
		files = append(files, f)
	}
	if e := d.Tx(ctx, func(t pgx.Tx) error {
		if e := authorize(t); e != nil {
			return e
		}
		if e := d.Active(ctx, t, scope); e != nil {
			return e
		}
		if _, e := delivery.Access(ctx, t, scope, *u, id, 0, true); e != nil {
			return e
		}
		return pg.Audit(ctx, t, scope, *u, req, "DOWNLOAD", pg.Object{"report_id": id})
	}); e != nil {
		fail(e)
		return
	}
	w.Header().Set("Content-Type", "application/zip")
	w.Header().Set("Cache-Control", "private, no-store")
	w.Header().Set("Content-Disposition", fmt.Sprintf("attachment; filename=recon-%d.zip", id))
	z := zip.NewWriter(w)
	for i, f := range files {
		a, e := z.Create(names[i])
		if e != nil {
			return
		}
		if _, e = io.Copy(a, f); e != nil {
			return
		}
	}
	_ = z.Close()
}
