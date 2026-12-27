package integration

import (
	"errors"
	"os"
	"regexp"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"recon/db"
	"recon/internal/cases"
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
	count(t, d, "alert_event where event_type='OPEN' and legacy and occurred_at is not null", 3)
	count(t, d, "alert_event where event_type='ACKNOWLEDGED' and legacy and actor='old_operator' and occurred_at is null", 2)
	count(t, d, "alert_event where event_type='CLOSED' and legacy and occurred_at is not null", 1)
	count(t, d, "alert_event", 6)
	count(t, d, "alert_queue where reviewable", 0)
	t.Log("Pre-019 alerts preserved: three original opens, two claims without a known timestamp, one known closure, no invented recovery or reminder.")
	t.Log("history preserved, first appearances", additions, "closed 1, unapproved invisible, repeat migration OK")
	count(t, d, `case_event where actor='old_reviewer' and action='ASSIGN' and reason='old decision'
        and report_id is null and revision is null and row_version is null
        and previous_state is null and result_state is null and previous_assignee is null
        and assignee is null and submitter is null and previous_submitter is null`, 1)
	exec(`insert into principal(username,person,hash,enabled,provision_mode)
        select name,name,'login-disabled-in-test',name<>'off_duty','TEST'
        from unnest(array['handler_one','handler_two','off_duty','review_lead']) name`)
	exec(`insert into role_grant(username,scope_id,role)
        select username,'TEST01',case when username='review_lead' then 'REVIEWER' else 'HANDLER' end from principal`)
	exec(`insert into principal(username,person,hash,provision_mode)
        values('alias_two','HANDLER_TWO','login-disabled-in-test','TEST')`)
	exec(`insert into role_grant(username,scope_id,role)
        values('handler_two','TEST01','REVIEWER'),('alias_two','TEST01','REVIEWER')`)
	exec("set role recon_app")
	var version int64
	must(t, d.QueryRow(ctx, "select version from case_work where id=2").Scan(&version))
	event := func(actor, action, target string) error {
		t.Helper()
		return d.Tx(ctx, func(tx pgx.Tx) error {
			_, err := cases.Event(ctx, tx, scope, actor, 2, version, action, target, "review history")
			return err
		})
	}
	step := func(actor, action, target string) {
		t.Helper()
		must(t, event(actor, action, target))
		version++
	}
	step("review_lead", "RETURN", "")
	count(t, d, `case_event where action='RETURN' and previous_state='DISAPPEARED'
		and result_state='OPEN' and report_id=2 and revision=2 and assignee is null`, 1)
	if err := event("review_lead", "ASSIGN", "off_duty"); !errors.Is(err, pg.Forbidden) {
		t.Fatalf("disabled handler could receive a case: %v", err)
	}
	step("review_lead", "ASSIGN", "handler_one")
	step("review_lead", "ASSIGN", "handler_two")
	count(t, d, `case_event where action='ASSIGN' and previous_assignee='handler_one' and assignee='handler_two'
		and previous_state='ASSIGNED' and result_state='ASSIGNED' and actor='review_lead' and revision=2`, 1)
	if err := event("handler_one", "SUBMIT", ""); !errors.Is(err, pg.Forbidden) {
		t.Fatalf("former owner could submit: %v", err)
	}
	step("handler_two", "SUBMIT", "")
	for _, reviewer := range []string{"handler_two", "alias_two"} {
		for _, action := range []string{"RETURN", "CLOSE"} {
			if err := event(reviewer, action, ""); !errors.Is(err, pg.Forbidden) {
				t.Fatalf("submission reviewed by same person: %v", err)
			}
		}
	}
	step("review_lead", "RETURN", "")
	step("review_lead", "ASSIGN", "handler_one")
	step("handler_one", "SUBMIT", "")
	step("review_lead", "CLOSE", "")
	count(t, d, `case_event where action='SUBMIT' and previous_submitter='handler_two'
		and submitter='handler_one' and assignee=actor and actor=submitter`, 1)
	count(t, d, `case_event where actor='review_lead' and action='CLOSE' and previous_state='SUBMITTED'
		and result_state='CLOSED' and submitter='handler_one'`, 1)
	reject := func(q string) {
		t.Helper()
		_, err := d.Exec(ctx, q)
		var pe *pgconn.PgError
		if !errors.As(err, &pe) || pe.Code != "23514" {
			t.Fatalf("unpaired write not blocked by transition check: %v", err)
		}
	}
	reject("update recon_case set version=version+1 where id=2")
	reject(`insert into case_event(case_id,actor,action,reason,version,assignee,submitter,result_state)
		select id,'review_lead','COMMENT','orphan',version,assignee,submitter,state from case_work where id=2`)
	count(t, d, "case_event", 9)
	count(t, d, "case_event where case_id=2 and report_id=2 and revision=2 and row_version is not null", 8)
	t.Log("Pre-018 dispatcher preserved, unknown target left unknown. R2 disappearance, reassignment, returns, two submissions and independent review retained. Same-person decisions, disabled assignee and unpaired writes rejected.")
}
