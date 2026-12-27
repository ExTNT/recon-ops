package ingest

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"slices"
	"strconv"

	"github.com/jackc/pgx/v5"
	"recon/internal/reconcile"
	"recon/internal/storage"
	"recon/internal/store/pg"
)

type archived struct {
	Key   string
	Files []struct {
		Name  string
		Bytes int64
	}
}

// The scan catches absent or truncated archived parts before doing business
// work. Content verification is performed on actual reads, not from metadata.
func (a archived) present(dir string) bool {
	if info, e := os.Lstat(filepath.Join(dir, "manifest.json")); e != nil || !info.Mode().IsRegular() {
		return false
	}
	for _, part := range a.Files {
		if !Name.MatchString(part.Name) {
			return false
		}
		st, e := os.Lstat(filepath.Join(dir, part.Name))
		if e != nil || !st.Mode().IsRegular() || st.Size() != part.Bytes {
			return false
		}
	}
	return true
}

type partition struct {
	date, side, mode string
	late             bool
	markers          []cursor
	known            []archived
}

// Page on the immutable day and side, not source timestamps. An old directory
// can receive a late part or a same-version conflict at any future scan.
func Scan(ctx context.Context, d *pg.DB, scope string) error {
	for _, v := range []string{"archive", "uploads", "inbox"} {
		if err := storage.Check(d.C.Root+"/"+v, d.C.Instance); err != nil {
			return err
		}
	}
	date, side := "0001-01-01", ""
	for {
		rows, e := d.Query(ctx, `select e.business_date::text,e.source,s.mode,e.arrival<clock_timestamp(),
 coalesce((select jsonb_agg(jsonb_build_object('Version',i.source_version,'Channel',i.channel,'Names',i.names,'Stamp',i.stamp,'Key',i.archive_key)) from ingest_cursor i where i.scope_id=e.scope_id and i.business_date=e.business_date and i.source=e.source),'[]'::jsonb),
 coalesce((select jsonb_agg(jsonb_build_object('Key',m.archive_key,'Files',
    (select jsonb_agg(jsonb_build_object('Name',f.name,'Bytes',f.bytes)) from input_file f where f.manifest_id=m.id))) from input_manifest m where m.scope_id=e.scope_id and m.business_date=e.business_date and m.source=e.source),'[]'::jsonb)
 from expected_delivery e join scope s on s.id=e.scope_id
 where e.scope_id=$1 and not e.retired and s.enabled and (e.business_date,e.source)>($2::text::date,$3)
 order by e.business_date,e.source limit 128`, scope, date, side)
		if e != nil {
			return e
		}
		parts, e := pgx.CollectRows(rows, func(r pgx.CollectableRow) (partition, error) {
			var p partition
			err := r.Scan(&p.date, &p.side, &p.mode, &p.late, &p.markers, &p.known)
			return p, err
		})
		if e != nil {
			return e
		}
		if len(parts) == 0 {
			return nil
		}
		for _, p := range parts {
			if err := ctx.Err(); err != nil {
				return err
			}
			if err := p.scan(ctx, d, scope); err != nil {
				return err
			}
			date, side = p.date, p.side
		}
	}
}

func (a Identity) alert(ctx context.Context, d *pg.DB, code string, freeze bool, details ...string) error {
	key := a.Side + strconv.Itoa(a.Version)
	if len(details) > 0 {
		key += "/" + details[0]
	}
	return d.Tx(ctx, func(t pgx.Tx) error {
		if e := d.Gate(ctx, t); e != nil {
			return e
		}
		if _, e := pg.Lock(ctx, t, a.Scope, a.Date); e != nil {
			return e
		}
		return pg.Alert(ctx, t, a.Scope, a.Date, code, key, freeze)
	})
}
func (a Identity) uploadProof(ctx context.Context, d *pg.DB) (map[string]sourceFile, error) {
	rows, err := d.Query(ctx, `select name,digest,actor from upload where scope_id=$1 and business_date=$2::text::date and source=$3 and source_version=$4`, a.Scope, a.Date, a.Side, a.Version)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	proof := make(map[string]sourceFile)
	for rows.Next() {
		var name string
		var r sourceFile
		if e := rows.Scan(&name, &r.Digest, &r.Actor); e != nil {
			return nil, e
		}
		proof[name] = r
	}
	return proof, rows.Err()
}

