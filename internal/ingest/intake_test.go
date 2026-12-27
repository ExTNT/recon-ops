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
