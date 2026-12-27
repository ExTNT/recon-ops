package integration

import (
	"archive/zip"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"github.com/jackc/pgx/v5"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"recon/internal/app"
	"recon/internal/auth"
	"recon/internal/config"
	"recon/internal/delivery"
	"recon/internal/httpapi"
	"recon/internal/metrics"
	"recon/internal/reconcile"
	"recon/internal/report"
	"recon/internal/schedule"
	"recon/internal/store/pg"
	"recon/tests/contract/validation"
	"recon/tests/standalone"
	"strings"
	"sync"
	"testing"
	"time"
)

const scope = "TEST01"
const day = "2026-12-18"

func must(t *testing.T, e error) {
	t.Helper()
	if e != nil {
		t.Fatal(e)
	}
}
func fixture(t *testing.T) (*pg.DB, context.Context) {
	t.Helper()
	ctx := t.Context()
	dir := os.Getenv("RECON_TEST_DATA")
	sock := os.Getenv("RECON_TEST_SOCKET")
	if dir != "" && sock != "" {
		t.Fatal("ambiguous database configuration")
	}
	if dir == "" && sock == "" {
		t.Skip("make test-standalone or make test-db")
	}
	c := config.Runtime{Instance: "test-local", Root: t.TempDir(), Pool: 24, Version: "integration", Boot: "test-boot", Chunk: 1 << 20, Disk: 64 << 20}
	for _, v := range []string{"archive", "inbox", "uploads", "work", "reports"} {
		p := c.Root + "/" + v
		must(t, os.Mkdir(p, 0700))
		must(t, os.WriteFile(p+"/.recon-instance", []byte(c.Instance), 0444))
	}
	var d *pg.DB
	if dir != "" {
		p, e := standalone.Open(ctx, dir)
		must(t, e)
		d = &pg.DB{Pool: p, C: c}
		_, e = p.Exec(ctx, "create role recon_app;create role recon_read;create role recon_backup;")
		must(t, e)
	} else {
		if !strings.HasPrefix(sock, "/tmp/recon-pg.") || filepath.Clean(sock) != sock || strings.ContainsAny(sock, " '") {
			t.Fatal("unknown test socket")
		}
		c.DSN = "host=" + sock + " user=recon_owner dbname=postgres sslmode=disable"
		var e error
		d, e = pg.Open(ctx, c)
		must(t, e)
	}
	t.Cleanup(func() {
		d.Close()
		filepath.WalkDir(c.Root+"/reports", func(p string, f os.DirEntry, e error) error {
			if e == nil && f.IsDir() {
				return os.Chmod(p, 0700)
			}
			return e
		})
	})
	if d.Migrate(ctx, false) == nil {
		t.Fatal("initialized without --init")
	}
	must(t, d.Migrate(ctx, true))
	must(t, d.Migrate(ctx, false))
	must(t, d.Ready(ctx))
	other := &pg.DB{Pool: d.Pool, C: c}
	other.C.Instance = "foreign"
	if other.Migrate(ctx, true) == nil {
		t.Fatal("instance identity")
	}
	return d, ctx
}
func place(t *testing.T, d *pg.DB, side string) {
	p := d.C.Root + "/inbox/" + scope + "/" + day + "/" + side + "/1"
	must(t, os.MkdirAll(p, 0700))
	for _, f := range []string{"trades-001.csv", "manifest.json"} {
		b, e := os.ReadFile("../fixtures/offset/" + side + "/" + f)
		must(t, e)
		must(t, os.WriteFile(p+"/"+f, b, 0600))
	}
}
func count(t *testing.T, d *pg.DB, q string, want int) {
	t.Helper()
	var n int
	must(t, d.QueryRow(t.Context(), "select count(*) from "+q).Scan(&n))
	if n != want {
		t.Fatalf("%s: %d != %d", q, n, want)
	}
}
func TestWorkflow(t *testing.T) {
	d, ctx := fixture(t)
	now := time.Date(2026, 12, 19, 0, 0, 0, 0, time.UTC)
	cfg := config.Rule{Timezone: "Asia/Shanghai", Start: day, Arrival: "18:00", Deadline: "01:30", Owner: "operator", Retention: 1, Mapping: "trade-csv/v1", Calendar: map[string]string{day: "OPEN", "2026-12-19": "CLOSED"}}
	api := client{t, httpapi.New(d), map[string]string{}}
	seed := auth.Seed{Scope: scope, Mode: "TEST"}
	for _, role := range []string{"ADMIN", "REVIEWER", "HANDLER", "RECIPIENT", "AUDITOR", "SOURCE_B", "OPS"} {
		roles := []string{role}
		if role == "ADMIN" {
			roles = append(roles, "REVIEWER")
		}
		seed.Users = append(seed.Users, auth.User{Username: role, Person: role, Password: pg.Token(), Roles: roles})
	}
	must(t, auth.Bootstrap(ctx, d, []byte(pg.JSON(seed))))
	_, e := d.Exec(ctx, "update system_gate set frozen=false")
	must(t, e)
	if os.Getenv("RECON_TEST_DATA") != "" {
		_, e = d.Exec(ctx, "SET ROLE recon_app")
		must(t, e)
	} else {
		// Close the admin pool before the first business request.
		clientConfig := d.C
		clientConfig.DSN = strings.Replace(clientConfig.DSN, "user=recon_owner", "user=recon_app", 1)
		runtimeDB, err := pg.Open(ctx, clientConfig)
		must(t, err)
		d.Close()
		*d = *runtimeDB
		must(t, d.Ready(ctx))
	}
	for _, u := range seed.Users {
		m := api.call("", "sessions", M{"username": u.Username, "password": u.Password}, "", 200)
		api.tokens[u.Username] = m["token"].(string)
	}
	api.call("ADMIN", "config-versions", M{"config": cfg, "reason": "intake"}, "cfg", 200)
	api.call("ADMIN", "config-versions/1/approve", M{"version": 1, "reason": "self"}, "self", 403)
	api.call("REVIEWER", "config-versions/1/approve", M{"version": 1, "reason": "configured"}, "approve", 200)
	api.call("AUDITOR", "replay-previews", M{"business_date": day, "mode": "RETRY"}, "no", 403)
	api.call("AUDITOR", "cases?scope_id=OTHER", nil, "", 403)
	api.call("OPS", "dashboard", nil, "", 200)
	// Audit pages filter the local date of the operation. There is no
	// business_date column on audit_event, including for config approvals.
	_, e = d.Exec(ctx, `insert into audit_event(scope_id,actor,request_id,action,detail,created_at)
        values('TEST01','OPS','audit-midnight','TEST','{}','2000-01-02T16:00:00Z'),
              ('TEST01','OPS','audit-earlier','TEST','{}','2000-01-02T15:59:59Z')`)
	must(t, e)
	items := api.call("AUDITOR", "audit?scope_id=TEST01&business_date=2000-01-03", nil, "", 200)["items"].([]any)
	if len(items) != 1 || items[0].(M)["request_id"] != "audit-midnight" {
		t.Fatal("audit history did not use operation date in business timezone")
	}
	for _, path := range []string{
		"audit?scope_id=TEST01&business_date=2026-02-30",
		"dashboard?scope_id=TEST01&scope_id=OTHER",
		"reports?scope_id=TEST01&limit=1&limit=80",
		"cases?scope_id=TEST01&bad=%gg",
		"cases?scope_id=TEST01&unregistered=foo",
		"config-versions?scope_id=TEST01&business_date=2026-12-18",
		"requests/invalid%20id",
	} {
		api.call("AUDITOR", path, nil, "", 400)
	}
	api.call("ADMIN", "config-versions?scope_id=OTHER", M{"config": cfg, "reason": "ambiguous"}, "", 400)
	count(t, d, "config_version", 1)
	place(t, d, "A")
	must(t, schedule.Scan(ctx, d, scope, now))
	count(t, d, "expected_delivery", 2)
	count(t, d, "alert where code='MISSING'", 1)
	count(t, d, "alert where code='MISSING_CALENDAR'", 1)
	place(t, d, "B")
	if os.Getenv("RECON_TEST_SOCKET") != "" {
		// Race operator-requested scope scan with normal all-scope scheduling.
		var wg sync.WaitGroup
		for _, sc := range []string{"", scope} {
			wg.Add(1)
			go func() {
				defer wg.Done()
				if err := schedule.Scan(ctx, d, sc, now); err != nil {
					t.Error(err)
				}
			}()
		}
		wg.Wait()
		count(t, d, "batch", 1)
		count(t, d, "input_snapshot", 1)

	}
	must(t, schedule.Scan(ctx, d, scope, now))
	must(t, schedule.Scan(ctx, d, scope, now))
	count(t, d, "alert where closed_at is null and code='MISSING'", 0)
	count(t, d, "batch", 1)
	count(t, d, "input_manifest", 2)
	var first schedule.Lease
	if os.Getenv("RECON_TEST_SOCKET") != "" {
		t.Log("20 real PostgreSQL claimants")
		var wg sync.WaitGroup
		ch := make(chan schedule.Lease, 20)
		for i := 0; i < 20; i++ {
			wg.Add(1)
			go func() {
				defer wg.Done()
				l, e := schedule.Claim(ctx, d)
				if e == nil {
					ch <- l
				} else if !errors.Is(e, pgx.ErrNoRows) {
					t.Error(e)
				}
			}()
		}
		wg.Wait()
		close(ch)
		if len(ch) != 1 {
			t.Fatal("claimants", len(ch))
		}
		first = <-ch
	} else {
		first, e = schedule.Claim(ctx, d)
		must(t, e)
		if _, e = schedule.Claim(ctx, d); !errors.Is(e, pgx.ErrNoRows) {
			t.Fatal(e)
		}
	}
	must(t, first.Renew(ctx, d))
	liveLease := func() any {
		r := api.call("AUDITOR", "batches/1", nil, "", 200)
		value, exists := r["lease_until"]
		if !exists {
			t.Fatal("batch lease field missing")
		}
		return value
	}
	if liveLease() == nil {
		t.Fatal("active attempt lease is missing")
	}
	_, e = d.Exec(ctx, "update attempt set lease_until=now()-interval '1 second'")
	must(t, e)
	if liveLease() != nil {
		t.Fatal("expired lease still displayed as current")
	}
	hist := api.call("AUDITOR", "batches/1/attempts", nil, "", 200)["items"].([]any)
	if len(hist) != 1 || hist[0].(map[string]any)["lease_until"] == nil {
		t.Fatal("historical lease missing")
	}
	if !errors.Is(first.Renew(ctx, d), schedule.Lost) {
		t.Fatal("renewed after expiry")
	}
	takeover := d
	var oldPID, nextPID int
	if os.Getenv("RECON_TEST_SOCKET") != "" {
		c := d.C
		c.Pool = 1
		takeover, e = pg.Open(ctx, c)
		must(t, e)
		defer takeover.Close()
		must(t, d.QueryRow(ctx, "SELECT pg_backend_pid()").Scan(&oldPID))
		must(t, takeover.QueryRow(ctx, "SELECT pg_backend_pid()").Scan(&nextPID))
		if oldPID == nextPID {
			t.Fatal("takeover reused worker connection")
		}
		t.Logf("worker PID %d, takeover PID %d", oldPID, nextPID)
	}
	next, e := schedule.Claim(ctx, takeover)
	must(t, e)
	if first.Token >= next.Token || !errors.Is(first.Renew(ctx, d), schedule.Lost) {
		t.Fatal("fence")
	}
	count(t, d, "attempt where state='LEASE_LOST'", 1)
	if !errors.Is(app.Seal(ctx, d, first, "obsolete", report.Result{}), schedule.Lost) {
		t.Fatal("stale worker submitted")
	}
	if !errors.Is(app.Stage(ctx, d, first, nil), schedule.Lost) {
		t.Fatal("stale worker advanced progress")
	}
	must(t, app.Execute(ctx, takeover, next))
	if os.Getenv("RECON_TEST_SOCKET") != "" {
		t.Logf("lease tokens %d -> %d, stale progress and candidate rows 0", first.Token, next.Token)
		count(t, d, "attempt where state='LEASE_LOST' and progress=0", 1)
		count(t, d, "candidate c join attempt a on c.attempt_id=a.id where a.state='LEASE_LOST'", 0)
		observe(t, d, "A08", M{"separate_backends": oldPID != nextPID})
	}
	count(t, d, "candidate", 1)
	count(t, d, "stage_diff", 2)
	count(t, d, `audit_event e join candidate c on e.detail->>'attempt_id'=c.attempt_id::text
		where e.action='SEALED' and e.detail->>'digest'=c.digest and (e.detail->>'sort_peak_bytes')::bigint>0`, 1)
	count(t, d, "case_work", 0)
	api.chain(d, now)
	if os.Getenv("RECON_REBUILD_TEST") == "1" && os.Getenv("RECON_TEST_SOCKET") != "" {
		check := exec.CommandContext(ctx, "python3", "-B", "rebuild.py", d.C.Root)
		check.Stdout, check.Stderr = os.Stdout, os.Stderr
		must(t, check.Run())
	}
	api.extended(d, now)
	api.publicationBoundary(d)
	probes := http.NewServeMux()
	metrics.Register(probes, d)
	for _, p := range []string{"/healthz", "/readyz", "/metrics", "/version"} {
		w := httptest.NewRecorder()
		probes.ServeHTTP(w, httptest.NewRequest("GET", p, nil))
		if w.Code != 200 || p == "/metrics" && !strings.Contains(w.Body.String(), "recon_scan_age_seconds") {
			t.Fatal(p, w.Code)
		}
	}
}

