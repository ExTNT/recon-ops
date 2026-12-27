package integration

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"recon/internal/app"
	"recon/internal/config"
	"recon/internal/delivery"
	"recon/internal/httpapi"
	"recon/internal/schedule"
	"recon/internal/store/pg"
)

// Never stop a cluster supplied through the environment. Only a fresh cluster
// created here, with no TCP listener and a private socket, is a crash target.
type crashCluster struct {
	t       *testing.T
	root    string
	active  bool
	system  string
	startup time.Time
	restart int
}

func startDisposableCluster(t *testing.T) *crashCluster {
	t.Helper()
	if os.Geteuid() == 0 {
		t.Fatal("unprivileged test user required")
	}
	root, err := os.MkdirTemp("/tmp", "recon-pg.")
	must(t, err)
	p := &crashCluster{t: t, root: root}
	t.Cleanup(func() {
		if p.active {
			p.control("stop", "-m", "fast")
		}
		if _, err := os.Stat(root + "/data/postmaster.pid"); os.IsNotExist(err) {
			must(t, os.RemoveAll(root))
		}
	})
	t.Setenv("RECON_TEST_SOCKET", root)
	for _, name := range []string{"PGHOST", "PGHOSTADDR", "PGPORT", "PGDATABASE", "PGDATA", "PGUSER", "PGPASSWORD", "PGOPTIONS", "PGSERVICE", "PGSERVICEFILE"} {
		t.Setenv(name, "")
		must(t, os.Unsetenv(name))
	}
	p.run("initdb", "--no-locale", "-E", "UTF8", "-U", "recon_owner", "-D", root+"/data", "-A", "trust")
	p.start()
	p.run("psql", "-X", "-h", root, "-d", "postgres", "-U", "recon_owner", "-v", "ON_ERROR_STOP=1",
		"-c", "create role recon_app login; create role recon_read; create role recon_backup",
		"-c", "create database recon_crash_test template template0")
	p.checkIdentity()
	return p
}

func (p *crashCluster) checkIdentity() {
	p.t.Helper()
	owner := p.owner()
	defer owner.Close(context.Background())
	var system string
	var started time.Time
	must(p.t, owner.QueryRow(p.t.Context(), `select system_identifier::text,pg_postmaster_start_time()
		from pg_control_system()`).Scan(&system, &started))
	if system == "" || p.system != "" && system != p.system || !started.After(p.startup) {
		p.t.Fatal("unexpected database identity or repeated startup")
	}
	p.system, p.startup = system, started
	p.t.Logf("PostgreSQL 16 private socket, fsync, synchronous_commit and full_page_writes on, same system identifier, boot %d at %s", p.restart, started.UTC().Format(time.RFC3339Nano))
}

func (p *crashCluster) run(binary string, args ...string) {
	p.t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), 40*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, binary, args...)
	cmd.Dir = p.root
	var message bytes.Buffer
	cmd.Stderr = &message
	if err := cmd.Run(); err != nil {
		p.t.Fatalf("%s in test-only cluster: %v %.300s", binary, err, strings.ReplaceAll(message.String(), p.root, "<disposable>"))
	}
}
func (p *crashCluster) control(action string, options ...string) {
	p.t.Helper()
	p.run("pg_ctl", append([]string{"-D", p.root + "/data", "-w", "-t", "25", action}, options...)...)
	p.active = action == "start"
}
func (p *crashCluster) start() {
	p.t.Helper()
	p.control("start", "-l", p.root+"/pg.log", "-o", "-h '' -k "+p.root+
		" -c fsync=on -c full_page_writes=on -c synchronous_commit=on -c max_connections=32 -c logging_collector=off")
}
func (p *crashCluster) owner() *pgx.Conn {
	p.t.Helper()
	ctx := p.t.Context()
	conn, e := pgx.Connect(ctx, "host="+p.root+" dbname=recon_crash_test user=recon_owner sslmode=disable")
	must(p.t, e)
	p.t.Cleanup(func() { _ = conn.Close(context.Background()) })
	var ok bool
	must(p.t, conn.QueryRow(ctx, `select current_setting('data_directory')=$1 and current_setting('listen_addresses')=''
	 and current_setting('fsync')='on' and current_setting('full_page_writes')='on'
	 and current_setting('synchronous_commit')='on' and not pg_is_in_recovery()`, p.root+"/data").Scan(&ok))
	if !ok {
		p.t.Fatal("not a private durable test instance")
	}
	return conn
}
func (p *crashCluster) recover(d *pg.DB, c *client) *pg.DB {
	p.t.Helper()
	ctx := p.t.Context()
	cfg := d.C
	d.Close()
	p.start()
	p.restart++
	p.checkIdentity()
	recovered, e := pg.Open(ctx, cfg)
	must(p.t, e)
	p.t.Cleanup(recovered.Close)
	must(p.t, recovered.Ready(ctx))
	c.h = httpapi.New(recovered)
	return recovered
}

