package integration

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"syscall"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"recon/internal/app"
	"recon/internal/config"
	"recon/internal/report"
	"recon/internal/schedule"
	"recon/internal/store/pg"
)

// Only the test process suspends itself. No signal or fault-injection
// controls exist in the production worker. It uses the ordinary application
// role and cannot adjust either the database clock or its own deadline.
func TestPausedClaimant(t *testing.T) {
	if os.Getenv("RECON_PAUSE_CHILD") != "1" || os.Getenv("RECON_PAUSE_TEST") != "1" {
		t.Skip("spawned by the private takeover test")
	}
	socket := os.Getenv("RECON_TEST_SOCKET")
	if !regexp.MustCompile(`^/tmp/recon-pg\.[0-9A-Za-z]{8}$`).MatchString(socket) {
		t.Fatal("required private PostgreSQL socket")
	}
	var root string
	input := json.NewDecoder(io.LimitReader(os.Stdin, 4096))
	must(t, input.Decode(&root))
	if !filepath.IsAbs(root) || filepath.Clean(root) != root {
		t.Fatal("required private test root")
	}
	cfg := config.Runtime{Instance: "calendar-test", Boot: "boot-test", Version: "calendar-build",
		Root: root, Pool: 1, Chunk: 1 << 20, Disk: 64 << 20,
		DSN: "host=" + socket + " dbname=recon_pause_test user=recon_app sslmode=disable"}
	ctx := t.Context()
	d, err := pg.Open(ctx, cfg)
	must(t, err)
	defer d.Close()
	first, err := schedule.Claim(ctx, d)
	must(t, err)
	if first.Token != 1 || first.Attempt != 1 || first.Scope != scope || first.Date != day {
		t.Fatal("not the expected initial lease")
	}
	must(t, syscall.Kill(os.Getpid(), syscall.SIGSTOP))
	// The signal is process-wide. A different thread may receive it, so
	// returning from Kill is not a barrier against starting a new query.
	var released int64
	must(t, input.Decode(&released))
	if released != first.Token+1 {
		t.Fatal("missing publication acknowledgement")
	}
	// Continue with the actual archived inputs. After the takeover the old
	// worker cannot renew, stage, seal, or replace the successful outcome.
	for _, check := range []struct {
		name string
		fn   func() error
	}{
		{"renew", func() error { return first.Renew(ctx, d) }},
		{"compute", func() error { return app.Execute(ctx, d, first) }},
		{"stage", func() error { return app.Stage(ctx, d, first, nil) }},
		{"seal", func() error { return app.Seal(ctx, d, first, "late", report.Result{}) }},
		{"fail", func() error { return first.Fail(ctx, d, "STORAGE_ERROR", nil) }},
	} {
		if err := check.fn(); !errors.Is(err, schedule.Lost) {
			fmt.Printf("REJECT_CHECK_FAILED %s %T\n", check.name, err)
			t.Errorf("stale %s not explicitly fenced", check.name)
		}
	}
	fmt.Println("STALE_GRANT_REJECTED")
}