type M = pg.Object
type client struct {
	t      *testing.T
	h      http.Handler
	tokens map[string]string
}

// Deliberately return a status instead of failing from a competing goroutine.
func (c client) postStatus(user, path string, body M) int {
	r := httptest.NewRequest("POST", "/v1/"+path, strings.NewReader(pg.JSON(body)))
	r.Header.Set("Authorization", "Bearer "+c.tokens[user])
	r.Header.Set("Idempotency-Key", pg.Token())
	w := httptest.NewRecorder()
	c.h.ServeHTTP(w, r)
	return w.Code
}

func (c client) call(user, path string, b any, key string, want int) M {
	c.t.Helper()
	method := "GET"
	payload := ""
	if b != nil {
		method = "POST"
		if obj, ok := b.(M); ok {
			if path != "sessions" {
				obj["scope_id"] = scope
			}
			payload = pg.JSON(obj)
		} else {
			payload = string(b.([]byte))
		}
	} else if path != "me" && !strings.Contains(path, "?") {
		path += "?scope_id=" + scope
	}
	r := httptest.NewRequest(method, "/v1/"+path, strings.NewReader(payload))
	w := httptest.NewRecorder()
	if key == "" {
		key = pg.Token()
	}
	r.Header.Set("Authorization", "Bearer "+c.tokens[user])
	r.Header.Set("Idempotency-Key", key)
	r.Header.Set("X-Request-ID", key)
	c.h.ServeHTTP(w, r)
	if w.Code != want {
		if w.Header().Get("Content-Type") == "application/zip" {
			c.t.Fatalf("request %s %s returned a report archive with status %d, expected %d", user, path, w.Code, want)
		}
		c.t.Fatalf("request %s %s %d != %d body %.260s", user, path, w.Code, want, w.Body.String())
	}
	validation.Exchange(c.t, r, payload, w)
	if w.Header().Get("Content-Type") == "application/zip" {
		z, e := zip.NewReader(bytes.NewReader(w.Body.Bytes()), int64(w.Body.Len()))
		must(c.t, e)
		if len(z.File) != 4 {
			c.t.Fatal("invalid artifact")
		}
		return nil
	}
	var o M
	must(c.t, json.Unmarshal(w.Body.Bytes(), &o))
	return o
}