func (p partition) scan(ctx context.Context, d *pg.DB, scope string) error {
	a := Identity{Scope: scope, Date: p.date, Side: p.side}
	known := map[string]archived{}
	for _, key := range p.known {
		known[key.Key] = key
	}
	pending := map[int][]string{}
	var versions []int
	archiveRoot := d.C.Root + "/archive"
	for _, channel := range []string{"archive", "inbox", "uploads"} {
		root, err := storage.Join(d.C.Root+"/"+channel, scope, p.date, p.side)
		if err != nil {
			if e := a.alert(ctx, d, "UNSAFE_PATH", true); e != nil {
				return e
			}
			continue
		}
		entries, e := os.ReadDir(root)
		if os.IsNotExist(e) {
			continue
		}
		if e != nil {
			return e
		}
		for _, ver := range entries {
			n, err := strconv.Atoi(ver.Name())
			a.Version = n
			if err != nil || !a.Valid() || strconv.Itoa(n) != ver.Name() {
				continue
			}
			if !ver.IsDir() {
				if e := a.alert(ctx, d, "UNSAFE_PATH", channel == "archive"); e != nil {
					return e
				}
				continue
			}
			if _, exists := pending[n]; !exists {
				versions = append(versions, n)
			}
			pending[n] = append(pending[n], channel)
		}
	}
	// Versions may be split across portal uploads, directory delivery and
	// crash recovery. Resolve all three channels in one numeric ordering.
	slices.Sort(versions)
	for _, n := range versions {
		a.Version = n
		for _, channel := range pending[n] {
			if err := ctx.Err(); err != nil {
				return err
			}
			if channel == "archive" {
				path, e := a.Dir(archiveRoot)
				if e != nil {
					return e
				}
				entries, e := os.ReadDir(path)
				if e != nil {
					return e
				}
				for _, entry := range entries {
					if !keyRE.MatchString(entry.Name()) {
						continue
					}
					dir := filepath.Join(path, entry.Name())
					key, e := filepath.Rel(archiveRoot, dir)
					if e != nil {
						return e
					}
					if !entry.IsDir() {
						if e = a.alert(ctx, d, "ARCHIVE_INVALID", true); e != nil {
							return e
						}
						continue
					}
					if saved, ok := known[key]; ok {
						if saved.present(dir) {
							delete(known, key)
						}
						continue
					}
					actor := "recovery"
					uploaded := false
					if st, e := os.Lstat(filepath.Join(dir, ".uploaded")); e == nil {
						if !st.Mode().IsRegular() || st.Size() > 256 {
							return unsafe
						}
						b, e := os.ReadFile(filepath.Join(dir, ".uploaded"))
						if e != nil {
							return e
						}
						actor = string(b)
						uploaded = true
					} else if !os.IsNotExist(e) {
						return e
					}
					if uploaded {
						proof, err := a.uploadProof(ctx, d)
						if err != nil {
							return err
						}
						if !validProof(actor, proof, dir) {
							if err := a.alert(ctx, d, "UPLOAD_CONFLICT", true); err != nil {
								return err
							}
							continue
						}
					}
					if e = verifyArchive(dir); e != nil {
						if err := a.alert(ctx, d, "ARCHIVE_INVALID", true); err != nil {
							return err
						}
						continue
					}
					origin := "inbox"
					if uploaded {
						origin = "uploads"
					}
					if e = register(ctx, d, a, key, actor, &cursor{Channel: origin, Recovered: true}); e != nil {
						return e
					}
				}
			} else if err := p.receive(ctx, d, a, channel); err != nil {
				return err
			}
		}
	}
	for key := range known {
		a.Version, _ = strconv.Atoi(filepath.Base(filepath.Dir(key)))
		if e := a.alert(ctx, d, "ARCHIVE_MISSING", true); e != nil {
			return e
		}
	}
	return nil
}

func (p partition) receive(ctx context.Context, d *pg.DB, a Identity, channel string) error {
	src, e := a.Dir(d.C.Root + "/" + channel)
	if e != nil {
		return a.alert(ctx, d, "UNSAFE_PATH", false)
	}
	_, manifestErr := os.Lstat(src + "/manifest.json")
	if manifestErr != nil && !os.IsNotExist(manifestErr) {
		return manifestErr
	}
	rule, e := authority(src, channel, p.mode)
	if e != nil {
		return a.alert(ctx, d, "SOURCE_PERMISSION", false)
	}
	if os.IsNotExist(manifestErr) {
		// Portal progress comes from committed receipts, not orphan bytes.
		if rule.uploads {
			return nil
		}
		n, err := countReady(ctx, src, rule)
		if err != nil {
			if ctx.Err() != nil {
				return ctx.Err()
			}
			return a.alert(ctx, d, reconcile.Code(err), false)
		}
		if n == 0 {
			return nil
		}
		return a.observe(ctx, d, channel, "WAITING_MANIFEST", n, 0, nil, 0, false)
	}
	for _, m := range p.markers {
		if m.Version != a.Version || m.Channel != channel {
			continue
		}
		stamp, err := snapshot(src, m.Names, rule)
		if err == nil && stamp == m.Stamp {
			return nil
		}
	}
	actor := "source:" + a.Side
	var receipts map[string]sourceFile
	if rule.uploads {
		receipts, e = a.uploadProof(ctx, d)
		if e != nil {
			return e
		}
		actor = receipts["manifest.json"].Actor
		if actor == "" {
			return nil
		}
	}
	mark, e := archive(ctx, d.C.Root+"/archive", src, a, rule, receipts)
	if e != nil {
		var detail *reconcile.Error
		if errors.As(e, &detail) && detail.Code == "MISSING_PART" {
			if mark.PartCount > 0 && len(mark.Missing) > 0 {
				return a.observe(ctx, d, channel, "WAITING_PARTS", mark.PartCount-len(mark.Missing), mark.PartCount, mark.Missing, len(receipts), p.late)
			}
			if p.late {
				return a.alert(ctx, d, "MISSING_PART", false, "part="+strconv.Itoa(detail.PartNo))
			}
			return nil
		}
		if errors.Is(e, os.ErrNotExist) {
			if p.late {
				return a.alert(ctx, d, "MISSING_PART", false)
			}
			return nil
		}
		if ctx.Err() != nil {
			return ctx.Err()
		}
		code := reconcile.Code(e)
		return a.alert(ctx, d, code, code == "ARCHIVE_INVALID" || code == "UPLOAD_CONFLICT")
	}
	return register(ctx, d, a, mark.Key, actor, &mark)
}

func validProof(actor string, proof map[string]sourceFile, dir string) bool {
	valid := func(name string) bool {
		r, ok := proof[name]
		if !ok || actor == "" || r.Actor != actor {
			return false
		}
		digest, e := reconcile.Digest(filepath.Join(dir, name))
		return e == nil && r.Digest == digest
	}
	if !valid("manifest.json") {
		return false
	}
	m, e := reconcile.ReadManifest(dir)
	if e != nil {
		return reconcile.Code(e) == "INVALID_MANIFEST"
	}
	for _, p := range m.Parts {
		if !valid(p.Name) {
			return false
		}
	}
	return true
}
