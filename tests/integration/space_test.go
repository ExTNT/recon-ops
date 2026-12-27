package integration

import (
	"bytes"
	"encoding/json"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"syscall"
	"testing"
	"time"

	"recon/internal/app"
	"recon/internal/reconcile"
	"recon/internal/storage"
	"recon/internal/store/pg"
)

// Refuse to allocate anything outside the new, size-limited tmpfs mounted
// by tests/fault/space.sh. Cap both allocation loops independently too.
func exerciseVolume(t *testing.T, d *pg.DB, c client, mode string) M {
	t.Helper()
	parent := os.Getenv("RECON_TEST_SOCKET")
	root := d.C.Root
	dir := filepath.Join(root, "work")
	mount := filepath.Join(parent, "private-space")
	checked, err := filepath.EvalSymlinks(dir)
	must(t, err)
	var fs syscall.Statfs_t
	must(t, syscall.Statfs(dir, &fs))
	var base, tmp, work syscall.Stat_t
	must(t, syscall.Stat(parent, &base))
	must(t, syscall.Stat(mount, &tmp))
	must(t, syscall.Stat(dir, &work))
	if !regexp.MustCompile(`^/tmp/recon-pg\.[[:alnum:]]{8}$`).MatchString(parent) ||
		os.Geteuid() != 0 || (mode != "bytes" && mode != "inodes") || os.TempDir() != mount ||
		checked != dir || !strings.HasPrefix(dir, mount+"/TestWorkflow") ||
		base.Dev == tmp.Dev || tmp.Dev != work.Dev || fs.Type != 0x01021994 ||
		fs.Blocks*uint64(fs.Bsize) != 8<<20 || fs.Files != 512 {
		t.Fatal("refused unbounded volume")
	}
	before := fs
	started := time.Now()
	reserve, err := os.MkdirTemp(dir, "pressure-")
	must(t, err)
	switch mode {
	case "bytes":
		f, e := os.OpenFile(reserve+"/bytes", os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
		must(t, e)
		payload := make([]byte, 64<<10)
		for i := 0; i <= 128; i++ {
			if _, err = f.Write(payload); err != nil {
				break
			}
		}
		must(t, f.Close())
	case "inodes":
		for i := 0; i <= 512; i++ {
			if err = os.WriteFile(filepath.Join(reserve, strconv.Itoa(i)), nil, 0600); err != nil {
				break
			}
		}
	}
	if !errors.Is(err, syscall.ENOSPC) {
		t.Fatalf("allocation did not return ENOSPC: %v", err)
	}
	fullMicros := time.Since(started).Microseconds()
	must(t, syscall.Statfs(dir, &fs))
	if (mode == "bytes" && (fs.Bavail != 0 || fs.Ffree == 0)) || (mode == "inodes" && (fs.Ffree != 0 || fs.Bavail == 0)) {
		t.Fatalf("wrong exhaustion mode, available blocks %d, inodes %d", fs.Bavail, fs.Ffree)
	}
	if _, ok := storage.Space(dir); ok {
		t.Fatal("worker capacity check missed exhausted volume")
	}
	var cliExit int
	var successes int
	check := func(success bool) []byte {
		t.Helper()
		cmd := exec.CommandContext(t.Context(), parent+"/recon", "check", "--scope", scope, "--business-date", day,
			"--input", "../fixtures/offset", "--work-dir", dir, "--chunk-bytes", "1", "--summary-only")
		var logs bytes.Buffer
		cmd.Stderr = &logs
		result, err := cmd.Output()
		if !success {
			var exit *exec.ExitError
			if !errors.As(err, &exit) || exit.ExitCode() != 3 || logs.String() != "STORAGE_ERROR\n" || len(result) != 0 {
				t.Fatalf("CLI exposed a partial summary or misclassified ENOSPC: %v %s", err, logs.String())
			}
			cliExit = exit.ExitCode()
			return nil
		}
		must(t, err)
		var summary reconcile.Summary
		must(t, json.Unmarshal(result, &summary))
		if !summary.Conserved || summary.Different != 2 || summary.OnlyA != 0 || summary.OnlyB != 0 {
			t.Fatal("recovery changed CLI totals")
		}
		successes++
		return result
	}
	check(false)
	if err = app.Work(t.Context(), d); !errors.Is(err, storage.ErrLimit) {
		t.Fatalf("wanted the real volume safety check, got %v", err)
	}
	count(t, d, "candidate where batch_id=3", 0)
	count(t, d, "attempt where batch_id=3 and error_code='RESOURCE_LIMIT' and state='FAILED'", 1)
	count(t, d, "batch where id=3 and state='QUEUED' and available_at>now()", 1)
	count(t, d, "day_control where current_report_id=2", 1)
	count(t, d, "input_manifest where state='VALIDATED'", 3)
	count(t, d, "receipt", 2)
	c.call("RECIPIENT", "reports/2/download", nil, "", 200)
	must(t, os.RemoveAll(reserve))
	var released syscall.Statfs_t
	must(t, syscall.Statfs(dir, &released))
	releasedMicros := time.Since(started).Microseconds()
	free, ok := storage.Space(dir)
	if !ok || free == 0 || released.Bavail != before.Bavail || released.Ffree != before.Ffree {
		t.Fatal("volume did not recover")
	}
	if !bytes.Equal(check(true), check(true)) {
		t.Fatal("second retry diverged")
	}
	t.Logf("ENOSPC %s, %d available blocks and %d free inodes, CLI exit 3 without output. Old report downloaded. Two conserved retries after release, %d bytes free.", mode, fs.Bavail, fs.Ffree, free)
	return M{"kernel_limit": mode, "initial_bytes": before.Bavail * uint64(before.Bsize), "initial_inodes": before.Ffree,
		"remaining_bytes": fs.Bavail * uint64(fs.Bsize), "remaining_inodes": fs.Ffree, "full_us": fullMicros,
		"restored_bytes": free, "restored_inodes": released.Ffree, "restored_us": releasedMicros,
		"cli_exit": cliExit, "cli_retries": successes}
}
