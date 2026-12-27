package integration

import (
	"bytes"
	"crypto/sha256"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"recon/internal/app"
	"recon/internal/auth"
	"recon/internal/config"
	"recon/internal/httpapi"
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
	for _, role := range []string{"ADMIN", "REVIEWER", "SOURCE_A", "SOURCE_B"} {
		seed.Users = append(seed.Users, auth.User{Username: role, Person: role, Password: pg.Token(), Roles: []string{role}})
	}
	must(t, auth.Bootstrap(ctx, owner, []byte(pg.JSON(seed))))
	if _, err := owner.Exec(ctx, "insert into role_grant values ('SOURCE_A','TEST01','RECIPIENT')"); err == nil {
		t.Fatal("database accepted a recipient in a shadow scope")
	}
	_, err = owner.Exec(ctx, "update system_gate set frozen=false")
	must(t, err)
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
	cmd := exec.CommandContext(ctx, "python3", "-B", "shadow_check.py", cfg.Root, sock)
	raw, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("isolated shadow verification failed: %v\n%s", err, raw)
	}
	t.Logf("%s", raw)
}
