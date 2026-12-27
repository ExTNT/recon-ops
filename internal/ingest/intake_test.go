package ingest

import (
	"os"
	"path/filepath"
	"testing"
)

func TestArchive(t *testing.T) {
	src := "../../tests/fixtures/offset/A"
	root := t.TempDir()
	a := Identity{"TEST01", "2026-12-18", "A", 1}
	k, e := Archive(root, src, a)
	if e != nil {
		t.Fatal(e)
	}
	if j, e := Archive(root, src, a); e != nil || k != j {
		t.Fatal(j, e)
	}
	tmp := t.TempDir()
	b, _ := os.ReadFile(src + "/manifest.json")
	os.WriteFile(tmp+"/manifest.json", b, 0600)
	if _, e = Archive(root, tmp, a); !os.IsNotExist(e) {
		t.Fatalf("missing part %v", e)
	}
	if e = os.Symlink(filepath.Join(tmp, "manifest.json"), tmp+"/trades-001.csv"); e != nil {
		t.Fatal(e)
	}
	if _, e = Archive(root, tmp, a); e == nil {
		t.Fatal("symlink")
	}
}

func TestRejectedSourcePermissions(t *testing.T) {
	root := t.TempDir()
	dir := root + "/TEST01/2026-12-18/A/1"
	if e := os.MkdirAll(dir, 0700); e != nil {
		t.Fatal(e)
	}
	if _, e := authority(dir, "inbox", "PRODUCTION"); e == nil {
		t.Fatal("uncontrolled test owner granted production access")
	}
	if _, e := authority(dir, "inbox", "TEST"); e != nil {
		t.Fatal(e)
	}
	if e := os.Chmod(dir, 0777); e != nil {
		t.Fatal(e)
	}
	if _, e := authority(dir, "inbox", "TEST"); e == nil {
		t.Fatal("world writable directory")
	}
}
func TestFingerprint(t *testing.T) {
	p := t.TempDir() + "/manifest.json"
	if err := os.WriteFile(p, []byte("before"), 0600); err != nil {
		t.Fatal(err)
	}
	st, err := os.Stat(p)
	if err != nil {
		t.Fatal(err)
	}
	stamp := func() string {
		fp, e := snapshot(filepath.Dir(p), []string{"manifest.json"}, permission{uid: uint32(os.Getuid())})
		if e != nil {
			t.Fatal(e)
		}
		return fp
	}
	first := stamp()
	if stamp() != first {
		t.Fatal("unstable cursor")
	}
	if err = os.WriteFile(p, []byte("after!"), 0600); err != nil {
		t.Fatal(err)
	}
	if err = os.Chtimes(p, st.ModTime(), st.ModTime()); err != nil {
		t.Fatal(err)
	}
	if stamp() == first {
		t.Fatal("mtime spoof missed replacement")
	}
}

func TestNoYearZeroInput(t *testing.T) {
	if (Identity{"TEST01", "0000-01-01", "A", 1}).Valid() {
		t.Fatal("PostgreSQL cannot store year zero")
	}
}
