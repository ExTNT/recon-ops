package storage

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestIsolation(t *testing.T) {
	p := t.TempDir()
	if Check(p, "test") == nil {
		t.Fatal("no marker")
	}
	os.WriteFile(p+"/.recon-instance", []byte("test"), 0444)
	if e := Check(p, "test"); e != nil {
		t.Fatal(e)
	}
	if Check(p, "other") == nil {
		t.Fatal("foreign volume")
	}
	os.Symlink(p, p+"/link")
	if _, e := Join(p, "link", "a"); e == nil {
		t.Fatal("symlink")
	}
	if _, e := Join(p, "..", "a"); e == nil {
		t.Fatal("traversal")
	}
	f := filepath.Join(p, "a")
	if _, e := Put(f, strings.NewReader("abc"), 2); e == nil {
		t.Fatal("limit")
	}
	if _, e := os.Stat(f); !os.IsNotExist(e) {
		t.Fatal("partial file")
	}
	if _, e := Put(f, strings.NewReader("abc"), 3); e != nil {
		t.Fatal(e)
	}
	if _, e := Put(f, strings.NewReader("xyz"), 3); e == nil {
		t.Fatal("overwrite")
	}
}

func TestSyncSubtree(t *testing.T) {
	volume := t.TempDir()
	path := filepath.Join(volume, "TEST01", "2026-12-18", "B", "1")
	if e := os.MkdirAll(path, 0750); e != nil {
		t.Fatal(e)
	}
	if e := SyncSubtree(volume, path); e != nil {
		t.Fatal(e)
	}
	if e := os.Symlink(path, filepath.Join(volume, "alias")); e != nil {
		t.Fatal(e)
	}
	if e := os.WriteFile(filepath.Join(volume, "file"), []byte("data"), 0600); e != nil {
		t.Fatal(e)
	}
	for _, wrong := range []string{filepath.Dir(volume), volume + "/alias", volume + "/missing", volume + "/file", path + "/../1"} {
		if SyncSubtree(volume, wrong) == nil {
			t.Errorf("unsafe sync path accepted: %s", wrong)
		}
	}
}