// The response writer exits the dedicated HTTP child after successful
// commit and before even the status line reaches its loopback client.
const lostReplyExit = 86

type noReply struct{ http.ResponseWriter }

func (w noReply) WriteHeader(status int) {
	if status == http.StatusOK {
		os.Exit(lostReplyExit)
	}
	w.ResponseWriter.WriteHeader(status)
}
func TestLostPublicationReplyChild(t *testing.T) {
	if os.Getenv("RECON_LOST_REPLY_CHILD") != "1" {
		t.Skip("isolated HTTP child")
	}
	var cfg config.Runtime
	must(t, json.NewDecoder(os.Stdin).Decode(&cfg))
	sock := os.Getenv("RECON_TEST_SOCKET")
	if !strings.HasPrefix(sock, "/tmp/recon-pg.") || filepath.Clean(sock) != sock ||
		filepath.Dir(sock) != "/tmp" || strings.ContainsAny(sock, " '") ||
		cfg.DSN != "host="+sock+" dbname=recon_crash_test user=recon_app sslmode=disable" {
		t.Fatal("unexpected cluster")
	}
	d, err := pg.Open(t.Context(), cfg)
	must(t, err)
	defer d.Close()
	fd := os.NewFile(3, "private-loopback")
	listener, err := net.FileListener(fd)
	must(t, err)
	must(t, fd.Close())
	addr, ok := listener.Addr().(*net.TCPAddr)
	if !ok || !addr.IP.IsLoopback() {
		t.Fatal("expected loopback")
	}
	h := httpapi.New(d)
	server := &http.Server{ReadHeaderTimeout: 5 * time.Second, Handler: http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		h.ServeHTTP(noReply{w}, r)
	})}
	t.Fatal(server.Serve(listener))
}

func sendWithoutReply(t *testing.T, d *pg.DB, c client, actor, path, key string, input M) {
	t.Helper()
	ctx, cancel := context.WithTimeout(t.Context(), 30*time.Second)
	defer cancel()
	listener, err := net.ListenTCP("tcp4", &net.TCPAddr{IP: net.IPv4(127, 0, 0, 1)})
	must(t, err)
	url := "http://" + listener.Addr().String() + "/v1/" + path
	fd, err := listener.File()
	must(t, err)
	cmd := exec.CommandContext(ctx, os.Args[0], "-test.run=^TestLostPublicationReplyChild$")
	cmd.Env = append(os.Environ(), "RECON_LOST_REPLY_CHILD=1")
	cmd.Stdin = strings.NewReader(pg.JSON(d.C))
	cmd.ExtraFiles = []*os.File{fd}
	err = cmd.Start()
	must(t, fd.Close())
	must(t, listener.Close())
	must(t, err)
	done := make(chan error, 1)
	go func() { done <- cmd.Wait() }()
	input["scope_id"] = scope
	request, err := http.NewRequestWithContext(ctx, "POST", url, strings.NewReader(pg.JSON(input)))
	must(t, err)
	request.Header.Set("Authorization", "Bearer "+c.tokens[actor])
	request.Header.Set("X-Request-ID", key)
	request.Header.Set("Idempotency-Key", key)
	raw := http.Client{Transport: &http.Transport{DisableKeepAlives: true}}
	resp, err := raw.Do(request)
	if resp != nil {
		_ = resp.Body.Close()
		t.Fatalf("API exposed status %d before the interrupted response", resp.StatusCode)
	}
	if !errors.Is(err, io.EOF) && !errors.Is(err, syscall.ECONNRESET) {
		t.Fatalf("unexpected disconnect: %v", err)
	}
	var exit *exec.ExitError
	if err = <-done; !errors.As(err, &exit) || exit.ExitCode() != lostReplyExit {
		t.Fatalf("HTTP child failed at the wrong boundary: %v", err)
	}
}

