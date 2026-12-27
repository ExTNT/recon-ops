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
