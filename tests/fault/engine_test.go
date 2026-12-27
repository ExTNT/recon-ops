// Fault injection lives in this test package. The helper process exits in
// the middle of a real engine call without running its deferred cleanup.
package fault_test

import (
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"testing"

	"recon/internal/reconcile"
	"recon/internal/report"
)

const base = "../../tests/fixtures/offset/"

func metadata(t *testing.T, attempt string) report.Meta {
	t.Helper()
	a, e := reconcile.Digest(base + "A/manifest.json")
	if e != nil {
		t.Fatal(e)
	}
	b, e := reconcile.Digest(base + "B/manifest.json")
	if e != nil {
		t.Fatal(e)
	}
	return report.Meta{ScopeID: "TEST01", BusinessDate: "2026-12-18", DirA: base + "A", DirB: base + "B", DigestA: a, DigestB: b, RuleVersion: "v1", Build: "engine-fault-test", SnapshotID: "s1", AttemptID: attempt, Revision: 1}
}
func TestCrashHelper(t *testing.T) {
	phase := os.Getenv("RECON_TEST_CRASH_STEP")
	if phase == "" {
		t.Skip("invoked by TestInterrupt only")
	}
	root := os.Getenv("RECON_TEST_PRIVATE")
	if ok, _ := filepath.Match(filepath.Join(os.TempDir(), "TestInterrupt*", "*"), root); !ok {
		t.Fatal("unexpected test root")
	}
	opts := reconcile.Options{WorkDir: root, ChunkBytes: 1, FanIn: 2}
	if phase == "sort" {
		opts.Peak = func(bytes int64) {
			if bytes > 0 {
				os.Exit(77)
			}
		}
	}
	_, e := report.Create(t.Context(), root+"/interrupted", metadata(t, "interrupted"), opts, func(batch []reconcile.Difference) error {
		if phase == "stage" && len(batch) > 0 {
			os.Exit(77)
		}
		return nil
	})
	t.Fatal("fault point not reached", e)
}
func seal(t *testing.T, root, attempt string) report.Result {
	t.Helper()
	dir := root + "/" + attempt
	t.Cleanup(func() { _ = os.Chmod(dir, 0700) })
	result, e := report.Create(t.Context(), dir, metadata(t, attempt), reconcile.Options{WorkDir: root}, nil)
	if e != nil {
		t.Fatal(e)
	}
	if e = report.Verify(t.Context(), dir, result.Digest); e != nil {
		t.Fatal(e)
	}
	return result
}
func TestInterrupt(t *testing.T) {
	for _, phase := range []string{"sort", "stage"} {
		t.Run(phase, func(t *testing.T) {
			root := t.TempDir()
			first := seal(t, root, "old")
			cmd := exec.CommandContext(t.Context(), os.Args[0], "-test.run=^TestCrashHelper$")
			cmd.Env = append(os.Environ(), "RECON_TEST_PRIVATE="+root, "RECON_TEST_CRASH_STEP="+phase)
			out, e := cmd.CombinedOutput()
			var exit *exec.ExitError
			if !errors.As(e, &exit) || exit.ExitCode() != 77 {
				t.Fatal(phase, e, string(out))
			}
			if _, e = os.Stat(root + "/interrupted"); !errors.Is(e, os.ErrNotExist) {
				t.Fatal("partial report published", e)
			}
			private, e := filepath.Glob(root + "/.sealing-*")
			if e != nil || len(private) != 1 {
				t.Fatal("lost staging evidence", e, private)
			}
			if e = report.Verify(t.Context(), root+"/old", first.Digest); e != nil {
				t.Fatal("prior report damaged", e)
			}
			for _, id := range []string{"retry-1", "retry-2"} {
				retry := seal(t, root, id)
				if retry.ContentDigest != first.ContentDigest || retry.Digest == first.Digest {
					t.Fatal("inconsistent retry", retry)
				}
			}
		})
	}
}
func TestDiskQuota(t *testing.T) {
	root := t.TempDir()
	published := seal(t, root, "old")
	m := metadata(t, "low-space")
	_, err := report.Create(t.Context(), root+"/low-space", m, reconcile.Options{WorkDir: root, ChunkBytes: 1, DiskBytes: 1}, nil)
	if reconcile.Code(err) != "RESOURCE_LIMIT" {
		t.Fatal(err)
	}
	files, err := os.ReadDir(root)
	if err != nil || len(files) != 1 || files[0].Name() != "old" {
		t.Fatal(files, err)
	}
	if e := report.Verify(t.Context(), root+"/old", published.Digest); e != nil {
		t.Fatal(e)
	}
	if retry := seal(t, root, "recovered"); retry.ContentDigest != published.ContentDigest {
		t.Fatal("changed after releasing quota")
	}
}
