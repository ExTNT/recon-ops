package integration

import (
	"errors"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"recon/db"
	"recon/internal/auth"
	"recon/internal/config"
	"recon/internal/httpapi"
	"recon/internal/store/pg"
)

// Verify the race against a real independent PostgreSQL server. A table lock
// holds the HTTP approval halfway through, without modifying application code.
func TestActivationGuard(t *testing.T) {
	sock := os.Getenv("RECON_TEST_SOCKET")
	if sock == "" {
		t.Skip("make test-db requires multiple PostgreSQL clients")
	}
	if !strings.HasPrefix(sock, "/tmp/recon-pg.") || filepath.Clean(sock) != sock || strings.ContainsAny(sock, " '") {
		t.Fatal("unknown test socket")
	}
	ctx := t.Context()
	cfg := config.Runtime{Instance: "gate-test", Version: "gate-build", Pool: 6, Boot: "boot-test", Root: t.TempDir(), DSN: "host=" + sock + " dbname=recon_gate_test user=recon_owner sslmode=disable"}
	owner, err := pg.Open(ctx, cfg)
	must(t, err)
	defer owner.Close()
	must(t, owner.Migrate(ctx, true))
	fingerprint := func() string {
		var digest string
		must(t, owner.QueryRow(ctx, db.ActivationSQL).Scan(&digest))
		return digest
	}
	seed := auth.Seed{Scope: scope, Mode: "PRODUCTION"}
	for _, role := range []string{"ADMIN", "REVIEWER"} {
		seed.Users = append(seed.Users, auth.User{Username: role, Person: role, Password: pg.Token(), Roles: []string{role}})
	}
	must(t, auth.Bootstrap(ctx, owner, []byte(pg.JSON(seed))))
	cfg.DSN = strings.Replace(cfg.DSN, "user=recon_owner", "user=recon_app", 1)
	app, err := pg.Open(ctx, cfg)
	must(t, err)
	defer app.Close()
	api := client{t, httpapi.New(app), map[string]string{}}
	for _, u := range seed.Users {
		m := api.call("", "sessions", M{"username": u.Username, "password": u.Password}, "", 200)
		api.tokens[u.Username] = m["token"].(string)
	}
	rule := config.Rule{Timezone: "Asia/Shanghai", Start: day, Arrival: "18:00", Deadline: "22:00", Owner: "ops", Confirmed: true, Retention: 1, Mapping: "trade-csv/v1", Calendar: map[string]string{day: "OPEN"}}
	api.call("ADMIN", "config-versions", M{"config": rule, "reason": "isolated approval race"}, "", 200)
	if _, err := owner.ControlGate(ctx, "open", "", time.Now().Add(time.Minute).Unix()); !errors.Is(err, pg.Invalid) {
		t.Fatal("missing reviewed state accepted")
	}
	_, err = owner.ControlGate(ctx, "open", fingerprint(), time.Now().Add(time.Minute).Unix())
	must(t, err)
	// A new production scope cannot be activated while another scope is live.
	m := api.call("REVIEWER", "config-versions/1/approve", M{"version": 1, "reason": "before freeze"}, "", 409)
	if m["code"] != "FROZEN" {
		t.Fatal(m["code"])
	}
	count(t, owner, "scope where enabled", 0)
	_, err = owner.ControlGate(ctx, "freeze", "", 0)
	must(t, err)
	checked := fingerprint()
	hold, err := owner.Begin(ctx)
	must(t, err)
	defer hold.Rollback(ctx)
	_, err = hold.Exec(ctx, "LOCK TABLE rule_version IN SHARE MODE")
	must(t, err)
	waitOn := func(blocker int) int {
		t.Helper()
		end := time.Now().Add(3 * time.Second)
		for time.Now().Before(end) {
			var waiter int
			must(t, owner.QueryRow(ctx, "select coalesce(max(pid),0) from pg_stat_activity where datname=current_database() and $1=any(pg_blocking_pids(pid))", blocker).Scan(&waiter))
			if waiter > 0 {
				return waiter
			}
			time.Sleep(20 * time.Millisecond)
		}
		t.Fatal("expected PostgreSQL lock waiter missing")
		return 0
	}
	post := httptest.NewRequest("POST", "/v1/config-versions/1/approve", strings.NewReader(pg.JSON(M{"scope_id": scope, "version": 1, "reason": "review while frozen"})))
	post.Header.Set("Authorization", "Bearer "+api.tokens["REVIEWER"])
	post.Header.Set("Idempotency-Key", pg.Token())
	post.Header.Set("X-Request-ID", pg.Token())
	decision := make(chan int, 1)
	go func() { w := httptest.NewRecorder(); api.h.ServeHTTP(w, post); decision <- w.Code }()
	approvalPID := waitOn(int(hold.Conn().PgConn().PID()))
	gate := make(chan error, 1)
	go func() { _, e := owner.ControlGate(ctx, "open", checked, time.Now().Add(time.Minute).Unix()); gate <- e }()
	waitOn(approvalPID)
	must(t, hold.Commit(ctx))
	if code := <-decision; code != 200 {
		t.Fatalf("review HTTP %d", code)
	}
	if e := <-gate; !errors.Is(e, pg.Conflict) {
		t.Fatalf("stale activation: %v", e)
	}
	count(t, owner, "system_gate where frozen", 1)
	count(t, owner, "scope where enabled and version=2", 1)
	if view := api.call("REVIEWER", "dashboard", nil, "", 200); view["enabled"] != true || view["gate_frozen"] != true {
		t.Fatal("approved scope must still display maintenance freeze")
	}
	if checked == fingerprint() {
		t.Fatal("approval not bound to activation")
	}
	// Queue a valid approval before the deadline and unblock it only
	// after expiry. A now() check would erroneously pass in this case.
	checked = fingerprint()
	if _, err := owner.ControlGate(ctx, "open", checked, 0); !errors.Is(err, pg.Invalid) {
		t.Fatal("gate accepted a missing deadline")
	}
	late, err := owner.Begin(ctx)
	must(t, err)
	defer late.Rollback(ctx)
	_, err = late.Exec(ctx, "select 1 from system_gate for update")
	must(t, err)
	var expiry int64
	must(t, late.QueryRow(ctx, "select floor(extract(epoch from clock_timestamp()))::bigint+2").Scan(&expiry))
	go func() { _, e := owner.ControlGate(ctx, "open", checked, expiry); gate <- e }()
	waitOn(int(late.Conn().PgConn().PID()))
	_, err = late.Exec(ctx, `select pg_sleep(greatest(0, $1::bigint - extract(epoch from clock_timestamp()) + 0.05))`, expiry)
	must(t, err)
	must(t, late.Commit(ctx))
	if e := <-gate; !errors.Is(e, pg.Frozen) {
		t.Fatalf("late activation should stay frozen, got %v", e)
	}
	count(t, owner, "system_gate where frozen", 1)
	count(t, owner, "audit_event where action='GATE_open'", 1)
	t.Log("gate waiting on another transaction missed the approval window and was refused without writes")
	_, err = owner.ControlGate(ctx, "open", fingerprint(), time.Now().Add(time.Minute).Unix())
	must(t, err)
	count(t, owner, "system_gate where not frozen", 1)
	count(t, owner, "audit_event where action='GATE_open' and detail ? 'reviewed_state' and detail ? 'open_before_epoch'", 2)
	t.Log("disabled production scope could not be enabled while open, reviewed approval won the race, stale activation left gate frozen, rechecked activation succeeded")
}
