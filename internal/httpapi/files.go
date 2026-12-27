package httpapi

import (
	"archive/zip"
	"context"
	"errors"
	"fmt"
	"github.com/jackc/pgx/v5"
	"io"
	"log/slog"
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
	"time"
)

type uploaded struct {
	ingest.Identity
	name, hash, temp, final string
	prior                   os.FileInfo
	priorDigest             string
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
	if e = storage.SyncSubtree(root, dest); e != nil {
		return f, e
	}
	f.final = filepath.Join(dest, f.name)
	// Read a possible orphan outside the idempotency and directory locks.
	// Registration rechecks identity before adopting the durable bytes.
	if f.prior, e = os.Lstat(f.final); e == nil {
		if f.priorDigest, e = reconcile.Digest(f.final); e != nil {
			return f, e
		}
	} else if !os.IsNotExist(e) {
		return f, e
	}
	f.temp = root + "/.upload-" + pg.Token()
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
	if _, e := t.Exec(ctx, "select pg_advisory_xact_lock(hashtextextended($1,1))", filepath.Dir(f.final)); e != nil {
		return nil, e
	}
	var foreign bool
	if e := t.QueryRow(ctx, `select exists(select 1 from upload where scope_id=$1 and business_date=$2::text::date and source=$3 and source_version=$4 and actor<>$5)`, f.Scope, f.Date, f.Side, f.Version, u).Scan(&foreign); e != nil {
		return nil, e
	}
	if foreign {
		return nil, pg.Forbidden
	}
	if e := os.Link(f.temp, f.final); e != nil {
		if !os.IsExist(e) {
			return nil, e
		}
		var existing string
		e = t.QueryRow(ctx, `select digest from upload where scope_id=$1 and business_date=$2::text::date and source=$3 and source_version=$4 and name=$5`, f.Scope, f.Date, f.Side, f.Version, f.name).Scan(&existing)
		if errors.Is(e, pgx.ErrNoRows) {
			now, err := os.Lstat(f.final)
			if err != nil || f.prior == nil || !os.SameFile(f.prior, now) || now.Size() != f.prior.Size() || !now.ModTime().Equal(f.prior.ModTime()) {
				return nil, errors.New("upload changed while awaiting registration")
			}
			existing, e = f.priorDigest, nil
		}
		if e != nil {
			return nil, e
		}
		if existing != f.hash {
			if e = os.Link(f.temp, filepath.Join(filepath.Dir(f.temp), "conflict-"+f.hash)); e != nil && !os.IsExist(e) {
				return nil, e
			}
			if e = storage.Sync(filepath.Dir(f.temp)); e != nil {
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
	files, e := report.OpenBundle(ctx, base+"/"+path, digest)
	if e != nil {
		if ctx.Err() == nil {
			if er := d.Tx(ctx, func(t pgx.Tx) error {
				return pg.Alert(ctx, t, scope, date, "ARTIFACT_INVALID", strconv.FormatInt(id, 10), true)
			}); er != nil {
				fail(er)
				return
			}
		}
		fail(e)
		return
	}
	var deliveryID int64
	for _, file := range files {
		defer file.Close()
	}
	if e := d.Tx(ctx, func(t pgx.Tx) error {
		if e := authorize(t); e != nil {
			return e
		}
		if e := d.Active(ctx, t, scope); e != nil {
			return e
		}
		assignment, e := delivery.Access(ctx, t, scope, *u, id, 0, true)
		if e != nil {
			return e
		}
		deliveryID = assignment["id"].(int64)
		return pg.Audit(ctx, t, scope, *u, req, "DOWNLOAD_STARTED", pg.Object{"report_id": id, "delivery_id": deliveryID})
	}); e != nil {
		fail(e)
		return
	}
	w.Header().Set("Content-Type", "application/zip")
	w.Header().Set("Cache-Control", "private, no-store")
	w.Header().Set("Content-Disposition", fmt.Sprintf("attachment; filename=recon-%d.zip", id))
	// Do not hold any database locks while streaming. Failure or process death
	// must never satisfy the receipt prerequisite.
	action := "DOWNLOAD"
	if err := writeZIP(ctx, w, names, files); err != nil {
		action = "DOWNLOAD_UNKNOWN"
	}
	logCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
	defer cancel()
	if err := d.Tx(logCtx, func(t pgx.Tx) error {
		if _, err := t.Exec(logCtx, `insert into delivery_event(delivery_id,action,actor) values($1,$2,$3)`, deliveryID, action, *u); err != nil {
			return err
		}
		if action == "DOWNLOAD_UNKNOWN" {
			if err := pg.Alert(logCtx, t, scope, date, action, strconv.FormatInt(deliveryID, 10), false); err != nil {
				return err
			}
		}
		return pg.Audit(logCtx, t, scope, *u, req, action, pg.Object{"report_id": id, "delivery_id": deliveryID})
	}); err != nil {
		slog.Error("download_event_failed", "request_id", req, "delivery_id", deliveryID)
	}
}

func writeZIP(ctx context.Context, w http.ResponseWriter, names []string, files map[string]*os.File) error {
	z := zip.NewWriter(w)
	for _, name := range names {
		if err := ctx.Err(); err != nil {
			return err
		}
		a, err := z.Create(name)
		if err != nil {
			return err
		}
		if _, err = io.Copy(a, files[name]); err != nil {
			return err
		}
	}
	if err := z.Close(); err != nil {
		return err
	}
	if err := http.NewResponseController(w).Flush(); err != nil {
		return err
	}
	return ctx.Err()
}
