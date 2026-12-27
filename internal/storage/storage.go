// Package storage confines writes to instance-owned volumes. The host and
// pod init gate verify mount identity before these process-level checks.
package storage

import (
	"crypto/sha256"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
	"syscall"
)

var ErrLimit = errors.New("RESOURCE_LIMIT")

func Check(p, id string) error {
	real, e := filepath.EvalSymlinks(p)
	if e != nil || real != p {
		return errors.New("invalid path")
	}
	st, e := os.Stat(p)
	if e != nil || !st.IsDir() || st.Mode().Perm()&0022 != 0 {
		return errors.New("unsafe volume permissions")
	}
	f := p + "/.recon-instance"
	st, e = os.Lstat(f)
	if e != nil || !st.Mode().IsRegular() || st.Size() > 128 || st.Mode().Perm()&0022 != 0 {
		return errors.New("invalid marker")
	}
	b, e := os.ReadFile(f)
	if e != nil || strings.TrimSpace(string(b)) != id {
		return errors.New("foreign volume")
	}
	return nil
}
func Space(p string) (int64, bool) {
	var s syscall.Statfs_t
	if syscall.Statfs(p, &s) != nil {
		return 0, false
	}
	return int64(s.Bavail) * s.Bsize, s.Blocks > 0 && s.Bavail*100 > s.Blocks*15 && (s.Files == 0 || s.Ffree*100 > s.Files*15)
}
func Join(p string, parts ...string) (string, error) {
	for _, s := range parts {
		if s == "." || s == ".." || s == "" || filepath.Base(s) != s {
			return "", errors.New("bad path component")
		}
		p = filepath.Join(p, s)
		st, e := os.Lstat(p)
		if os.IsNotExist(e) {
			continue
		}
		if e != nil {
			return "", e
		}
		if st.Mode()&os.ModeSymlink != 0 {
			return "", errors.New("symlink refused")
		}
	}
	return p, nil
}
func Sync(p string) error {
	d, e := os.Open(p)
	if e != nil {
		return e
	}
	defer d.Close()
	return d.Sync()
}

// SyncSubtree makes newly created directory entries durable through the
// volume root. Syncing a file and just its leaf directory misses new parents.
func SyncSubtree(volume, dir string) error {
	rel, e := filepath.Rel(volume, dir)
	if e != nil || !filepath.IsLocal(rel) || volume != filepath.Clean(volume) || dir != filepath.Clean(dir) {
		return errors.New("invalid volume subdirectory")
	}
	real, e := filepath.EvalSymlinks(dir)
	if e != nil || real != dir {
		return errors.New("unsafe volume subdirectory")
	}
	for {
		info, e := os.Lstat(dir)
		if e != nil {
			return e
		}
		if !info.IsDir() {
			return errors.New("directory required")
		}
		if e := Sync(dir); e != nil {
			return e
		}
		if dir == volume {
			return nil
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			return errors.New("missing volume root")
		}
		dir = parent
	}
}

// Put synchronises before link. An existing name can never be replaced.
func Put(path string, r io.Reader, max int64) (string, error) {
	parent := filepath.Dir(path)
	f, e := os.CreateTemp(parent, ".part-")
	if e != nil {
		return "", e
	}
	defer os.Remove(f.Name())
	defer f.Close()
	h := sha256.New()
	n, e := io.Copy(io.MultiWriter(f, h), io.LimitReader(r, max+1))
	if e != nil {
		return "", e
	}
	if n > max {
		return "", ErrLimit
	}
	if e = f.Chmod(0440); e != nil {
		return "", e
	}
	if e = f.Sync(); e != nil {
		return "", e
	}
	if e = f.Close(); e != nil {
		return "", e
	}
	digest := fmt.Sprintf("%x", h.Sum(nil))
	if e = os.Link(f.Name(), path); e != nil {
		return digest, e
	}
	return digest, Sync(parent)
}
