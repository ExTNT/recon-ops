package fault_test

import (
	"bufio"
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"testing"
	"time"

	"recon/internal/reconcile"
)

// Leave A as one small final run. Parsing the larger B provides a window
// to corrupt that private run before its first read. No production switch
// is used, and the temporary inputs never leave this test's directory.
func TestCompiledInvariantExit(t *testing.T) {
	root := t.TempDir()
	work := root + "/work"
	for _, name := range []string{work, root + "/A", root + "/B"} {
		if err := os.Mkdir(name, 0700); err != nil {
			t.Fatal(err)
		}
	}
	for _, name := range []string{"manifest.json", "trades-001.csv"} {
		b, e := os.ReadFile(base + "A/" + name)
		if e != nil {
			t.Fatal(e)
		}
		if e = os.WriteFile(root+"/A/"+name, b, 0600); e != nil {
			t.Fatal(e)
		}
	}
	makeLarge(t, root+"/B")
	ctx, cancel := context.WithTimeout(t.Context(), 90*time.Second)
	defer cancel()
	bin := root + "/recon"
	build := exec.CommandContext(ctx, "go", "build", "-buildvcs=false", "-trimpath", "-o", bin, "./cmd/recon")
	build.Dir = "../.."
	if out, e := build.CombinedOutput(); e != nil {
		t.Fatalf("build: %v %s", e, out)
	}
	args := []string{"check", "--scope", "TEST01", "--business-date", "2026-12-18", "--input", root, "--work-dir", work, "--summary-only"}
	cmd := exec.CommandContext(ctx, bin, args...)
	var stderr bytes.Buffer
	cmd.Stderr = &stderr
	if e := cmd.Start(); e != nil {
		t.Fatal(e)
	}
	finished := make(chan error, 1)
	go func() { finished <- cmd.Wait() }()
	var changed bool
	for !changed {
		select {
		case e := <-finished:
			t.Fatal("A completed before corruption", e)
		case <-time.After(time.Millisecond):
		}
		chunks, e := filepath.Glob(work + "/.recon-*/chunk-*")
		if e != nil {
			t.Fatal(e)
		}
		for _, path := range chunks {
			info, e := os.Lstat(path)
			if e != nil || !info.Mode().IsRegular() || info.Size() == 0 || info.Size() > 1024 {
				continue
			}
			data, e := os.ReadFile(path)
			if e != nil {
				continue
			}
			if !bytes.Contains(data, []byte("\tT001\t")) {
				continue
			}
			changed = true
			updated := bytes.Replace(data, []byte("\t10000\t"), []byte("\t10001\t"), 1)
			if bytes.Equal(data, updated) {
				t.Fatal("amount not found")
			}
			if e = os.WriteFile(path, updated, 0600); e != nil {
				t.Fatal(e)
			}
			break
		}
	}
	e := <-finished
	var exit *exec.ExitError
	if !errors.As(e, &exit) || exit.ExitCode() != 4 || stderr.String() != "INVARIANT_FAILED\n" {
		t.Fatal("expected invariant exit", e, stderr.String())
	}
	b, e := exec.CommandContext(ctx, bin, args...).Output()
	if e != nil {
		t.Fatal(e)
	}
	var s reconcile.Summary
	if e = json.Unmarshal(b, &s); e != nil || !s.Conserved || s.OnlyA != 2 || s.OnlyB != large {
		t.Fatal(e, s)
	}
	files, e := os.ReadDir(work)
	if e != nil || len(files) != 0 {
		t.Fatal("scratch leak", e, files)
	}
	t.Log("compiled check returned 4 on corrupted sorted bytes, then 0 on the same original inputs")
}

const large = 150000

func makeLarge(t *testing.T, dir string) {
	t.Helper()
	m, e := reconcile.ReadManifest(base + "B")
	if e != nil {
		t.Fatal(e)
	}
	f, e := os.Create(dir + "/trades-001.csv")
	if e != nil {
		t.Fatal(e)
	}
	defer f.Close()
	h := sha256.New()
	w := bufio.NewWriter(io.MultiWriter(h, f))
	fmt.Fprintln(w, reconcile.Header)
	for i := 0; i < large; i++ {
		fmt.Fprintf(w, "TEST01,2026-12-18,XTEST,B%07d,01,000001,BUY,100,1,CNY,FILLED\n", i)
	}
	if e = w.Flush(); e != nil {
		t.Fatal(e)
	}
	st, e := f.Stat()
	if e != nil {
		t.Fatal(e)
	}
	m.Parts[0].Bytes = st.Size()
	m.Parts[0].SHA256 = hex.EncodeToString(h.Sum(nil))
	m.Parts[0].Records = large
	m.Totals[0].Records = large
	m.Totals[0].AmountMinor = strconv.Itoa(large)
	b, e := json.Marshal(m)
	if e != nil {
		t.Fatal(e)
	}
	if e = os.WriteFile(dir+"/manifest.json", b, 0600); e != nil {
		t.Fatal(e)
	}
}
