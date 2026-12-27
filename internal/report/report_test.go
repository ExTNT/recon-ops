package report

import (
	"errors"
	"os"
	"path/filepath"
	"recon/internal/reconcile"
	"testing"
)

const base = "../../tests/fixtures/offset/"

func metadata(t *testing.T) Meta {
	t.Helper()
	a, e := reconcile.Digest(base + "A/manifest.json")
	if e != nil {
		t.Fatal(e)
	}
	b, e := reconcile.Digest(base + "B/manifest.json")
	if e != nil {
		t.Fatal(e)
	}
	return Meta{ScopeID: "TEST01", BusinessDate: "2026-12-18", DirA: base + "A", DirB: base + "B", DigestA: a, DigestB: b, RuleVersion: "v1", Build: "build-1", AttemptID: "attempt-1", SnapshotID: "snapshot-1", Revision: 1}
}
func TestReport(t *testing.T) {
	m := metadata(t)
	root := t.TempDir()
	opts := reconcile.Options{WorkDir: root}
	p := filepath.Join(root, "1", "attempt-1")
	t.Cleanup(func() { _ = os.Chmod(p, 0700) })
	count := 0
	first, e := Create(t.Context(), p, m, opts, func(rows []reconcile.Difference) error { count += len(rows); return nil })
	if e != nil || count != 2 || len(first.Controls) != 1 || !first.Summary.Conserved {
		t.Fatal(e, count, first)
	}
	if err := Verify(t.Context(), p, first.Digest); err != nil {
		t.Fatal(err)
	}
	if _, err := Create(t.Context(), p, m, opts, nil); err == nil {
		t.Fatal("artifact overwritten")
	}
	m.AttemptID = "attempt-2"
	q := filepath.Join(root, m.AttemptID)
	t.Cleanup(func() { _ = os.Chmod(q, 0700) })
	second, e := Create(t.Context(), q, m, opts, nil)
	if e != nil || second.ContentDigest != first.ContentDigest || second.Digest == first.Digest {
		t.Fatal(e, first, second)
	}
	path := p + "/differences.csv"
	if err := os.Chmod(path, 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte("forged"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := Verify(t.Context(), p, first.Digest); err == nil {
		t.Fatal("tamper not detected")
	}
}
func TestBoundBundle(t *testing.T) {
	ctx := t.Context()
	root := t.TempDir()
	m := metadata(t)
	m.SnapshotID, m.AttemptID, m.RuleVersion = "15", "42", "8"
	const key = "TEST01/2026-12-18/1/42"
	p := filepath.Join(root, key)
	t.Cleanup(func() { _ = os.Chmod(p, 0700) })
	actual, err := Create(ctx, p, m, reconcile.Options{WorkDir: root}, nil)
	if err != nil {
		t.Fatal(err)
	}
	m.DirA, m.DirB = "", ""
	expected := Binding{Meta: m, Artifact: key, Digest: actual.Digest, Summary: actual.Summary, ContentDigest: actual.ContentDigest, ControlsValid: true}
	if err := expected.Verify(ctx, root); err != nil {
		t.Fatal(err)
	}
	for name, mutate := range map[string]func(*Binding){
		"path":           func(b *Binding) { b.Artifact = "other/../" + b.Artifact },
		"scope":          func(b *Binding) { b.ScopeID = "OTHER" },
		"date":           func(b *Binding) { b.BusinessDate = "2026-12-19" },
		"revision":       func(b *Binding) { b.Revision++ },
		"attempt":        func(b *Binding) { b.AttemptID = "43" },
		"snapshot":       func(b *Binding) { b.SnapshotID = "16" },
		"build":          func(b *Binding) { b.Build += "-other" },
		"rule":           func(b *Binding) { b.RuleVersion = "7" },
		"first source":   func(b *Binding) { b.DigestA = b.DigestB },
		"second source":  func(b *Binding) { b.DigestB = b.DigestA },
		"content digest": func(b *Binding) { b.ContentDigest = b.Digest },
		"summary":        func(b *Binding) { b.Summary.Different-- },
		"controls":       func(b *Binding) { b.ControlsValid = false },
	} {
		t.Run(name, func(t *testing.T) {
			want := expected
			mutate(&want)
			files, err := want.Open(ctx, root)
			if !errors.Is(err, ErrBinding) || files != nil {
				t.Fatalf("mismatched %s: %v", name, err)
			}
		})
	}
}
func TestNoPartial(t *testing.T) {
	m := metadata(t)
	root := t.TempDir()
	p := filepath.Join(root, "attempt")
	signal := errors.New("write interrupted")
	_, err := Create(t.Context(), p, m, reconcile.Options{}, func([]reconcile.Difference) error { return signal })
	if !errors.Is(err, signal) {
		t.Fatal(err)
	}
	if files, err := os.ReadDir(root); err != nil || len(files) != 0 {
		t.Fatal(err, files)
	}
	m.DigestA = m.DigestB
	if _, e := Create(t.Context(), p, m, reconcile.Options{}, nil); reconcile.Code(e) != "BAD_DIGEST" {
		t.Fatal(e)
	}
}

func TestSortPeak(t *testing.T) {
	for _, chunk := range []int64{1, reconcile.DefaultChunkBytes} {
		root, work := t.TempDir(), t.TempDir()
		out := filepath.Join(root, "sealed")
		t.Cleanup(func() { _ = os.Chmod(out, 0700) })
		var last int64
		opts := reconcile.Options{WorkDir: work, ChunkBytes: chunk, FanIn: 2}
		opts.Peak = func(peak int64) {
			var size int64
			err := filepath.Walk(work, func(_ string, f os.FileInfo, err error) error {
				if err == nil && f.Mode().IsRegular() {
					size += f.Size()
				}
				return err
			})
			if err != nil || size != peak || peak <= last {
				t.Fatalf("peak %d vs %d on disk after %d, %v", peak, size, last, err)
			}
			last = peak
		}
		res, err := Create(t.Context(), out, metadata(t), opts, nil)
		if err != nil || last <= 0 || res.SortPeakBytes != last {
			t.Fatal("missing per-attempt high water", res.SortPeakBytes, last, err)
		}
		t.Logf("chunk=%d sort peak=%d bytes, verified from work files", chunk, last)
	}
}
