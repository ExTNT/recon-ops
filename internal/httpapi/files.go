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
	"recon/db"
	"recon/internal/delivery"
	"recon/internal/ingest"
	"recon/internal/reconcile"
	"recon/internal/report"
	"recon/internal/storage"
	"recon/internal/store/pg"
	"strconv"
	"time"
)

var sealedUpload = pg.Problem{Status: http.StatusConflict, Code: "VERSION_SEALED"}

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
func (f uploaded) conflict(ctx context.Context, t pgx.Tx) (pg.Object, error) {
	if e := os.Link(f.temp, filepath.Join(filepath.Dir(f.temp), "conflict-"+f.hash)); e != nil && !os.IsExist(e) {
		return nil, e
	}
	if e := storage.Sync(filepath.Dir(f.temp)); e != nil {
		return nil, e
	}
	if _, e := t.Exec(ctx, `insert into day_control(scope_id,business_date) values($1,$2::text::date) on conflict do nothing`, f.Scope, f.Date); e != nil {
		return nil, e
	}
	if e := pg.Alert(ctx, t, f.Scope, f.Date, "VERSION_CONFLICT", f.Side+strconv.Itoa(f.Version)+"/"+f.hash, true); e != nil {
		return nil, e
	}
	return nil, pg.Conflict
}

func (f uploaded) register(ctx context.Context, t pgx.Tx, u string) (pg.Object, error) {
	// The bytes are durable before this short transaction. A failed commit leaves
	// an immutable name; a later identical submission can finish registration.
	if _, e := t.Exec(ctx, "select pg_advisory_xact_lock(hashtextextended($1,1))", filepath.Dir(f.final)); e != nil {
		return nil, e
	}
	var foreign, complete bool
	var recorded string
	var parts int
	if e := t.QueryRow(ctx, `select coalesce(bool_or(actor<>$5),false),
        coalesce(max(digest) filter(where name=$6),''),count(*) filter(where name<>'manifest.json'),
        exists(select from ingest_cursor where scope_id=$1 and business_date=$2::text::date
            and source=$3 and source_version=$4 and channel='uploads')
        from upload where scope_id=$1 and business_date=$2::text::date and source=$3 and source_version=$4`,
		f.Scope, f.Date, f.Side, f.Version, u, f.name).Scan(&foreign, &recorded, &parts, &complete); e != nil {
		return nil, e
	}
	if foreign {
		return nil, pg.Forbidden
	}
	// Even after losing the directory entry, a durable receipt binds the
	// original digest. Check before linking any file into a registered name.
	if recorded != "" {
		if recorded != f.hash {
			return f.conflict(ctx, t)
		}
	} else {
		if complete {
			return nil, sealedUpload
		}
		if f.name != "manifest.json" && parts >= reconcile.MaxParts {
			return nil, storage.ErrLimit
		}
	}
	if e := os.Link(f.temp, f.final); e != nil {
		if !os.IsExist(e) {
			return nil, e
		}
		// Concurrent identical receipts have already been checked under
		// the lock. For an observed file, recheck its identity before
		// adopting a previous orphan or trusting a recorded digest.
		if f.prior != nil || recorded == "" {
			now, err := os.Lstat(f.final)
			if err != nil || f.prior == nil || !os.SameFile(f.prior, now) || now.Size() != f.prior.Size() || !now.ModTime().Equal(f.prior.ModTime()) {
				return nil, errors.New("upload changed while awaiting registration")
			}
			if f.priorDigest != f.hash {
				return f.conflict(ctx, t)
			}
		}
	}
	if e := storage.Sync(filepath.Dir(f.final)); e != nil {
		return nil, e
	}
	args := []any{f.Scope, f.Date, f.Side, f.Version, f.name}
	tag, e := t.Exec(ctx, `insert into upload(scope_id,business_date,source,source_version,name,actor,digest) values($1,$2::text::date,$3,$4,$5,$6,$7) on conflict do nothing`, append(args, u, f.hash)...)
	if e != nil {
		return nil, e
	}
	if tag.RowsAffected() == 1 {
		if e := ingest.ObserveUpload(ctx, t, f.Identity); e != nil {
			return nil, e
		}
	}
	return pg.Get(ctx, t, `select id,name,digest,source_version,created_at from upload where scope_id=$1 and business_date=$2::text::date and source=$3 and source_version=$4 and name=$5`, args...)
}
func (s *Server) checkArtifact(ctx context.Context, auth func(pgx.Tx) error, scope string, id int64, digest string) error {
	d := s.DB
	var expected report.Binding
	if e := d.Tx(ctx, func(t pgx.Tx) error {
		if e := auth(t); e != nil {
			return e
		}
		return t.QueryRow(ctx, `select binding from (`+db.ReportBindingsSQL+`) c
			where c.scope_id=$1 and c.candidate_id=$2`, scope, id).Scan(&expected)
	}); e != nil {
		return e
	}
	if digest != expected.Digest {
		return pg.Conflict
	}
	// This includes candidates produced by older workers before the
	// database seal guard existed. Persist the freeze independently.
	if !expected.ControlsValid {
		if e := d.Tx(ctx, func(t pgx.Tx) error {
			return pg.Alert(ctx, t, scope, expected.BusinessDate, "INVARIANT_FAILED", "candidate/"+strconv.FormatInt(id, 10), true)
		}); e != nil {
			return e
		}
		return pg.Problem{Status: http.StatusConflict, Code: "INVARIANT_FAILED"}
	}
	root := d.C.Root + "/reports"
	if e := storage.Check(root, d.C.Instance); e != nil {
		return e
	}
	if e := expected.Verify(ctx, root); e != nil {
		return s.artifactError(ctx, expected, "candidate", id, e)
	}
	return nil
}

