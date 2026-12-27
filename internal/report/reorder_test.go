package report

import (
	"bytes"
	"encoding/json"
	"os"
	"testing"

	"recon/internal/reconcile"
	"recon/tests/fixtures"
)

func TestReorderedMatched(t *testing.T) {
	root := t.TempDir()
	m := metadata(t)
	manifest, e := reconcile.ReadManifest(m.DirA)
	if e != nil {
		t.Fatal(e)
	}
	manifest.Source = "B"
	b, e := os.ReadFile(m.DirA + "/trades-001.csv")
	if e != nil {
		t.Fatal(e)
	}
	lines := bytes.Split(b, []byte{'\n'})
	var digests []string
	var summaries []reconcile.Summary
	inputs := make(map[string]map[string]string, 2)
	for _, run := range []string{"ordered", "reordered"} {
		m.DirB = t.TempDir()
		m.AttemptID = run
		out := root + "/" + run
		t.Cleanup(func() { _ = os.Chmod(out, 0700) })
		part := m.DirB + "/trades-001.csv"
		if err := os.WriteFile(part, bytes.Join(lines, []byte{'\n'}), 0600); err != nil {
			t.Fatal(err)
		}
		manifest.Parts[0].SHA256, e = reconcile.Digest(part)
		if e != nil {
			t.Fatal(e)
		}
		data, e := json.Marshal(manifest)
		if e != nil {
			t.Fatal(e)
		}
		if err := os.WriteFile(m.DirB+"/manifest.json", data, 0600); err != nil {
			t.Fatal(err)
		}
		m.DigestB, e = reconcile.Digest(m.DirB + "/manifest.json")
		if e != nil {
			t.Fatal(e)
		}
		inputs[run] = fixtures.Pair(t, m.DirA, m.DirB)
		r, e := Create(t.Context(), out, m, reconcile.Options{WorkDir: root, ChunkBytes: 1, FanIn: 2}, nil)
		if e != nil {
			t.Fatal(e)
		}
		s := r.Summary
		if s.Result != "MATCHED" || s.Matched != 2 || s.Different+s.OnlyA+s.OnlyB != 0 || s.TotalAMinor != "30000" || s.TotalBMinor != "30000" || !s.Conserved {
			t.Fatal(s)
		}
		digests = append(digests, r.ContentDigest)
		summaries = append(summaries, r.Summary)
		lines[1], lines[2] = lines[2], lines[1]
	}
	if digests[0] != digests[1] {
		t.Fatal(digests)
	}
	result, e := json.Marshal(map[string]any{"content_digests": digests, "runs": summaries})
	if e != nil {
		t.Fatal(e)
	}
	fixtures.LogInputs(t, "A09", inputs)
	t.Logf("OBSERVED A09 %s", result)
}