type interruptedDownload struct{ *httptest.ResponseRecorder }

func (interruptedDownload) Write([]byte) (int, error) { return 0, errors.New("receiver disconnected") }

func (c client) chain(d *pg.DB, now time.Time) {
	t := c.t
	ctx := t.Context()
	get := func(user, path string) M { return c.call(user, path, nil, "", 200) }
	list := func(user, path string) []any { return get(user, path)["items"].([]any) }
	for _, p := range []string{"batches", "batches/1", "batches/1/attempts", "files", "files/1", "deliveries", "alerts", "audit", "replay-requests", "reports", "withdrawals", "config-versions"} {
		get("AUDITOR", p)
	}
	approve := func(n int) M {
		m := get("REVIEWER", fmt.Sprintf("candidates/%d", n))
		a := M{"reason": "verified"}
		for _, k := range []string{"snapshot_id", "digest", "version", "expected_current_report_id"} {
			a[k] = m[k]
		}
		return a
	}
	if get("AUDITOR", "batches/1")["lease_until"] != nil || list("AUDITOR", "batches")[0].(map[string]any)["lease_until"] != nil {
		t.Fatal("sealed candidate displayed with a live lease")
	}
	summary := get("OPS", "dashboard")
	if summary["gate_frozen"] != false || summary["pending_reviews"] != float64(1) || summary["server_time"] == nil || summary["scan_age_seconds"] == nil {
		t.Fatal("dashboard must report actual gate, scan age, server time and pending reviews")
	}
	recent, ok := summary["recent_batches"].([]any)
	if !ok || len(recent) != 1 || recent[0].(M)["result"] != "DIFF" || recent[0].(M)["state"] != "REVIEW_PENDING" {
		t.Fatal("dashboard missing current candidate")
	}
	count(t, d, "attempt where state='SUCCEEDED' and new_cases=2", 1)
	count(t, d, "day_control where published_cases=0 and closed_cases=0", 1)
	first := approve(1)
	if len(list("REVIEWER", "candidates/1/differences")) != 2 {
		t.Fatal("not visible to reviewer")
	}
	c.call("RECIPIENT", "candidates/1", nil, "", 403)
	c.call("REVIEWER", "candidates/1/approve", first, "publish1", 200)
	c.call("REVIEWER", "candidates/1/approve", first, "publish1", 200)
	c.call("REVIEWER", "candidates/1/approve", first, "second", 409)
	first["reason"] = "changed"
	c.call("REVIEWER", "candidates/1/approve", first, "publish1", 409)
	first["reason"] = "verified"
	get("REVIEWER", "requests/publish1")
	count(t, d, "outbox", 1)
	count(t, d, "case_work", 2)
	count(t, d, "day_control where published_cases=2 and closed_cases=0", 1)
	if get("HANDLER", "cases")["timezone"] != "Asia/Shanghai" || get("HANDLER", "dashboard")["open_cases"] != float64(2) {
		t.Fatal("dashboard totals or zone")
	}
	row := list("HANDLER", "cases")[0].(M)
	filterPath := "cases?scope_id=TEST01&state=OPEN&reason=AMOUNT_MINOR&limit=1"
	filtered := get("HANDLER", filterPath)
	if items := filtered["items"].([]any); len(items) != 1 || items[0].(M)["id"] != row["id"] || filtered["next_cursor"] == "" {
		t.Fatal("sparse reason first page")
	}
	later := get("HANDLER", filterPath+"&cursor="+filtered["next_cursor"].(string))
	if items := later["items"].([]any); len(items) != 1 || items[0].(M)["id"] == row["id"] || later["next_cursor"] != "" {
		t.Fatal("sparse reason lost the next identity")
	}
	if len(list("HANDLER", "cases?scope_id=TEST01&reason=QUANTITY")) != 0 {
		t.Fatal("reason filter mismatch")
	}
	path := fmt.Sprintf("cases/%.0f/events", row["id"])
	event := func(user, action string, version any, want int) M {
		return c.call(user, path, M{"version": version, "action": action, "assignee": "HANDLER", "reason": "evidence"}, "", want)
	}
	m := event("REVIEWER", "ASSIGN", row["version"], 200)
	event("HANDLER", "SUBMIT", row["version"], 409)
	m = event("HANDLER", "SUBMIT", m["version"], 200)
	m = event("REVIEWER", "CLOSE", m["version"], 200)
	if get("HANDLER", "dashboard")["open_cases"] != float64(1) {
		t.Fatal("closed case included")
	}
	count(t, d, "day_control where published_cases=2 and closed_cases=1", 1)
	if len(list("HANDLER", "cases?scope_id=TEST01&state=CLOSED")) != 1 || len(list("HANDLER", "cases?scope_id=TEST01&state=SUBMITTED")) != 0 {
		t.Fatal("closed state optimization leaked a case")
	}
	m = event("REVIEWER", "REOPEN", m["version"], 200)
	if get("HANDLER", "dashboard")["open_cases"] != float64(2) || len(list("HANDLER", "cases?scope_id=TEST01&state=REOPENED")) != 1 {
		t.Fatal("explicit reopening on the first revision")
	}
	m = event("HANDLER", "ASSIGN", m["version"], 200)
	m = event("HANDLER", "SUBMIT", m["version"], 200)
	m = event("REVIEWER", "CLOSE", m["version"], 200)
	event("REVIEWER", "COMMENT", m["version"], 200)
	count(t, d, "day_control where published_cases=2 and closed_cases=1", 1)
	history := list("HANDLER", path)
	if len(history) != 8 {
		t.Fatal("case history")
	}
	var assigned bool
	for _, entry := range history {
		h := entry.(M)
		if h["history_format"] != "TRANSITION" || h["revision"] != float64(1) || h["report_id"] != float64(1) || h["assignee"] != "HANDLER" {
			t.Fatal("missing transition context", h)
		}
		if h["action"] == "ASSIGN" && h["previous_state"] == "OPEN" && h["actor"] == "REVIEWER" && h["previous_assignee"] == nil && h["result_state"] == "ASSIGNED" {
			assigned = true
		}
	}
	if !assigned {
		t.Fatal("dispatcher and first owner lost")
	}
	deliver := func(n int) {
		must(t, delivery.Dispatch(ctx, d))
		if e := delivery.Dispatch(ctx, d); !errors.Is(e, pgx.ErrNoRows) {
			t.Fatal(e)
		}
		b := M{"report_id": n, "delivery_id": n}
		c.call("RECIPIENT", "receipts", b, "", 409)
		status := func(want string) {
			t.Helper()
			for _, item := range list("RECIPIENT", "assignments") {
				row := item.(M)
				if row["delivery_id"] == float64(n) {
					if row["download_status"] != want {
						t.Fatalf("download status got %v want %v", row["download_status"], want)
					}
					return
				}
			}
			t.Fatal("missing delivery", n)
		}
		status("NOT_DOWNLOADED")
		if n == 1 {
			head := httptest.NewRequest(http.MethodHead, "/v1/reports/1/download?scope_id="+scope, nil)
			head.Header.Set("Authorization", "Bearer "+c.tokens["RECIPIENT"])
			probe := httptest.NewRecorder()
			c.h.ServeHTTP(probe, head)
			count(t, d, "delivery_event where action in ('DOWNLOAD','DOWNLOAD_UNKNOWN')", 0)
			count(t, d, "audit_event where action='DOWNLOAD_STARTED'", 0)
			if probe.Code != http.StatusMethodNotAllowed || probe.Header().Get("Allow") != "GET" {
				t.Fatalf("metadata request must not read a delivery, got %d", probe.Code)
			}
			c.call("RECIPIENT", "receipts", b, "", 409)
			if os.Getenv("RECON_DOWNLOAD_CRASH_TEST") == "1" && os.Getenv("RECON_TEST_SOCKET") != "" {
				crashDownload(t, d, c)
			}
			r := httptest.NewRequest("GET", "/v1/reports/1/download?scope_id="+scope, nil)
			r.Header.Set("Authorization", "Bearer "+c.tokens["RECIPIENT"])
			c.h.ServeHTTP(interruptedDownload{httptest.NewRecorder()}, r)
			count(t, d, "delivery_event where action='DOWNLOAD'", 0)
			count(t, d, "delivery_event where action='DOWNLOAD_UNKNOWN'", 1)
			assertDownloadFence(t, d)
			status("UNKNOWN")
			count(t, d, "pending_download where outcome='UNKNOWN' and delivery_id=1", 1)
			c.call("RECIPIENT", "receipts", b, "", 409)
		}
		get("RECIPIENT", fmt.Sprintf("reports/%d/download", n))
		count(t, d, "receipt", n-1)
		k := fmt.Sprintf("receipt%d", n)
		a := c.call("RECIPIENT", "receipts", b, k, 200)
		if c.call("RECIPIENT", "receipts", b, k, 200)["id"] != a["id"] {
			t.Fatal("different receipt")
		}
		status("WRITTEN")
		count(t, d, "pending_download", 0)
		count(t, d, "download_attempt where outcome='COMPLETE'", n)
		count(t, d, "download_attempt where outcome='UNKNOWN' and confirmation_id is not null", 1)
		count(t, d, "alert where code='DOWNLOAD_UNKNOWN' and closed_at is null", 0)
		if len(list("RECIPIENT", "receipts")) != n {
			t.Fatal("history")
		}
	}
	deliver(1)
	if os.Getenv("RECON_DOWNLOAD_CRASH_TEST") == "1" && os.Getenv("RECON_TEST_SOCKET") != "" {
		downloadAfterReceipt(t, d, c)
	}
	p := "uploads?scope_id=TEST01&business_date=2026-12-18&source=B&source_version=2&name="
	csv, e := os.ReadFile("../fixtures/offset/A/trades-001.csv")
	must(t, e)
	raw, e := os.ReadFile("../fixtures/offset/A/manifest.json")
	must(t, e)
	var manifest M
	must(t, json.Unmarshal(raw, &manifest))
	manifest["source"] = "B"
	manifest["source_version"] = 2
	manifest["corrects_version"] = 1
	c.call("SOURCE_B", p+"trades-001.csv", csv, "csv", 200)
	c.call("SOURCE_B", p+"trades-001.csv", csv, "csv", 200)
	must(t, schedule.Scan(ctx, d, scope, now))
	count(t, d, "batch", 1)
	c.call("SOURCE_B", p+"manifest.json", []byte(pg.JSON(manifest)), "manifest", 200)
	must(t, schedule.Scan(ctx, d, scope, now))
	count(t, d, "batch", 2)
	count(t, d, "input_manifest", 3)
	must(t, app.Work(ctx, d))
	count(t, d, "candidate where summary->>'result'='MATCHED'", 1)
	count(t, d, "day_control where current_report_id=1", 1)
	var previousReport int64
	must(t, d.QueryRow(ctx, "select current_report_id from day_control where business_date='2026-12-18'").Scan(&previousReport))
	c.call("REVIEWER", "candidates/2/approve", approve(2), "publish2", 200)
	c.call("REVIEWER", "candidates/1/approve", first, "publish1", 200)
	count(t, d, "day_control where current_report_id=2", 1)
	summary = get("OPS", "dashboard")
	recent, ok = summary["recent_batches"].([]any)
	if !ok || len(recent) != 2 || recent[0].(M)["result"] != "MATCHED" || recent[0].(M)["report_state"] != "CURRENT" || recent[1].(M)["report_state"] != "SUPERSEDED" {
		t.Fatal("dashboard latest revisions or report status")
	}
	count(t, d, "case_work where state='DISAPPEARED'", 2)
	count(t, d, "day_control where published_cases=2 and closed_cases=0", 1)
	if len(list("HANDLER", "cases?scope_id=TEST01&state=CLOSED")) != 0 {
		t.Fatal("stale closed state")
	}
	if get("HANDLER", "dashboard")["open_cases"] != float64(2) {
		t.Fatal("disappeared cases need confirmation")
	}
	count(t, d, "case_event", 8)
	count(t, d, "report where state='SUPERSEDED'", 1)
	c.call("RECIPIENT", "reports/1/download", nil, "", 404)
	deliver(2)
	count(t, d, "audit_event where action='DENIED'", 4)
	t.Log("revision 1 DIFF, two differences resolved by revision 2 MATCHED; duplicate approvals and receipts retained original IDs")
	observe(t, d, "A13", M{"before_approval": previousReport})
	observe(t, d, "A15", nil)
}