func TestWorkerPause(t *testing.T) {
	if os.Getenv("RECON_PAUSE_TEST") != "1" {
		t.Skip("make test-worker-pause")
	}
	ctx, cancel := context.WithTimeout(t.Context(), 180*time.Second)
	defer cancel()
	d, c, now, _, approve := calendarFixture(t, "recon_pause_test")
	approve("OPEN")
	place(t, d, "A")
	place(t, d, "B")
	must(t, schedule.Scan(ctx, d, scope, now))
	exe, err := os.Executable()
	must(t, err)
	cmd := exec.CommandContext(ctx, exe, "-test.run=^TestPausedClaimant$", "-test.timeout=170s")
	cmd.Env = append(os.Environ(), "RECON_PAUSE_CHILD=1")
	stdin, err := cmd.StdinPipe()
	must(t, err)
	defer stdin.Close()
	input := json.NewEncoder(stdin)
	var output bytes.Buffer
	cmd.Stdout = &output
	must(t, cmd.Start())
	defer func() {
		if cmd.ProcessState == nil {
			_ = cmd.Process.Kill()
			_ = cmd.Wait()
		}
	}()
	must(t, input.Encode(d.C.Root))
	// Wait for our exact child to stop, not just for the claim to appear.
	var status syscall.WaitStatus
	for {
		pid, err := syscall.Wait4(cmd.Process.Pid, &status, syscall.WUNTRACED, nil)
		if errors.Is(err, syscall.EINTR) {
			continue
		}
		must(t, err)
		if pid != cmd.Process.Pid || !status.Stopped() || status.StopSignal() != syscall.SIGSTOP {
			t.Fatal("child did not suspend on its original lease")
		}
		break
	}
	count(t, d, `attempt where state='RUNNING' and fence_token=1 and heartbeat_at=created_at
		and lease_until=created_at+interval '90 seconds' and lease_until>clock_timestamp()`, 1)
	if _, err = schedule.Claim(ctx, d); !errors.Is(err, pgx.ErrNoRows) {
		t.Fatal("early takeover before real lease expiry")
	}
	var remaining int64
	must(t, d.QueryRow(ctx, `select ceil(1000*extract(epoch from lease_until-clock_timestamp()))::bigint
		from attempt where id=1`).Scan(&remaining))
	if remaining <= 0 || remaining > 90000 {
		t.Fatal("invalid unmodified lease duration")
	}
	t.Logf("SIGSTOP observed, concurrent claim refused, waiting %d ms for PostgreSQL lease expiry", remaining)
	select {
	case <-time.After(time.Duration(remaining)*time.Millisecond + 100*time.Millisecond):
	case <-ctx.Done():
		t.Fatal("database lease did not expire in time")
	}
	replacement, err := schedule.Claim(ctx, d)
	must(t, err)
	if replacement.Token != 2 || replacement.Attempt != 2 || replacement.Batch != 1 {
		t.Fatal("replacement did not get the next token")
	}
	must(t, app.Execute(ctx, d, replacement))
	view := c.call("REVIEWER", "candidates/1", nil, "", 200)
	body := M{"reason": "Reviewed takeover"}
	for _, k := range []string{"digest", "snapshot_id", "version", "expected_current_report_id"} {
		body[k] = view[k]
	}
	c.call("REVIEWER", "candidates/1/approve", body, "takeover-publish", 200)
	must(t, cmd.Process.Signal(syscall.SIGCONT))
	must(t, input.Encode(replacement.Token))
	err = cmd.Wait()
	if err != nil {
		for _, line := range regexp.MustCompile(`(?m)^REJECT_CHECK_FAILED (?:renew|compute|stage|seal|fail) [<>\w.*]+$`).FindAllString(output.String(), 5) {
			t.Log(line)
		}
	}
	must(t, err)
	if !bytes.Contains(output.Bytes(), []byte("STALE_GRANT_REJECTED\n")) {
		t.Fatal("no explicit stale-write result")
	}
	c.call("REVIEWER", "candidates/1/approve", body, "takeover-publish", 200)
	count(t, d, `attempt old join attempt fresh on fresh.batch_id=old.batch_id
		where old.fence_token=1 and fresh.fence_token=2 and old.state='LEASE_LOST'
		and old.progress=0 and old.heartbeat_at=old.created_at and old.finished_at>=old.lease_until
		and old.finished_at<=fresh.created_at and fresh.state='SUCCEEDED'`, 1)
	count(t, d, "stage_diff where attempt_id=1", 0)
	count(t, d, "candidate where attempt_id=1", 0)
	count(t, d, "candidate where attempt_id=2", 1)
	count(t, d, "report", 1)
	count(t, d, "day_control where current_report_id=1 and target_revision=1", 1)
	count(t, d, "outbox", 1)
	// A valid database pointer must still refer to the *same* verified
	// report on disk, without any incomplete attempt alongside it.
	dir := filepath.Join(d.C.Root, "reports", scope, day, "1")
	files, err := os.ReadDir(dir)
	must(t, err)
	if len(files) != 1 || !files[0].IsDir() || files[0].Name() != "2" {
		t.Fatal("unexpected or incomplete report directory after stale execution")
	}
	must(t, report.Verify(ctx, filepath.Join(dir, "2"), view["digest"].(string)))
	for _, path := range []string{"attempt-1", "attempt-2"} {
		if _, err := os.Lstat(filepath.Join(d.C.Root, "work", path)); !os.IsNotExist(err) {
			t.Fatal("sort files left behind")
		}
	}
	t.Log("SIGCONT after publication. Renewal, calculation, staging, seal and failure writes fenced. One report and one outbox row.")
	t.Log("Verified published artifact against pre-resume digest. No stale report, temporary seal or sort directory.")
}
