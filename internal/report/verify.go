package report

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"recon/internal/reconcile"
)

func Verify(ctx context.Context, dir, digest string) error {
	f, e := OpenVerified(ctx, dir, digest, index)
	if e != nil {
		return e
	}
	return f.Close()
}

// OpenVerified pins the exact checked descriptor, including for CSV downloads.
func OpenVerified(ctx context.Context, dir, digest, name string) (*os.File, error) {
	if name != index && name != differences && name != controls && name != summary {
		return nil, invalid()
	}
	files, err := OpenBundle(ctx, dir, digest)
	if err != nil {
		return nil, err
	}
	for n, f := range files {
		if n != name {
			f.Close()
		}
	}
	return files[name], nil
}

// OpenBundle reads each member once. On success the caller owns all four
// descriptors, pinned at byte zero even if their paths are subsequently replaced.
func OpenBundle(ctx context.Context, dir, digest string) (map[string]*os.File, error) {
	if e := ctx.Err(); e != nil {
		return nil, e
	}
	files := make(map[string]*os.File, 4)
	defer func() {
		for _, f := range files {
			f.Close()
		}
	}()
	f, e := reconcile.OpenFile(filepath.Join(dir, index))
	if e != nil {
		return nil, e
	}
	files[index] = f
	b, e := io.ReadAll(io.LimitReader(f, 1<<20))
	if e != nil {
		return nil, e
	}
	sum := sha256.Sum256(b)
	var m manifest
	if len(b) >= 1<<20 || hex.EncodeToString(sum[:]) != digest || json.Unmarshal(b, &m) != nil || !m.Summary.Conserved || len(m.Files) != 3 {
		return nil, invalid()
	}
	if m.Files[0].Rows != m.Summary.Different+m.Summary.OnlyA+m.Summary.OnlyB || m.Files[1].Rows < 1 || m.Files[2].Rows != 1 {
		return nil, invalid()
	}
	buf := make([]byte, 128<<10)
	for i, file := range m.Files {
		if file.Name != []string{differences, controls, summary}[i] {
			return nil, invalid()
		}
		f, e := reconcile.OpenFile(filepath.Join(dir, file.Name))
		if e != nil {
			return nil, e
		}
		files[file.Name] = f
		if err := verifyFile(ctx, f, buf, file); err != nil {
			return nil, err
		}
	}
	for _, f := range files {
		if _, err := f.Seek(0, io.SeekStart); err != nil {
			return nil, err
		}
	}
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	result := files
	files = nil
	return result, nil
}

func verifyFile(ctx context.Context, f *os.File, buf []byte, m file) error {
	h := sha256.New()
	var size, rows int64
	for {
		if e := ctx.Err(); e != nil {
			return e
		}
		n, e := f.Read(buf)
		h.Write(buf[:n])
		size += int64(n)
		rows += int64(bytes.Count(buf[:n], []byte{'\n'}))
		if size > m.Size {
			return invalid()
		}
		if e == io.EOF {
			break
		}
		if e != nil {
			return e
		}
	}
	if m.Name != summary {
		rows--
	}
	if size != m.Size || rows != m.Rows || hex.EncodeToString(h.Sum(nil)) != m.SHA256 {
		return invalid()
	}
	return nil
}