func (s *Server) artifactError(ctx context.Context, b report.Binding, kind string, id int64, cause error) error {
	if errors.Is(cause, context.Canceled) || errors.Is(cause, context.DeadlineExceeded) {
		return cause
	}
	check, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
	defer cancel()
	if e := s.DB.Tx(check, func(t pgx.Tx) error {
		return pg.Alert(check, t, b.ScopeID, b.BusinessDate, "ARTIFACT_INVALID", kind+"/"+strconv.FormatInt(id, 10), true)
	}); e != nil {
		return e
	}
	if errors.Is(cause, report.ErrBinding) || reconcile.Code(cause) == "INVARIANT_FAILED" {
		return pg.Problem{Status: http.StatusConflict, Code: "ARTIFACT_INVALID"}
	}
	return cause
}

func (s *Server) download(ctx context.Context, w http.ResponseWriter, req, scope string, id int64, authorize func(pgx.Tx) error, u *string, fail func(error)) {
	d := s.DB
	var expected report.Binding
	if e := d.Tx(ctx, func(t pgx.Tx) error {
		if e := authorize(t); e != nil {
			return e
		}
		return t.QueryRow(ctx, `select b.binding from report r join (`+db.ReportBindingsSQL+`) b
			on b.candidate_id=r.candidate_id and b.scope_id=r.scope_id
			join delivery d on d.report_id=r.id where r.id=$1 and r.scope_id=$2
			and d.recipient=$3 and d.state<>'FROZEN' and r.state='CURRENT'`, id, scope, *u).Scan(&expected)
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
	files, e := expected.Open(ctx, base)
	if e != nil {
		fail(s.artifactError(ctx, expected, "report", id, e))
		return
	}
	var transfer delivery.Transfer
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
		var err error
		transfer, err = delivery.StartDownload(ctx, t, scope, *u, id, req, d.C.Boot)
		return err
	}); e != nil {
		fail(e)
		return
	}
	w.Header().Set("Content-Type", "application/zip")
	w.Header().Set("Cache-Control", "private, no-store")
	w.Header().Set("Content-Disposition", fmt.Sprintf("attachment; filename=recon-%d.zip", id))
	// Do not hold any database locks while streaming. Failure or process death
	// must never satisfy the receipt prerequisite.
	sent := writeZIP(ctx, w, names, files) == nil
	logCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
	defer cancel()
	if err := d.Tx(logCtx, func(t pgx.Tx) error { return transfer.Finish(logCtx, t, sent) }); err != nil {
		slog.Error("download_event_failed", "request_id", req, "delivery_id", transfer.DeliveryID, "start_event_id", transfer.StartEventID)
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