func (c client) extended(d *pg.DB, now time.Time) {
	t := c.t
	ctx := t.Context()
	// An archived v1 approval must be retrievable without re-reading old media.
	var v1 string
	must(t, d.QueryRow(ctx, "select artifact from candidate where id=1").Scan(&v1))
	v1 = d.C.Root + "/reports/" + v1
	must(t, os.Rename(v1, v1+".offline"))
	old := c.call("REVIEWER", "candidates/1", nil, "", 200)
	b := M{"reason": "verified"}
	for _, k := range []string{"digest", "version", "snapshot_id", "expected_current_report_id"} {
		b[k] = old[k]
	}
	c.call("REVIEWER", "candidates/1/approve", b, "publish1", 200)
	count(t, d, "day_control where not frozen and current_report_id=2", 1)
	must(t, os.Rename(v1+".offline", v1))
	rows, e := d.Query(ctx, "select archive_key,digest from input_manifest where source='B' order by source_version")
	must(t, e)
	total := 0
	for rows.Next() {
		var key, h string
		must(t, rows.Scan(&key, &h))
		raw, e := os.ReadFile(d.C.Root + "/archive/" + key + "/manifest.json")
		must(t, e)
		if pg.Hash(string(raw)) != h {
			t.Fatal("archive hash")
		}
		total++
	}
	must(t, rows.Err())
	rows.Close()
	if total != 2 {
		t.Fatal("source revisions")
	}
	observe(t, d, "A05", nil)
	count(t, d, "expected_delivery where business_date='2026-12-18' and (deadline at time zone 'Asia/Shanghai')::date='2026-12-19'", 2)
	count(t, d, "expected_delivery where business_date='2026-12-19'", 0)
	observe(t, d, "A01", M{"scan_at": now.Format(time.RFC3339)})
	c.call("AUDITOR", "reports/2/download", nil, "", 403)
	c.call("AUDITOR", "config-versions", M{"reason": "bad", "grant": M{"username": "AUDITOR", "role": "ADMIN", "enabled": true}}, "", 403)
	c.call("AUDITOR", "candidates/2/approve", b, "", 403)
	count(t, d, "audit_event where actor='AUDITOR' and action='DENIED'", 5)
	observe(t, d, "A16", nil)
	// Simulate a crash during correction after a committed stage chunk.
	preview := c.call("OPS", "replay-previews", M{"mode": "CORRECTION", "business_date": day}, "", 200)
	q := M{"reason": "reprocess", "business_date": day, "mode": "CORRECTION", "preview_id": preview["id"], "snapshot_id": preview["snapshot_id"], "expected_current_report_id": 2}
	request := c.call("OPS", "replay-requests", q, "", 202)
	var scanDone chan error
	if os.Getenv("RECON_TEST_SOCKET") != "" {
		scanDone = make(chan error, 1)
		go func() { scanDone <- schedule.Scan(ctx, d, "", now) }()
	}
	c.call("REVIEWER", "replay-requests/1/approve", M{"reason": "approved", "version": request["version"]}, "", 200)
	if scanDone != nil {
		must(t, <-scanDone)
		count(t, d, "batch where state='QUEUED' and revision=3", 1)
		count(t, d, "batch", 3)
		count(t, d, "day_control where target_revision=3 and current_report_id=2", 1)
		observe(t, d, "A07", nil)
	}
	l, e := schedule.Claim(ctx, d)
	must(t, e)
	must(t, app.Stage(ctx, d, l, []reconcile.Difference{{Key: "abandoned", Kind: "L", Reasons: []string{"ONLY_A"}, A: &reconcile.Trade{TradeID: "abandoned"}}}))
	must(t, l.Fail(ctx, d, "STORAGE_ERROR", nil))
	count(t, d, "batch where state='QUEUED' and available_at>now()", 1)
	count(t, d, "day_control where current_report_id=2", 1)
	count(t, d, "case_work where key='abandoned'", 0)
	c.call("RECIPIENT", "reports/2/download", nil, "", 200)
	_, e = d.Exec(ctx, "update batch set available_at=now() where state='QUEUED'")
	must(t, e)
	orig := d.C.Disk
	var capacity M
	if mode := os.Getenv("RECON_SPACE_MODE"); mode != "" {
		capacity = exerciseVolume(t, d, c, mode)
	} else {
		d.C.Disk = 1
		capacity = M{"limited_bytes": d.C.Disk, "restored_bytes": orig}
		if app.Work(ctx, d) == nil {
			t.Fatal("insufficient scratch ignored")
		}
		d.C.Disk = orig
		t.Logf("scratch quota 1 byte → %d bytes; old current report and 3 source manifests retained", orig)
	}
	count(t, d, "alert where code='RESOURCE_LIMIT'", 1)
	count(t, d, "alert where code in ('RESOURCE_LIMIT','STORAGE_ERROR') and object_key='worker' and closed_at is null", 2)
	count(t, d, "day_control where current_report_id=2", 1)
	_, e = d.Exec(ctx, "update batch set available_at=now() where state='QUEUED'")
	must(t, e)
	must(t, app.Work(ctx, d))
	count(t, d, "candidate where batch_id=3 and summary->>'result'='MATCHED'", 1)
	count(t, d, "alert where code in ('RESOURCE_LIMIT','STORAGE_ERROR') and object_key='worker' and state='CLOSED' and recovered_at=closed_at", 2)
	count(t, d, "stage_diff f join candidate k on k.attempt_id=f.attempt_id where key='abandoned'", 0)
	observe(t, d, "A12", nil)
	count(t, d, "attempt where error_code='RESOURCE_LIMIT' and state='FAILED'", 1)
	count(t, d, "attempt where batch_id=3 and state='SUCCEEDED'", 1)
	count(t, d, "input_manifest", 3)
	observe(t, d, "A21", capacity)
	// Rejection and cancellation may never change the report pointer.
	cand := c.call("REVIEWER", "candidates/3", nil, "", 200)
	reject := M{"reason": "discard"}
	for _, k := range []string{"version", "digest", "snapshot_id", "expected_current_report_id"} {
		reject[k] = cand[k]
	}
	c.call("REVIEWER", "candidates/3/reject", reject, "", 200)
	count(t, d, "day_control where current_report_id=2", 1)
	// A genuinely empty side must still yield two L differences.
	input, e := os.ReadFile("../fixtures/offset/B/trades-001.csv")
	must(t, e)
	manifest, e := os.ReadFile("../fixtures/offset/B/manifest.json")
	must(t, e)
	var m reconcile.Manifest
	must(t, json.Unmarshal(manifest, &m))
	submit := func(v int, contents string, zero bool) {
		m.SourceVersion = v
		m.CorrectsVersion = v - 1
		m.ZeroDeclared = zero
		if zero {
			m.Totals[0].AmountMinor = "0"
			m.Totals[0].Records = 0
			m.Parts[0].Records = 0
		} else {
			m.Totals[0].AmountMinor = "30000"
			m.Totals[0].Records = 2
			m.Parts[0].Records = 2
		}
		m.Parts[0].Bytes = int64(len(contents))
		m.Parts[0].SHA256 = pg.Hash(contents)
		endpoint := fmt.Sprintf("uploads?scope_id=TEST01&business_date=%s&source=B&source_version=%d&name=", day, v)
		c.call("SOURCE_B", endpoint+"trades-001.csv", []byte(contents), "", 200)
		c.call("SOURCE_B", endpoint+"manifest.json", []byte(pg.JSON(m)), "", 200)
		must(t, schedule.Scan(ctx, d, scope, now))
	}
	submit(3, reconcile.Header+"\n", true)
	must(t, app.Work(ctx, d))
	count(t, d, "candidate where summary->>'only_a'='2' and summary->>'count_b'='0'", 1)
	observe(t, d, "A02", nil)
	submit(4, strings.ReplaceAll(string(input), "T002", "T001"), false)
	if app.Work(ctx, d) == nil {
		t.Fatal("duplicate allowed")
	}
	count(t, d, "input_manifest where state='QUARANTINED' and error_code='DUPLICATE_KEY' and part_no=1 and line>1", 1)
	submit(5, strings.ReplaceAll(string(input), "11000", "-11000"), false)
	submit(6, strings.ReplaceAll(string(input), "11000", strings.Repeat("9", 39)), false)
	count(t, d, "input_manifest where state='QUARANTINED' and error_code='INVALID_RECORD'", 2)
	count(t, d, "day_control where current_report_id=2", 1)
	observe(t, d, "A04", nil)
	submit(7, string(input), false)
	must(t, app.Work(ctx, d))
	list := c.call("OPS", "batches", nil, "", 200)["items"].([]any)
	row := list[0].(M)
	candidate := fmt.Sprintf("candidates/%.0f", row["candidate_id"])
	current := c.call("REVIEWER", candidate, nil, "", 200)
	for _, k := range []string{"version", "digest", "snapshot_id", "expected_current_report_id"} {
		b[k] = current[k]
	}
	c.call("REVIEWER", candidate+"/approve", b, "", 200)
	count(t, d, "case_work where state='REOPENED'", 2)
	count(t, d, "day_control where published_cases=2 and closed_cases=0", 1)
	count(t, d, "attempt a join candidate c on a.id=c.attempt_id join report r on r.candidate_id=c.id where r.state='CURRENT' and a.new_cases=0", 1)
	if c.call("HANDLER", "dashboard", nil, "", 200)["open_cases"] != float64(2) {
		t.Fatal("reopened case counted more than once")
	}
	count(t, d, "case_event", 8)
	observe(t, d, "A14", nil)
	interruptedDispatch(t, d, c)
	count(t, d, "alert where code='ARTIFACT_UNAVAILABLE' and object_key='3' and closed_at is null", 1)
	must(t, delivery.Dispatch(ctx, d))
	count(t, d, "alert where code='ARTIFACT_UNAVAILABLE' and object_key='3' and state='CLOSED' and recovered_at=closed_at", 1)
	must(t, delivery.Overdue(ctx, d))
	c.call("REVIEWER", "withdrawals/1/approve", M{"reason": "confirmed", "version": 1}, "", 200)
	count(t, d, "delivery where state='FROZEN'", 1)
	count(t, d, "delivery_event where action='WITHDRAWN'", 1)
	if c.call("HANDLER", "dashboard", nil, "", 200)["open_cases"] != float64(0) {
		t.Fatal("withdrawn day visible")
	}
	count(t, d, "delivery_event where action='SUPERSEDED'", 2)
	count(t, d, "alert where code='OVERDUE' and closed_at is null", 0)
	count(t, d, "receipt", 2)
	c.call("RECIPIENT", "reports/3/download", nil, "", 404)
	restoredRelationships(t, d)
	c.call("ADMIN", "config-versions", M{"grant": M{"username": "AUDITOR", "role": "AUDITOR", "enabled": false}, "reason": "revoke"}, "", 200)
	c.call("REVIEWER", "config-versions/2/approve", M{"reason": "confirmed", "version": 2}, "", 200)
	c.call("AUDITOR", "me", nil, "", 401)
	count(t, d, "api_idempotency where response ? 'token' or response ? 'password'", 0)
	c.call("ADMIN", "config-versions", M{"grant": M{"username": "ADMIN", "role": "ADMIN", "enabled": false}, "reason": "remove admin"}, "", 200)
	c.call("REVIEWER", "config-versions/3/approve", M{"reason": "check last admin", "version": 3}, "", 409)
	count(t, d, "role_grant where role='ADMIN'", 1)
	// Simulate an outage longer than the future window and restore missing calendar coverage.
	cfg := config.Rule{Timezone: "Asia/Shanghai", Start: day, Arrival: "18:00", Deadline: "01:30", Owner: "operator", Mapping: "trade-csv/v1", Calendar: map[string]string{day: "OPEN"}}
	for i := 0; i < 115; i++ {
		cfg.Calendar[now.AddDate(0, 0, i).Format(time.DateOnly)] = "CLOSED"
	}
	for _, i := range []int{10, 59, 93} {
		cfg.Calendar[now.AddDate(0, 0, i).Format(time.DateOnly)] = "OPEN"
	}
	c.call("ADMIN", "config-versions", M{"config": cfg, "reason": "approved dates"}, "", 200)
	c.call("REVIEWER", "config-versions/4/approve", M{"reason": "verified", "version": 3}, "", 200)
	for range 2 {
		must(t, schedule.Scan(ctx, d, scope, now.AddDate(0, 0, 100)))
	}
	count(t, d, "expected_delivery", 8)
	count(t, d, "alert where code='MISSING' and closed_at is null", 6)
	count(t, d, "alert where code='MISSING_CALENDAR' and closed_at is null", 0)
	count(t, d, "scan_cursor where watermark='"+now.AddDate(0, 0, 107).Format(time.DateOnly)+"'", 1)
	observe(t, d, "A06", nil)
	// Only a failed, expired and unreferenced attempt beyond retention may be reclaimed.
	expiredWork := d.C.Root + "/work/attempt-1"
	live := d.C.Root + "/work/attempt-2"
	must(t, os.Mkdir(expiredWork, 0700))
	must(t, os.Mkdir(live, 0700))
	_, e = d.Exec(ctx, "update attempt set finished_at=now()-interval '2 days',lease_until=now()-interval '2 days' where id in (1,2)")
	must(t, e)
	must(t, app.Cleanup(ctx, d, false))
	_, e = os.Stat(expiredWork)
	must(t, e)
	if os.Getenv("RECON_TEST_SOCKET") != "" {
		testEvidenceHolds(t, d, expiredWork)
	}
	must(t, app.Cleanup(ctx, d, true))
	_, e = os.Stat(live)
	must(t, e)
	if _, e = os.Stat(expiredWork); !os.IsNotExist(e) {
		t.Fatal("stale scratch")
	}

}
