package integration

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"recon/db"
	"recon/internal/app"
	"recon/internal/auth"
	"recon/internal/config"
	"recon/internal/httpapi"
	"recon/internal/ingest"
	"recon/internal/reconcile"
	"recon/internal/schedule"
	"recon/internal/store/pg"
)

// TestShadowChain exercises the real approval and query path in a throwaway
// database. None of the generated files can serve as business evidence.
func TestShadowChain(t *testing.T) {
	sock := os.Getenv("RECON_TEST_SOCKET")
	if sock == "" {
		t.Skip("requires private PostgreSQL service")
	}
	if !strings.HasPrefix(sock, "/tmp/recon-pg.") || filepath.Clean(sock) != sock || strings.ContainsAny(sock, " '") {
		t.Fatal("unknown test socket")
	}
	ctx := t.Context()
	cfg := config.Runtime{Instance: "shadow-test", Root: t.TempDir(), Version: "shadow-test-build", Boot: "test-boot", Pool: 6, Chunk: 1 << 20, Disk: 64 << 20, DSN: "host=" + sock + " dbname=recon_shadow_test user=recon_owner sslmode=disable"}
	for _, v := range []string{"archive", "inbox", "uploads", "work", "reports"} {
		p := filepath.Join(cfg.Root, v)
		must(t, os.Mkdir(p, 0700))
		must(t, os.WriteFile(filepath.Join(p, ".recon-instance"), []byte(cfg.Instance), 0444))
	}
	t.Cleanup(func() {
		for _, v := range []string{"archive", "reports"} {
			_ = filepath.WalkDir(filepath.Join(cfg.Root, v), func(p string, d os.DirEntry, e error) error {
				if e == nil && d.IsDir() {
					return os.Chmod(p, 0700)
				}
				return e
			})
		}
	})
	owner, err := pg.Open(ctx, cfg)
	must(t, err)
	defer owner.Close()
	must(t, owner.Migrate(ctx, true))
	seed := auth.Seed{Scope: scope, Mode: "SHADOW"}
	for _, role := range []string{"ADMIN", "REVIEWER", "SOURCE_A", "SOURCE_B", "OPS"} {
		seed.Users = append(seed.Users, auth.User{Username: role, Person: role, Password: pg.Token(), Roles: []string{role}})
	}
	must(t, auth.Bootstrap(ctx, owner, []byte(pg.JSON(seed))))
	if _, err := owner.Exec(ctx, "insert into role_grant values ('SOURCE_A','TEST01','RECIPIENT')"); err == nil {
		t.Fatal("database accepted a recipient in a shadow scope")
	}
	openOnlyShadow := func() {
		t.Helper()
		count(t, owner, "scope where enabled and mode<>'SHADOW'", 0)
		var state string
		must(t, owner.QueryRow(ctx, db.ActivationSQL).Scan(&state))
		_, err := owner.ControlGate(ctx, "open", state, time.Now().Add(time.Minute).Unix())
		must(t, err)
	}
	openOnlyShadow()
	cfg.DSN = strings.Replace(cfg.DSN, "user=recon_owner", "user=recon_app", 1)
	d, err := pg.Open(ctx, cfg)
	must(t, err)
	defer d.Close()
	api := client{t, httpapi.New(d), map[string]string{}}
	for _, u := range seed.Users {
		response := api.call("", "sessions", M{"username": u.Username, "password": u.Password}, "", 200)
		api.tokens[u.Username] = response["token"].(string)
	}
	api.call("ADMIN", "config-versions", M{"grant": M{"username": "SOURCE_A", "role": "RECIPIENT", "enabled": true}, "reason": "must reject"}, "", 422)
	start := time.Date(2024, 1, 4, 0, 0, 0, 0, time.UTC)
	rule := config.Rule{Timezone: "Asia/Shanghai", Start: start.Format(time.DateOnly), Arrival: "18:00", Deadline: "21:00", Owner: "shadow_ops", Mapping: "trade-csv/v1", Retention: 30, Calendar: map[string]string{}}
	var days []string
	for i := 0; i < 15; i++ {
		date := start.AddDate(0, 0, i).Format(time.DateOnly)
		rule.Calendar[date] = "CLOSED"
		if i < 7 && i != 2 && i != 3 {
			rule.Calendar[date] = "OPEN"
			days = append(days, date)
		}
	}
	rule.Calendar[days[3]] = "11:00"
	api.call("ADMIN", "config-versions", M{"config": rule, "reason": "shadow calendar"}, "", 200)
	api.call("REVIEWER", "config-versions/1/approve", M{"version": 1, "reason": "fixture approved"}, "", 200)
	for _, date := range days {
		for _, side := range []string{"A", "B"} {
			base := "../fixtures/offset/" + side + "/"
			trades, err := os.ReadFile(base + "trades-001.csv")
			must(t, err)
			manifest, err := os.ReadFile(base + "manifest.json")
			must(t, err)
			updated := bytes.ReplaceAll(trades, []byte(day), []byte(date))
			manifest = bytes.ReplaceAll(manifest, []byte(day), []byte(date))
			digest := func(data []byte) []byte { return []byte(fmt.Sprintf("%x", sha256.Sum256(data))) }
			manifest = bytes.Replace(manifest, digest(trades), digest(updated), 1)
			path := "uploads?scope_id=" + scope + "&business_date=" + date + "&source=" + side + "&source_version=1&name="
			api.call("SOURCE_"+side, path+"trades-001.csv", updated, "", 200)
			api.call("SOURCE_"+side, path+"manifest.json", manifest, "", 200)
		}
	}
	must(t, schedule.Scan(ctx, d, scope, start.AddDate(0, 0, 7)))
	count(t, d, "expected_delivery", 10)
	for range days {
		must(t, app.Work(ctx, d))
	}
	count(t, d, "candidate where summary->>'result'='DIFF'", 5)
	count(t, d, "stage_diff", 10)
	m := api.call("REVIEWER", "candidates/1", nil, "", 200)
	approval := M{"reason": "test shadow approval"}
	for _, k := range []string{"snapshot_id", "digest", "version", "expected_current_report_id"} {
		approval[k] = m[k]
	}
	api.call("REVIEWER", "candidates/1/approve", approval, "", 200)
	count(t, d, "report", 1)
	for _, table := range []string{"outbox", "delivery", "receipt"} {
		count(t, d, table, 0)
	}
	// Compare the actual double-approved target against the synthetic five-day
	// ledger under an administrative freeze. Never run it or grant any recipient.
	_, err = owner.ControlGate(ctx, "freeze", "", 0)
	must(t, err)
	target := auth.Seed{Scope: "NO_LIVE_SCOPE", Mode: "PRODUCTION"}
	for _, role := range []string{"ADMIN", "REVIEWER"} {
		u := "QA_" + role
		target.Users = append(target.Users, auth.User{Username: u, Person: u, Password: pg.Token(), Roles: []string{role}})
	}
	must(t, auth.Bootstrap(ctx, owner, []byte(pg.JSON(target))))
	for _, u := range target.Users {
		login := api.call("", "sessions", M{"username": u.Username, "password": u.Password}, "", 200)
		api.tokens[u.Username] = login["token"].(string)
	}
	setTarget := func(confirmed bool) {
		t.Helper()
		live := rule
		live.Confirmed = confirmed
		payload := []byte(pg.JSON(M{"scope_id": target.Scope, "config": live, "reason": "isolated policy binding test"}))
		change := api.call("QA_ADMIN", "config-versions", payload, "", 200)
		approval := []byte(pg.JSON(M{"scope_id": target.Scope, "version": change["version"], "reason": "frozen test comparison"}))
		api.call("QA_REVIEWER", fmt.Sprintf("config-versions/%v/approve", change["id"]), approval, "", 200)
		count(t, owner, "system_gate where frozen", 1)
	}
	setTarget(true)
	count(t, owner, "scope where enabled and mode='PRODUCTION'", 1)
	cmd := exec.CommandContext(ctx, "python3", "-B", "shadow_check.py", cfg.Root, sock)
	raw, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("isolated shadow verification failed: %v\n%s", err, raw)
	}
	t.Logf("%s", raw)
	setTarget(false)
	openOnlyShadow()
	var observations M
	must(t, owner.QueryRow(ctx, `select json_build_object(
      'synthetic',true,'valid_days',count(distinct b.business_date),'first_day',min(b.business_date),'last_day',max(b.business_date),
      'differences',(select count(*) from stage_diff),'shadow_reports',(select count(*) from report),
      'dispatched',(select count(*) from outbox),'receipts',(select count(*) from receipt))
      from candidate c join batch b on b.id=c.batch_id join scope s on b.scope_id=s.id where s.mode='SHADOW'`).Scan(&observations))
	observations["reviewed_mapping"] = true

	// An existing signature is not evidence for an input which has been
	// corrected in the meantime, even before the next scheduled enqueue.
	first := m["business_date"].(string)
	other := days[0]
	if other == first {
		other = days[1]
	}
	dir := "../fixtures/offset/A/"
	csv, err := os.ReadFile(dir + "trades-001.csv")
	must(t, err)
	csv = bytes.ReplaceAll(csv, []byte(day), []byte(other))
	csv = bytes.Replace(csv, []byte("10000"), []byte("-10000"), 1)
	raw, err = os.ReadFile(dir + "manifest.json")
	must(t, err)
	var replacement reconcile.Manifest
	must(t, json.Unmarshal(raw, &replacement))
	replacement.SourceVersion, replacement.CorrectsVersion, replacement.BusinessDate = 2, 1, other
	replacement.Parts[0].Bytes = int64(len(csv))
	replacement.Parts[0].SHA256 = pg.Hash(string(csv))
	prefix := "uploads?scope_id=" + scope + "&business_date=" + other + "&source=A&source_version=2&name="
	eligible := func(stage string, excluded ...string) int {
		t.Helper()
		query := exec.CommandContext(ctx, "psql", "-XAtq", "-h", sock, "-U", "recon_owner", "-d", "recon_shadow_test", "-v", "ON_ERROR_STOP=1", "-v", "shadow_scope=TEST01", "-v", "target_scope=NO_LIVE_SCOPE", "-f", "../../db/shadow.sql")
		payload, err := query.Output()
		must(t, err)
		var result struct{ Candidates []struct{ Date string } }
		must(t, json.Unmarshal(payload, &result))
		want := make(map[string]bool)
		for _, date := range days {
			want[date] = true
		}
		for _, date := range excluded {
			delete(want, date)
		}
		for _, item := range result.Candidates {
			if !want[item.Date] {
				t.Fatalf("%s: stale or duplicate shadow candidate %s", stage, item.Date)
			}
			delete(want, item.Date)
		}
		if len(want) != 0 {
			t.Fatalf("%s: unrelated days dropped %v", stage, want)
		}
		t.Logf("%s: %d eligible shadow days", stage, len(result.Candidates))
		return len(result.Candidates)
	}
	eligible("verified")
	api.call("SOURCE_A", prefix+"trades-001.csv", csv, "", 200)
	count(t, d, "pending_input where source_version=2 and state='WAITING_MANIFEST'", 1)
	eligible("correction part before manifest", other)
	api.call("SOURCE_A", prefix+"manifest.json", []byte(pg.JSON(replacement)), "", 200)
	count(t, d, "pending_input where source_version=2 and state='PENDING_SCAN'", 1)
	eligible("complete correction before scan", other)
	must(t, ingest.Scan(ctx, d, scope))
	count(t, d, "input_manifest where source_version=2 and state='QUARANTINED'", 1)
	eligible("quarantined correction", other)
	api.call("OPS", "reports/1/withdrawals", M{"reason": "withdraw shadow evidence", "version": 1}, "", 200)
	api.call("REVIEWER", "withdrawals/1/approve", M{"reason": "superseded evidence", "version": 1}, "", 200)
	count(t, d, "report where state='WITHDRAWN'", 1)
	observations["eligible_after_invalidation"] = eligible("withdrawal and correction", other, first)
	t.Log("withdrawal and newly quarantined source invalidated two earlier shadow days")
	t.Logf("OBSERVED A24 %s", pg.JSON(observations))
}
