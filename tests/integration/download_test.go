package integration

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"recon/db"
	"recon/internal/config"
	"recon/internal/delivery"
	"recon/internal/httpapi"
	"recon/internal/publish"
	"recon/internal/store/pg"
)

// Exercise the same day lock and transactional guard as correction/withdrawal.
// Always force rollback if a defective implementation admits the replacement.
func assertDownloadFence(t *testing.T, d *pg.DB) {
	t.Helper()
	ctx := t.Context()
	rejected := d.Tx(ctx, func(tx pgx.Tx) error {
		if e := d.Active(ctx, tx, scope); e != nil {
			return e
		}
		if _, e := pg.Lock(ctx, tx, scope, day); e != nil {
			return e
		}
		e := publish.Freeze(ctx, tx, 1, "REVIEWER", "SUPERSEDED", "TEST unknown download")
		if e == nil {
			return errors.New("unresolved download allowed supersession")
		}
		return e
	})
	var problem pg.Problem
	if !errors.As(rejected, &problem) || problem.Code != "DELIVERY_REVIEW_REQUIRED" {
		t.Fatalf("expected protection until review, got %v", rejected)
	}
	count(t, d, "report where id=1 and state='CURRENT'", 1)
	count(t, d, "day_control where current_report_id=1", 1)
}

// Only compiled into the isolated test process. It serves the real handler
// and lets a loopback client receive exactly the first byte of the ZIP.
type firstByte struct {
	http.ResponseWriter
	done <-chan struct{}
}

func (w firstByte) Write(b []byte) (int, error) {
	if w.Header().Get("Content-Type") != "application/zip" || len(b) == 0 {
		return w.ResponseWriter.Write(b)
	}
	n, e := w.ResponseWriter.Write(b[:1])
	w.ResponseWriter.(http.Flusher).Flush()
	<-w.done
	return n, e
}

func TestDownloadProcess(t *testing.T) {
	if os.Getenv("RECON_DOWNLOAD_CHILD") != "1" {
		t.Skip("launched by isolated parent")
	}
	socket := os.Getenv("RECON_TEST_SOCKET")
	if !strings.HasPrefix(socket, "/tmp/recon-pg.") || strings.ContainsAny(socket, " '") || filepath.Clean(socket) != socket {
		t.Fatal("invalid isolated socket")
	}
	var input struct{ Root, Token string }
	must(t, json.NewDecoder(io.LimitReader(os.Stdin, 4096)).Decode(&input))
	cfg := config.Runtime{Instance: "test-local", Boot: "test-boot", Root: input.Root, Version: "integration", Pool: 2,
		DSN: "host=" + socket + " user=recon_app dbname=postgres sslmode=disable"}
	d, e := pg.Open(t.Context(), cfg)
	must(t, e)
	defer d.Close()
	mux := httpapi.New(d)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mux.ServeHTTP(firstByte{w, r.Context().Done()}, r)
	}))
	req, e := http.NewRequestWithContext(t.Context(), http.MethodGet, srv.URL+"/v1/reports/1/download?scope_id="+scope, nil)
	must(t, e)
	req.Header.Set("Authorization", "Bearer "+input.Token)
	req.Header.Set("X-Request-ID", "crash-transfer")
	resp, e := srv.Client().Do(req)
	must(t, e)
	prefix := make([]byte, 1)
	_, e = io.ReadFull(resp.Body, prefix)
	must(t, e)
	if resp.StatusCode != 200 || prefix[0] != 'P' || resp.Header.Get("Content-Type") != "application/zip" {
		t.Fatal("ZIP never started")
	}
	fmt.Println("ZIP_STARTED")
	<-t.Context().Done()
}

