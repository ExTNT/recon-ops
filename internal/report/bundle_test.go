package report

import (
	"bytes"
	"context"
	"errors"
	"io"
	"os"
	"path/filepath"
	"testing"

	"recon/internal/reconcile"
)

func TestBundlePinsAllFiles(t *testing.T) {
	ctx := t.Context()
	root := t.TempDir()
	dir := filepath.Join(root, "report")
	t.Cleanup(func() { _ = os.Chmod(dir, 0700) })
	result, err := Create(ctx, dir, metadata(t), reconcile.Options{}, nil)
	if err != nil {
		t.Fatal(err)
	}
	cancelled, cancel := context.WithCancel(ctx)
	cancel()
	if fs, e := OpenBundle(cancelled, dir, result.Digest); !errors.Is(e, context.Canceled) || fs != nil {
		t.Fatal("cancellation leaked a bundle", e)
	}
	if f, e := OpenVerified(ctx, dir, result.Digest, "../manifest.json"); f != nil || e == nil {
		t.Fatal("untrusted filename")
	}
	fs, err := OpenBundle(ctx, dir, result.Digest)
	if err != nil || len(fs) != 4 {
		t.Fatal(err, len(fs))
	}
	for _, f := range fs {
		defer f.Close()
	}
	if err = os.Chmod(dir, 0700); err != nil {
		t.Fatal(err)
	}
	for _, name := range []string{summary, controls, differences, index} {
		path := filepath.Join(dir, name)
		original, e := os.ReadFile(path)
		if e != nil {
			t.Fatal(e)
		}
		if e = os.Rename(path, path+".old"); e != nil {
			t.Fatal(e)
		}
		if e = os.WriteFile(path, []byte("replaced"), 0400); e != nil {
			t.Fatal(e)
		}
		f := fs[name]
		if f == nil {
			t.Fatal("missing descriptor", name)
		}
		got, e := io.ReadAll(f)
		if e != nil || !bytes.Equal(got, original) {
			t.Fatal("not the checked descriptor", name, e)
		}
		if another, e := OpenBundle(ctx, dir, result.Digest); another != nil || e == nil {
			t.Fatal("accepted member replacement", name)
		}
		if e = os.Rename(path+".old", path); e != nil {
			t.Fatal(e)
		}
	}
	if err := Verify(ctx, dir, result.Digest); err != nil {
		t.Fatal(err)
	}
}
