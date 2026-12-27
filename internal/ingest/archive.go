package ingest

import (
	"context"
	"errors"
	"io"
	"os"
	"path/filepath"
	"strings"

	"recon/internal/reconcile"
	"recon/internal/storage"
	"recon/internal/store/pg"
)

type sourceFile struct {
	Actor  string
	Digest string
}
type cursor struct {
	Recovered bool
	Channel   string
	Version   int
	Names     []string
	Stamp     string
	Key       string
	PartCount int
	Missing   []int
}
type copyReader struct {
	ctx context.Context
	io.Reader
}

func (r copyReader) Read(b []byte) (int, error) {
	if err := r.ctx.Err(); err != nil {
		return 0, err
	}
	return r.Reader.Read(b)
}

// Archive returns only after all files and the immutable name are durable.
// A concurrent writer may publish the same content-addressed directory first.
func Archive(base, src string, a Identity) (string, error) {
	s, e := os.Lstat(src)
	if e != nil {
		return "", e
	}
	if !s.IsDir() {
		return "", unsafe
	}
	uid, e := dirOwner(src, false)
	if e != nil {
		return "", e
	}
	v, err := archive(context.Background(), base, src, a, permission{uid: uid}, nil)
	if reconcile.Code(err) == "MISSING_PART" {
		return "", os.ErrNotExist
	}
	return v.Key, err
}

func archive(ctx context.Context, base, src string, a Identity, p permission, receipts map[string]sourceFile) (cursor, error) {
	token := cursor{Version: a.Version, Channel: "inbox"}
	if p.uploads {
		token.Channel = "uploads"
	}
	dir, e := a.Dir(base)
	if e != nil {
		return token, e
	}
	if e = os.MkdirAll(dir, 0750); e != nil {
		return token, e
	}
	tmp, e := os.MkdirTemp(dir, ".pending-")
	if e != nil {
		return token, e
	}
	defer os.RemoveAll(tmp)
	var meta, all strings.Builder
	copyOne := func(name string, max int64) error {
		f, e := reconcile.OpenFile(filepath.Join(src, name))
		if e != nil {
			return e
		}
		defer f.Close()
		info, e := f.Stat()
		if e != nil {
			return e
		}
		fp, e := p.fingerprint(name, info)
		if e != nil {
			return e
		}
		if info.Size() > max {
			return &reconcile.Error{Code: "RESOURCE_LIMIT"}
		}
		if free, ok := storage.Space(tmp); !ok || free < info.Size() {
			return &reconcile.Error{Code: "RESOURCE_LIMIT"}
		}
		digest, e := storage.Put(filepath.Join(tmp, name), copyReader{ctx, f}, max)
		if errors.Is(e, storage.ErrLimit) {
			return &reconcile.Error{Code: "RESOURCE_LIMIT"}
		}
		if e != nil {
			return e
		}
		if p.uploads {
			r, ok := receipts[name]
			if !ok {
				return os.ErrNotExist
			}
			if r.Actor != receipts["manifest.json"].Actor || r.Digest != digest {
				return &reconcile.Error{Code: "UPLOAD_CONFLICT"}
			}
		}
		all.WriteString(digest)
		meta.WriteString(fp)
		token.Names = append(token.Names, name)
		return nil
	}
	if e = copyOne("manifest.json", reconcile.MaxManifest); e != nil {
		return token, e
	}
	m, e := reconcile.ReadManifest(tmp)
	if e != nil && reconcile.Code(e) != "INVALID_MANIFEST" {
		return token, e
	}
	if e == nil {
		// Inventory all declared parts before copying any large file. This
		// pass can only defer work. Acceptance still requires a complete
		// descriptor-based read, authority check, digest and final snapshot.
		token.PartCount = m.PartCount
		for _, part := range m.Parts {
			if err := ctx.Err(); err != nil {
				return token, err
			}
			info, err := os.Lstat(filepath.Join(src, part.Name))
			_, registered := receipts[part.Name]
			if os.IsNotExist(err) || (err == nil && p.uploads && !registered) {
				token.Missing = append(token.Missing, part.PartNo)
				continue
			}
			if err != nil {
				return token, err
			}
			if _, err = p.fingerprint(part.Name, info); err != nil {
				return token, err
			}
		}
		if len(token.Missing) > 0 {
			return token, &reconcile.Error{Code: "MISSING_PART", Source: a.Side, PartNo: token.Missing[0]}
		}
	}
	for _, part := range m.Parts {
		if e = copyOne(part.Name, reconcile.MaxPartBytes); e != nil {
			if errors.Is(e, os.ErrNotExist) {
				token.Missing = []int{part.PartNo}
				return token, &reconcile.Error{Code: "MISSING_PART", Source: a.Side, PartNo: part.PartNo}
			}
			return token, e
		}
	}
	token.Stamp, e = snapshot(src, token.Names, p)
	if e != nil {
		return token, e
	}
	if token.Stamp != pg.Hash(meta.String()) {
		return token, &reconcile.Error{Code: "SOURCE_CHANGED"}
	}
	if p.uploads {
		if _, e = storage.Put(filepath.Join(tmp, ".uploaded"), strings.NewReader(receipts["manifest.json"].Actor), 256); e != nil {
			return token, e
		}
	}
	target := filepath.Join(dir, pg.Hash(all.String()))
	if e = storage.Sync(tmp); e != nil {
		return token, e
	}
	if err := os.Rename(tmp, target); err != nil {
		st, check := os.Lstat(target)
		if check != nil || !st.IsDir() {
			return token, err
		}
		if e = verifyArchive(target); e != nil {
			return token, e
		}
	}
	if e = storage.SyncSubtree(filepath.Clean(base), dir); e != nil {
		return token, e
	}
	token.Key, e = filepath.Rel(base, target)
	return token, e
}

// Orphans are accepted only under the exact name derived from the actual
// archived bytes, including bad files which may have to be quarantined.
func verifyArchive(path string) error {
	digest, e := reconcile.Digest(path + "/manifest.json")
	if e != nil {
		return e
	}
	m, e := reconcile.ReadManifest(path)
	if e != nil && reconcile.Code(e) != "INVALID_MANIFEST" {
		return e
	}
	var hashes strings.Builder
	hashes.WriteString(digest)
	for _, part := range m.Parts {
		h, e := reconcile.Digest(path + "/" + part.Name)
		if e != nil {
			return e
		}
		hashes.WriteString(h)
	}
	if pg.Hash(hashes.String()) != filepath.Base(path) {
		return &reconcile.Error{Code: "ARCHIVE_INVALID"}
	}
	return nil
}
