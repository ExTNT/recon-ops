package integration

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"recon/db"
	"recon/internal/app"
	"recon/internal/auth"
	"recon/internal/config"
	"recon/internal/httpapi"
	"recon/internal/schedule"
	"recon/internal/store/pg"
)

func calendarFixture(t *testing.T, database string) (*pg.DB, client, time.Time, *config.Rule, func(string)) {
	t.Helper()
	switch database {
	case "recon_takeover_test", "recon_pause_test":
	case "recon_binding_approve_test", "recon_binding_dispatch_test", "recon_binding_download_test", "recon_crash_test":
	case "recon_calendar_test", "recon_versions_test", "recon_points_test", "recon_alert_test", "recon_forecast_test", "recon_progress_test", "recon_trace_test", "recon_controls_test", "recon_control_legacy_test":
	default:
		t.Fatal("private test DB required")
	}
	sock := os.Getenv("RECON_TEST_SOCKET")
	if sock == "" {
		t.Skip("make test-calendar-revision")
	}
	if !strings.HasPrefix(sock, "/tmp/recon-pg.") || filepath.Clean(sock) != sock || strings.ContainsAny(sock, " '") {
		t.Fatal("unknown test socket")
	}
	ctx := t.Context()
	cfg := config.Runtime{Instance: "calendar-test", Version: "calendar-build", Pool: 6, Boot: "boot-test", Root: t.TempDir(),
		Chunk: 1 << 20, Disk: 64 << 20, DSN: "host=" + sock + " dbname=" + database + " user=recon_owner sslmode=disable"}
	for _, name := range []string{"archive", "inbox", "uploads", "reports", "work"} {
		volume := filepath.Join(cfg.Root, name)
		must(t, os.Mkdir(volume, 0700))
		must(t, os.WriteFile(filepath.Join(volume, ".recon-instance"), []byte(cfg.Instance), 0444))
	}
	// Sealed report directories are read-only, even to the worker.
	t.Cleanup(func() {
		must(t, filepath.WalkDir(filepath.Join(cfg.Root, "reports"), func(path string, entry os.DirEntry, err error) error {
			if err == nil && entry.IsDir() {
				return os.Chmod(path, 0700)
			}
			return err
		}))
	})
	if database == "recon_points_test" {
		cfg.Version = "1.0.0-point-test"
	}
	owner, e := pg.Open(ctx, cfg)
	must(t, e)
	defer owner.Close()
	must(t, owner.Migrate(ctx, true))
	seed := auth.Seed{Scope: scope, Mode: "TEST"}
	roles := []string{"ADMIN", "REVIEWER", "OPS"}
	if database == "recon_controls_test" {
		roles = append(roles, "AUDITOR", "RECIPIENT", "HANDLER")
	}
	if strings.HasPrefix(database, "recon_binding_") || database == "recon_crash_test" || database == "recon_pause_test" {
		roles = append(roles, "RECIPIENT")
	}
	if database == "recon_points_test" || database == "recon_progress_test" {
		roles = append(roles, "SOURCE_B")
	}
	if database == "recon_alert_test" {
		roles = append(roles, "AUDITOR")
		seed.Users = append(seed.Users, auth.User{Username: "SHIFT_TWO", Person: "shift_two", Password: pg.Token(), Roles: []string{"OPS"}})
		seed.Users = append(seed.Users, auth.User{Username: "OPS_ALIAS", Person: "ops", Password: pg.Token(), Roles: []string{"REVIEWER"}})
	}
	for _, role := range roles {
		seed.Users = append(seed.Users, auth.User{Username: role, Person: role, Password: pg.Token(), Roles: []string{role}})
	}
	must(t, auth.Bootstrap(ctx, owner, []byte(pg.JSON(seed))))
	var digest string
	must(t, owner.QueryRow(ctx, db.ActivationSQL).Scan(&digest))
	_, e = owner.ControlGate(ctx, "open", digest, time.Now().Add(time.Minute).Unix())
	must(t, e)
	cfg.DSN = strings.Replace(cfg.DSN, "user=recon_owner", "user=recon_app", 1)
	d, e := pg.Open(ctx, cfg)
	must(t, e)
	t.Cleanup(d.Close)
	api := client{t, httpapi.New(d), map[string]string{}}
	for _, u := range seed.Users {
		m := api.call("", "sessions", M{"username": u.Username, "password": u.Password}, "", 200)
		api.tokens[u.Username] = m["token"].(string)
	}
	now := time.Date(2026, 12, 18, 15, 0, 0, 0, time.UTC)
	rule := config.Rule{Timezone: "Asia/Shanghai", Start: day, Arrival: "18:00", Deadline: "22:00", Owner: "ops",
		Mapping: "trade-csv/v1", Calendar: map[string]string{day: "OPEN"}}
	for n := 1; n <= 7; n++ {
		rule.Calendar[now.AddDate(0, 0, n).Format(time.DateOnly)] = "CLOSED"
	}
	approve := func(status string) {
		t.Helper()
		rule.Calendar[day] = status
		m := api.call("ADMIN", "config-versions", M{"config": rule, "reason": "calendar review"}, "", 200)
		api.call("REVIEWER", fmt.Sprintf("config-versions/%v/approve", m["id"]), M{"version": m["version"], "reason": "independent review"}, "", 200)
	}
	return d, api, now, &rule, approve
}

// Reopening a previously closed date must preserve the first validated side.
// This runs independently of the main workflow and uses the application role.
func TestCalendarRevision(t *testing.T) {
	ctx := t.Context()
	d, api, now, rule, approve := calendarFixture(t, "recon_calendar_test")
	scan := func() { t.Helper(); must(t, schedule.Scan(ctx, d, scope, now)) }
	approve("OPEN")
	place(t, d, "A")
	scan()
	count(t, d, "input_manifest where source='A' and state='VALIDATED'", 1)
	count(t, d, "alert where code='MISSING' and closed_at is null", 1)
	approve("CLOSED")
	scan()
	count(t, d, "expected_delivery where retired", 2)
	count(t, d, "alert where code='MISSING' and closed_at is null", 0)
	place(t, d, "B")
	scan()
	count(t, d, "input_manifest", 1)
	count(t, d, "batch", 0)
	rule.Deadline = "01:30"
	approve("20:00")
	scan()
	count(t, d, "expected_delivery where not retired and state='VALIDATED' and rule_id=3", 2)
	count(t, d, "input_manifest", 2)
	count(t, d, "batch where revision=1 and deadline='2026-12-18 17:30:00+00'", 1)
	count(t, d, "input_snapshot where rule_id=3", 1)
	must(t, app.Work(ctx, d))
	for _, invalid := range []string{"20261218", "", "2026-12-18T00:00:00Z", "0000-01-01", "2026-02-29"} {
		api.call("OPS", "replay-previews", M{"mode": "CORRECTION", "business_date": invalid}, "", 400)
	}
	count(t, d, "replay_preview", 0)
	approve("CLOSED")
	scan()
	count(t, d, "expected_delivery where not retired and state='VALIDATED' and rule_id=3", 2)
	count(t, d, "batch where revision=1 and state='REVIEW_PENDING'", 1)
	count(t, d, "candidate where summary->>'different'='2' and summary->>'conserved'='true'", 1)
	count(t, d, "snapshot_file", 2)
	t.Log("arrived A retained across closure, B only consumed after reopening, one candidate at revised overnight deadline, prior snapshot unchanged")
}