func TestPublicationCrash(t *testing.T) {
	if os.Getenv("RECON_CRASH_CLUSTER") != "1" {
		t.Skip("make test-publish-crash")
	}
	ctx := t.Context()
	p := startDisposableCluster(t)
	d, c, now, _, approve := calendarFixture(t, "recon_crash_test")
	approve("OPEN")
	place(t, d, "A")
	place(t, d, "B")
	compute := func() {
		t.Helper()
		must(t, schedule.Scan(ctx, d, scope, now))
		must(t, app.Work(ctx, d))
	}
	proposal := func(n int) M {
		t.Helper()
		candidate := c.call("REVIEWER", fmt.Sprintf("candidates/%d", n), nil, "", 200)
		q := M{"reason": "independent verification", "scope_id": scope}
		for _, field := range []string{"snapshot_id", "digest", "version", "expected_current_report_id"} {
			q[field] = candidate[field]
		}
		return q
	}
	compute()
	c.call("REVIEWER", "candidates/1/approve", proposal(1), "", 200)
	must(t, delivery.Dispatch(ctx, d))
	c.call("RECIPIENT", "reports/1/download", nil, "", 200)
	c.call("RECIPIENT", "receipts", M{"report_id": 1, "delivery_id": 1}, "", 200)
	aligned, err := os.ReadFile("../fixtures/offset/A/trades-001.csv")
	must(t, err)
	correction(t, d, "B", 2, func(string) string { return string(aligned) })
	compute()
	count(t, d, "candidate where id=2 and summary->>'result'='MATCHED'", 1)
	q := proposal(2)
	const route = "candidates/2/approve"
	key := pg.Token()
	owner := p.owner()
	// A deferred trigger runs inside COMMIT, after the approval, pointer,
	// outbox, idempotency and audit records have all been written.
	_, err = owner.Exec(ctx, `create function wait_at_commit() returns trigger language plpgsql as $$
	begin
	 if not exists(select from report r join day_control d on d.current_report_id=r.id
	    join outbox o on o.report_id=r.id join approval a on a.object_type='candidate' and a.object_id=r.candidate_id
	    join audit_event e on e.action=NEW.operation and e.request_id=NEW.request_id
	    where r.candidate_id=2 and r.state='CURRENT' and r.id=(NEW.response->>'report_id')::bigint)
	    then raise exception 'incomplete publication'; end if;
	 perform pg_advisory_xact_lock(88019,2);
	 return NEW;
	end $$;
	create constraint trigger test_before_commit after insert on api_idempotency
	deferrable initially deferred for each row when (NEW.operation='POST /v1/candidates/2/approve')
	execute function wait_at_commit();
	select pg_advisory_lock(88019,2)`)
	must(t, err)
	request := httptest.NewRequest("POST", "/v1/"+route, bytes.NewBufferString(pg.JSON(q)))
	request.Header.Set("Authorization", "Bearer "+c.tokens["REVIEWER"])
	request.Header.Set("X-Request-ID", key)
	request.Header.Set("Idempotency-Key", key)
	pending := make(chan int, 1)
	go func(h http.Handler) {
		recorder := httptest.NewRecorder()
		h.ServeHTTP(recorder, request)
		pending <- recorder.Code
	}(c.h)
	start := time.Now()
	for {
		var waiting bool
		must(t, owner.QueryRow(ctx, `select exists(select from pg_locks where locktype='advisory'
		  and classid=88019 and objid=2 and not granted)`).Scan(&waiting))
		if waiting {
			break
		}
		select {
		case code := <-pending:
			t.Fatalf("approval ended before commit barrier with status %d", code)
		case <-time.After(10 * time.Millisecond):
		}
		if time.Since(start) > 4*time.Second {
			t.Fatal("no publication commit barrier")
		}
	}
	count(t, d, "day_control where current_report_id=1", 1)
	p.control("stop", "-m", "immediate")
	if status := <-pending; status != 503 {
		t.Fatalf("unexpected response on database crash: %d", status)
	}
	d = p.recover(d, &c)
	owner = p.owner()
	_, err = owner.Exec(ctx, "drop trigger test_before_commit on api_idempotency; drop function wait_at_commit()")
	must(t, err)
	count(t, d, "report where id=1 and state='CURRENT'", 1)
	count(t, d, "day_control where current_report_id=1", 1)
	count(t, d, "candidate", 2)
	count(t, d, "batch where revision=2 and state='REVIEW_PENDING'", 1)
	count(t, d, "report", 1)
	count(t, d, "outbox", 1)
	count(t, d, "receipt", 1)
	count(t, d, "approval where object_type='candidate' and object_id=2", 0)
	count(t, d, "audit_event where action='POST /v1/candidates/2/approve'", 0)
	count(t, d, "api_idempotency where operation='POST /v1/candidates/2/approve'", 0)
	c.call("RECIPIENT", "reports/1/download", nil, "", 200)
	t.Log("Immediate cluster stop inside COMMIT: R1 current and downloadable, two sealed candidates, no R2 approval, audit, replay record, report or delivery")
	sendWithoutReply(t, d, c, "REVIEWER", route, key, q)
	p.control("stop", "-m", "immediate")
	d = p.recover(d, &c)
	x := c.call("REVIEWER", route, q, key, 200)
	y := c.call("REVIEWER", route, q, key, 200)
	if pg.JSON(x) != pg.JSON(y) || x["request_id"] != key {
		t.Fatal("publication replay differs from committed response")
	}
	rid := int64(x["report_id"].(float64))
	if rid == 1 {
		t.Fatal("wrong revision")
	}
	count(t, d, fmt.Sprintf("day_control where current_report_id=%d", rid), 1)
	count(t, d, "report where state='CURRENT' and candidate_id=2", 1)
	count(t, d, "report where state='SUPERSEDED' and id=1", 1)
	count(t, d, "approval where object_type='candidate' and object_id=2", 1)
	count(t, d, "audit_event where action='POST /v1/candidates/2/approve'", 1)
	count(t, d, "api_idempotency where operation='POST /v1/candidates/2/approve'", 1)
	count(t, d, "outbox where state='PENDING'", 1)
	count(t, d, "receipt", 1)
	c.call("RECIPIENT", "reports/1/download", nil, "", 404)
	t.Logf("API exited before approval status line, second immediate cluster stop: R2 report %d, one audit, one approval, one pending dispatch, identical replay", rid)
	must(t, delivery.Dispatch(ctx, d))
	var did int64
	must(t, d.QueryRow(ctx, "select id from delivery where report_id=$1 and recipient='RECIPIENT'", rid).Scan(&did))
	c.call("RECIPIENT", fmt.Sprintf("reports/%d/download", rid), nil, "", 200)
	receipt := M{"report_id": rid, "delivery_id": did}
	ackKey := pg.Token()
	sendWithoutReply(t, d, c, "RECIPIENT", "receipts", ackKey, receipt)
	p.control("stop", "-m", "immediate")
	d = p.recover(d, &c)
	x = c.call("RECIPIENT", "receipts", receipt, ackKey, 200)
	y = c.call("RECIPIENT", "receipts", receipt, ackKey, 200)
	if pg.JSON(x) != pg.JSON(y) || x["request_id"] != ackKey {
		t.Fatal("receipt replay differs from committed response")
	}
	if err := delivery.Dispatch(ctx, d); !errors.Is(err, pgx.ErrNoRows) {
		t.Fatal("a recovered dispatch was repeated", err)
	}
	count(t, d, "outbox where state='SENT'", 2)
	count(t, d, "delivery where state='ACKED'", 2)
	count(t, d, "receipt", 2)
	count(t, d, "audit_event where action='POST /v1/receipts'", 2)
	count(t, d, "api_idempotency where operation='POST /v1/receipts'", 2)
	count(t, d, "report", 2)
	if p.restart != 3 {
		t.Fatal("incomplete recovery sequence")
	}
	t.Log("API exited before receipt status line, third immediate cluster stop: two acknowledged deliveries, two receipts, no pending dispatch or duplicate")
}