func crashDownload(t *testing.T, d *pg.DB, c client) {
	t.Helper()
	ctx, cancel := context.WithTimeout(t.Context(), 45*time.Second)
	defer cancel()
	exe, e := os.Executable()
	must(t, e)
	cmd := exec.CommandContext(ctx, exe, "-test.run=^TestDownloadProcess$", "-test.timeout=40s")
	cmd.Env = append(os.Environ(), "RECON_DOWNLOAD_CHILD=1")
	cmd.Stdin = bytes.NewReader([]byte(pg.JSON(M{"Root": d.C.Root, "Token": c.tokens["RECIPIENT"]})))
	stdout, e := cmd.StdoutPipe()
	must(t, e)
	must(t, cmd.Start())
	defer func() {
		if cmd.ProcessState == nil {
			_ = cmd.Process.Kill()
			_ = cmd.Wait()
		}
	}()
	line, e := bufio.NewReader(stdout).ReadString('\n')
	if e != nil || line != "ZIP_STARTED\n" {
		t.Fatalf("no download interruption point: %v", e)
	}
	count(t, d, "pending_download where delivery_id=1 and outcome='IN_PROGRESS'", 1)
	must(t, delivery.Overdue(ctx, d))
	count(t, d, "alert where code='DOWNLOAD_UNKNOWN' and closed_at is null", 0)
	assertDownloadFence(t, d)
	must(t, cmd.Process.Kill())
	if cmd.Wait() == nil || ctx.Err() != nil {
		t.Fatal("expected intentional subprocess termination")
	}
	count(t, d, "delivery_event where action='DOWNLOAD'", 0)
	count(t, d, "receipt", 0)
	count(t, d, "audit_event where action='DOWNLOAD_STARTED' and request_id='crash-transfer'", 1)
	count(t, d, "pending_download where delivery_id=1 and outcome='IN_PROGRESS'", 1)
	assertDownloadFence(t, d)
	c.call("RECIPIENT", "receipts", M{"report_id": 1, "delivery_id": 1}, "", 409)
	ownerConfig := d.C
	ownerConfig.DSN = strings.Replace(ownerConfig.DSN, "user=recon_app", "user=recon_owner", 1)
	owner, e := pg.Open(ctx, ownerConfig)
	must(t, e)
	defer owner.Close()
	var start int64
	var digest string
	must(t, owner.QueryRow(ctx, `select a.start_event_id,c.digest from pending_download a join report r
        on r.id=a.report_id join candidate c on c.id=r.candidate_id where a.delivery_id=1`).Scan(&start, &digest))
	var forbidden bool
	must(t, d.QueryRow(ctx, `select has_column_privilege('recon_app','download_attempt','review_event_id','UPDATE')
          or has_column_privilege('recon_app','download_attempt','review_event_id','INSERT')
          or has_table_privilege('recon_app','download_attempt','DELETE')`).Scan(&forbidden))
	if forbidden {
		t.Fatal("application may modify manual decisions")
	}
	for _, action := range []string{"DOWNLOAD_STARTED", "DOWNLOAD", "DOWNLOAD_UNKNOWN", "DOWNLOAD_REVIEWED"} {
		err := d.Tx(ctx, func(tx pgx.Tx) error {
			if _, err := tx.Exec(ctx, "insert into delivery_event(delivery_id,action,actor) values(1,$1,'RECIPIENT')", action); err != nil {
				return err
			}
			if _, err := tx.Exec(ctx, "set constraints all immediate"); err != nil {
				return err
			}
			return errors.New("orphan event accepted")
		})
		var problem *pgconn.PgError
		if !errors.As(err, &problem) || problem.Code != "23514" {
			t.Fatalf("%s missing attempt constraint: %v", action, err)
		}
	}
	open := func() error { return openTestGate(ctx, owner) }
	_, e = owner.ControlGate(ctx, "freeze", "", 0)
	must(t, e)
	if !errors.Is(open(), pg.Frozen) {
		t.Fatal("opened while a download was not reconciled")
	}
	review := func(override ...string) error { return reviewDownload(ctx, start, digest, override...) }
	for _, v := range []string{"recipient=REVIEWER", "report=2", "outcome=UNKNOWN", "delivery=2", "scope=OTHER",
		"start=999999", "decision=FAKE_RECEIPT", "reviewer=test_ops", "expires=1", "digest=" + pg.Hash("wrong")} {
		if review(v) == nil {
			t.Fatal("unsafe review", v)
		}
		count(t, d, "pending_download", 1)
		count(t, d, "delivery_event where action='DOWNLOAD_REVIEWED'", 0)
	}
	must(t, review())
	if review() == nil {
		t.Fatal("reused download approval")
	}
	count(t, d, "audit_event where action='DOWNLOAD_REVIEWED'", 1)
	count(t, d, "delivery_event where action='DOWNLOAD_REVIEWED'", 1)
	count(t, d, "pending_download", 0)
	count(t, d, "delivery where id=1 and state in ('AVAILABLE','OVERDUE')", 1)
	count(t, d, "receipt", 0)
	count(t, d, "outbox where state='SENT'", 1)
	must(t, open())
	c.call("RECIPIENT", "receipts", M{"report_id": 1, "delivery_id": 1}, "", 409)
	t.Log("SIGKILL after the first ZIP byte. Replacement, reopening and false receipts blocked. Ten invalid reviews and replay rejected. One audited decision, zero sends or receipts added.")
}

