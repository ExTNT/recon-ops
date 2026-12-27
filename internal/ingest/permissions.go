package ingest

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"syscall"

	"recon/internal/reconcile"
	"recon/internal/store/pg"
)

type permission struct {
	uid     uint32
	strict  bool
	uploads bool
}

var unsafe = &reconcile.Error{Code: "SOURCE_PERMISSION"}

func dirOwner(p string, private bool) (uint32, error) {
	info, e := os.Lstat(p)
	if e != nil {
		return 0, e
	}
	if !info.IsDir() || info.Mode().Perm()&0022 != 0 || private && info.Mode().Perm()&0007 != 0 {
		return 0, unsafe
	}
	return info.Sys().(*syscall.Stat_t).Uid, nil
}

// Scope and day directories assign the two independent delivery identities.
// A producer may create versions under its own root, never choose its side.
func authority(version, channel, mode string) (permission, error) {
	rule := permission{strict: mode != "TEST", uploads: channel == "uploads"}
	side := filepath.Dir(version)
	day := filepath.Dir(side)
	scope := filepath.Dir(day)
	root := filepath.Dir(scope)
	scanner := uint32(os.Geteuid())
	for _, p := range []string{root, scope, day} {
		owner, e := dirOwner(p, false)
		if e != nil {
			return rule, e
		}
		if rule.uploads && owner != scanner || !rule.uploads && rule.strict && owner != 0 {
			return rule, unsafe
		}
	}
	id, e := dirOwner(side, rule.strict)
	if e != nil {
		return rule, e
	}
	owner, e := dirOwner(version, rule.strict)
	if e != nil {
		return rule, e
	}
	if owner != id || rule.uploads && id != scanner {
		return rule, unsafe
	}
	if rule.strict && !rule.uploads {
		if id == 0 || id == scanner {
			return rule, unsafe
		}
		peer := "A"
		if filepath.Base(side) == "A" {
			peer = "B"
		}
		other, e := dirOwner(filepath.Join(day, peer), true)
		if e != nil && !os.IsNotExist(e) {
			return rule, e
		}
		if e == nil && id == other {
			return rule, unsafe
		}
	}
	rule.uid = id
	return rule, nil
}
func (p permission) fingerprint(name string, s os.FileInfo) (string, error) {
	if !s.Mode().IsRegular() || s.Mode().Perm()&0022 != 0 || p.strict && s.Mode().Perm()&0007 != 0 {
		return "", unsafe
	}
	stat := s.Sys().(*syscall.Stat_t)
	if stat.Uid != p.uid || !p.uploads && stat.Nlink != 1 {
		return "", unsafe
	}
	// ctime changes on every unprivileged byte or metadata modification even
	// when an upstream restores the former mtime after a same-size overwrite.
	return fmt.Sprintf("%s:%d:%d:%d:%d:%d:%d:%d:%d:%d\n", name, stat.Dev, stat.Ino, stat.Uid, stat.Gid, stat.Size, stat.Mtim.Sec, stat.Mtim.Nsec, stat.Ctim.Sec, stat.Ctim.Nsec), nil
}
func snapshot(dir string, names []string, p permission) (string, error) {
	var b strings.Builder
	for _, name := range names {
		if !Name.MatchString(name) {
			return "", unsafe
		}
		s, e := os.Lstat(filepath.Join(dir, name))
		if e != nil {
			return "", e
		}
		fp, e := p.fingerprint(name, s)
		if e != nil {
			return "", e
		}
		b.WriteString(fp)
	}
	return pg.Hash(b.String()), nil
}
