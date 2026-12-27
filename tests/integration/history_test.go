package integration

import (
	"os"
	"regexp"
	"strconv"
	"strings"
	"testing"
	"time"

	"recon/db"
	"recon/internal/config"
	"recon/internal/store/pg"
)

// Exercise a pre-counter database on a private PostgreSQL 16 server. Include
// a stale lease, repeat appearances, a closed case and an unapproved result.
func TestLegacyCaseHistory(t *testing.T) {
	sock := os.Getenv("RECON_TEST_SOCKET")
	if sock == "" {
		t.Skip("needs an isolated PostgreSQL server")
	}
	if !regexp.MustCompile(`^/tmp/recon-pg\.[[:alnum:]]{8}$`).MatchString(sock) {
		t.Fatal("unknown test socket")
	}
	rows := 256
	if os.Getenv("RECON_HISTORY_ROWS") == "1500000" {
		rows = 1500000
	}
	ctx := t.Context()
	d, err := pg.Open(ctx, config.Runtime{Instance: "history", Boot: "new", Pool: 1,
		DSN: "host=" + sock + " dbname=recon_history_test user=recon_owner sslmode=disable"})
	must(t, err)
	defer d.Close()
	exec := func(query string, args ...any) { t.Helper(); _, err := d.Exec(ctx, query, args...); must(t, err) }
	exec("create table schema_migration(version int primary key,checksum text not null)")
	files, err := db.SQL.ReadDir("migrations")
	must(t, err)
	for i, file := range files[:12] {
		data, err := db.SQL.ReadFile("migrations/" + file.Name())
		must(t, err)
		exec(string(data))
		exec("insert into schema_migration values($1,$2)", i+1, pg.Hash(string(data)))
	}
	fixture, err := os.ReadFile("legacy_cases.sql")
	must(t, err)
	exec("insert into recovery_point(point_key,created_at) values('recon_20261202T000000Z','2026-12-02T00:06:00Z')")
	exec("set statement_timeout='15min'")
	start := time.Now()
	exec(strings.ReplaceAll(string(fixture), "NROWS", strconv.Itoa(rows)))
	t.Logf("schema 012, %d published identities, load %s", rows+1, time.Since(start))
	exec("set statement_timeout='30s'")
	start = time.Now()
	must(t, d.Migrate(ctx, false))
	t.Logf("migration to %03d in %s", len(files), time.Since(start))
	must(t, d.Migrate(ctx, false))
	must(t, d.Ready(ctx))
	var timeout, additions string
	must(t, d.QueryRow(ctx, "show statement_timeout").Scan(&timeout))
	if timeout != "30s" {
		t.Fatalf("session timeout changed to %s", timeout)
	}
	must(t, d.QueryRow(ctx, "select string_agg(new_cases::text,',' order by id) from attempt").Scan(&additions))
	if additions != "2,"+strconv.Itoa(rows)+",1,1" {
		t.Fatal("incorrect first appearances", additions)
	}
	count(t, d, "day_control where current_report_id=2 and published_cases="+strconv.Itoa(rows+1)+" and closed_cases=1", 1)
	count(t, d, "case_work where id=1 and state='CLOSED'", 1)
	count(t, d, "case_work where id=2 and state='DISAPPEARED'", 1)
	count(t, d, "case_work where id="+strconv.Itoa(rows+1)+" and state='OPEN'", 1)
	count(t, d, "case_work where id="+strconv.Itoa(rows+2), 0)
	count(t, d, "audit_event where request_id='history'", 1)
	count(t, d, "report where state='CURRENT'", 1)
	count(t, d, "case_occurrence", rows+6)
	count(t, d, `recovery_point where point_key='recon_20261202T000000Z' and created_at='2026-12-02T00:06:00Z'
        and instance_id is null and release_version is null and marker_at is null`, 1)
	t.Log("Pre-016 backup registration preserved, unknown WAL marker left unknown")
	count(t, d, "download_attempt", 3)
	count(t, d, "pending_download where outcome='LEGACY' and delivery_id in (2,3,5)", 3)
	count(t, d, "download_attempt where request_id is null and boot_id is null and terminal_event_id is null", 3)
	count(t, d, "delivery_event", 17)
	count(t, d, "receipt", 2)
	t.Log("Pre-017 downloads preserved. 5 deliveries, 17 events, 2 receipts. Unpaired start, unknown and post-ack unknown await review.")
	t.Log("history preserved, first appearances", additions, "closed 1, unapproved invisible, repeat migration OK")
}