func openTestGate(ctx context.Context, owner *pg.DB) error {
	var snap string
	if err := owner.QueryRow(ctx, db.ActivationSQL).Scan(&snap); err != nil {
		return err
	}
	_, err := owner.ControlGate(ctx, "open", snap, time.Now().Add(time.Minute).Unix())
	return err
}

func reviewDownload(ctx context.Context, start int64, digest string, override ...string) error {
	// Test the actual maintenance SQL on the same private socket. Tests
	// of key identity and attachment digest run separately in test-ops.
	args := []string{"-XAtq", "-v", "ON_ERROR_STOP=1", "-h", os.Getenv("RECON_TEST_SOCKET"), "-U", "recon_owner", "-d", "postgres"}
	for _, field := range append([]string{
		"start=" + strconv.FormatInt(start, 10), "report=1", "delivery=1", "scope=TEST01", "instance=test-local",
		"recipient=RECIPIENT", "outcome=IN_PROGRESS", "change=CHECK_DOWNLOAD", "decision=NO_COMPLETE_COPY",
		"operator=TEST_OPS", "reviewer=TEST_REVIEWER", "test_only=true", "digest=" + digest,
		"evidence=" + pg.Hash("TEST confirmation"), "approval=" + pg.Hash("TEST approval"),
		"expires=" + strconv.FormatInt(time.Now().Unix()+60, 10)}, override...) {
		args = append(args, "-v", field)
	}
	test := exec.CommandContext(ctx, "psql", append(args, "-f", "../../deploy/backup/review-download.sql")...)
	output, err := test.CombinedOutput()
	if err != nil {
		return fmt.Errorf("review: %w %s", err, output)
	}
	return nil
}

// A new read after a valid ACK may be interrupted independently of the
// first receipt. Model the persisted stream from a previous boot.
func downloadAfterReceipt(t *testing.T, d *pg.DB, c client) {
	t.Helper()
	ctx := t.Context()
	var stream delivery.Transfer
	must(t, d.Tx(ctx, func(tx pgx.Tx) error {
		if err := d.Active(ctx, tx, scope); err != nil {
			return err
		}
		var err error
		stream, err = delivery.StartDownload(ctx, tx, scope, "RECIPIENT", 1, "crash-transfer", "previous-boot")
		return err
	}))
	for range 2 {
		must(t, delivery.Overdue(ctx, d))
	}
	count(t, d, "alert where code='DOWNLOAD_UNKNOWN' and closed_at is null", 1)
	count(t, d, "download_attempt where request_id='crash-transfer'", 2)
	finish := func(sent bool) error { return d.Tx(ctx, func(tx pgx.Tx) error { return stream.Finish(ctx, tx, sent) }) }
	must(t, finish(false))
	if finish(true) == nil {
		t.Fatal("rewrote unknown as complete")
	}
	count(t, d, "delivery_event where action='DOWNLOAD'", 1)
	count(t, d, "pending_download where outcome='UNKNOWN' and delivery_id=1", 1)
	c.call("RECIPIENT", "receipts", M{"report_id": 1, "delivery_id": 1}, "", 200)
	count(t, d, "receipt where delivery_id=1", 1)
	count(t, d, "delivery_event where action='ACKED'", 1)
	assertDownloadFence(t, d)
	ownerConfig := d.C
	ownerConfig.DSN = strings.Replace(ownerConfig.DSN, "user=recon_app", "user=recon_owner", 1)
	owner, err := pg.Open(ctx, ownerConfig)
	must(t, err)
	defer owner.Close()
	var digest string
	must(t, owner.QueryRow(ctx, "select c.digest from report r join candidate c on c.id=r.candidate_id where r.id=1").Scan(&digest))
	decide := func(change string) error {
		return reviewDownload(ctx, stream.StartEventID, digest, "outcome=UNKNOWN", "decision=COPY_VERIFIED", "change="+change)
	}
	if decide("CHECK_SECOND") == nil {
		t.Fatal("accepted review without freeze")
	}
	_, err = owner.ControlGate(ctx, "freeze", "", 0)
	must(t, err)
	if decide("CHECK_DOWNLOAD") == nil {
		t.Fatal("reused earlier incident")
	}
	must(t, decide("CHECK_SECOND"))
	count(t, d, "receipt where delivery_id=1", 1)
	count(t, d, "audit_event where action='DOWNLOAD_REVIEWED'", 2)
	count(t, d, "alert where code='DOWNLOAD_UNKNOWN' and closed_at is null", 0)
	count(t, d, "pending_download", 0)
	must(t, openTestGate(ctx, owner))
	t.Log("Repeated request ID and a post-ACK stream. The earlier receipt did not resolve it. One stale alert. Outcome immutable. Independent review under freeze only.")
}
