package integration

import (
	"fmt"
	"os"
	"testing"

	"recon/internal/delivery"
	"recon/internal/schedule"
)

func TestBusinessAlerts(t *testing.T) {
	ctx := t.Context()
	d, c, now, _, approve := calendarFixture(t, "recon_alert_test")
	approve("OPEN")
	scan := func() { t.Helper(); must(t, schedule.Scan(ctx, d, scope, now)) }
	scan()
	scan()
	get := func(path string) M { t.Helper(); return c.call("AUDITOR", path, nil, "", 200) }
	total := func(want int) {
		t.Helper()
		if n := get("dashboard")["open_alerts"]; n != float64(want) {
			t.Fatalf("dashboard got %v want %d outstanding business alerts", n, want)
		}
	}
	total(2)
	alerts := get("alerts")["items"].([]any)
	if len(alerts) != 2 {
		t.Fatal("duplicate missing alerts", len(alerts))
	}
	missing := alerts[0].(M)
	prefix := fmt.Sprintf("alerts/%.0f/", missing["id"])
	note := M{"version": missing["version"], "reason": "operations incident 32"}
	c.call("AUDITOR", prefix+"ack", note, "", 403)
	c.call("OPS", prefix+"ack", note, "claim-idempotent", 200)
	c.call("OPS", prefix+"ack", note, "claim-idempotent", 200)
	c.call("OPS", prefix+"ack", note, "", 409)
	total(2)
	if len(get("alerts?scope_id=TEST01&state=UNCLOSED")["items"].([]any)) != 2 {
		t.Fatal("acknowledged incident missing from unclosed queue")
	}
	c.call("REVIEWER", prefix+"resolve", M{"version": 2, "reason": "cannot waive missing file"}, "", 409)
	scan()
	total(2)
	place(t, d, missing["object_key"].(string))
	scan()
	total(1)
	history := func(path string, want ...string) {
		t.Helper()
		events := get(path + "events")["items"].([]any)
		if len(events) != len(want) {
			t.Fatal("unexpected event count", len(events), want)
		}
		for i, ev := range events {
			row := ev.(M)
			if row["event_type"] != want[i] || row["occurred_at"] == nil || row["legacy"] != false || row["scope_id"] != scope {
				t.Fatal("unexpected alert transition", row)
			}
		}
	}
	history(prefix, "CLOSED", "RECOVERED", "ACKNOWLEDGED", "OPEN")
	page := get(prefix + "events?scope_id=TEST01&limit=2")
	cursor := page["next_cursor"].(string)
	if cursor == "" || len(get(prefix + "events?scope_id=TEST01&limit=2&cursor=" + cursor)["items"].([]any)) != 2 {
		t.Fatal("history cursor")
	}
	c.call("AUDITOR", prefix+"events?scope_id=OTHER01", nil, "", 403)
	count(t, d, `alert where state='CLOSED' and actor='OPS' and acknowledged_at is not null and recovered_at<=closed_at and version=3`, 1)

	// The database clock controls reminder eligibility. Two dispatchers
	// compete for the same incident after a long monitoring gap.
	var id int64
	must(t, d.QueryRow(ctx, `insert into alert(scope_id,business_date,code,object_key,created_at)
        values('TEST01','2026-12-18','SOURCE_PERMISSION','B2',clock_timestamp()-interval '2 hours') returning id`).Scan(&id))
	path := fmt.Sprintf("alerts/%d/", id)
	c.call("OPS", path+"ack", M{"version": 1, "reason": "ticket 41"}, "", 200)
	errs := make(chan error, 2)
	for range 2 {
		go func() { errs <- delivery.Overdue(ctx, d) }()
	}
	for range 2 {
		must(t, <-errs)
	}
	must(t, delivery.Overdue(ctx, d))
	count(t, d, `alert where code='SOURCE_PERMISSION' and reminder_count=1 and last_reminded_at is not null and version=2`, 1)
	history(path, "REMINDER", "ACKNOWLEDGED", "OPEN")
	count(t, d, `alert_event where event_type='REMINDER' and actor='OPS'`, 1)
	total(2)
	change := M{"version": 2, "reason": "permissions repaired and independently checked in ticket 41"}
	c.call("OPS", path+"resolve", change, "", 403)
	c.call("OPS_ALIAS", path+"resolve", change, "", 403)
	c.call("REVIEWER", path+"resolve", M{"version": 1, "reason": "stale"}, "", 409)
	setFrozen := func(value bool) {
		t.Helper()
		_, err := d.Exec(ctx, `update day_control set frozen=$1 where scope_id='TEST01' and business_date='2026-12-18'`, value)
		must(t, err)
	}
	setFrozen(true)
	c.call("REVIEWER", path+"resolve", change, "", 409)
	count(t, d, "day_control where frozen", 1)
	setFrozen(false)
	if _, err := d.Exec(ctx, `update alert set state='CLOSED',resolved_by='REVIEWER' where id=$1`, id); err == nil {
		t.Fatal("review without a bound approval committed")
	}
	c.call("REVIEWER", path+"resolve", change, "review-alert", 200)
	c.call("REVIEWER", path+"resolve", change, "review-alert", 200)
	c.call("REVIEWER", path+"resolve", change, "", 409)
	total(1)
	history(path, "CLOSED", "RECOVERED", "REMINDER", "ACKNOWLEDGED", "OPEN")
	count(t, d, `approval where object_type='alert' and action='RESOLVED' and reviewer='REVIEWER' and version=2`, 1)
	count(t, d, `alert where code='SOURCE_PERMISSION' and state='CLOSED' and actor='OPS' and resolved_by='REVIEWER'`, 1)
	for _, q := range []string{
		"update alert set state='CLOSED' where code='MISSING' and closed_at is null",
		"delete from alert_event",
		"update alert_event set actor='other'",
		"insert into alert_event(alert_id,event_type) select id,'OPEN' from alert",
		"update alert set state='OPEN',closed_at=null where state='CLOSED'",
		"update alert set reminder_count=reminder_count+1 where state='OPEN'",
	} {
		if _, err := d.Exec(ctx, q); err == nil {
			t.Fatal("unverified change of history", q)
		}
	}
	_, err := d.Exec(ctx, `insert into alert(scope_id,business_date,code,object_key) values('TEST01','2026-12-18','SOURCE_PERMISSION','B2')`)
	must(t, err)
	total(2)
	count(t, d, "alert where code='SOURCE_PERMISSION'", 2)
	if _, err := d.Exec(ctx, "update alert set state='CLOSED' where code='SOURCE_PERMISSION' and closed_at is null"); err == nil {
		t.Fatal("manual-only condition closed without a review")
	}
	var next int64
	must(t, d.QueryRow(ctx, "select id from alert where code='SOURCE_PERMISSION' and closed_at is null").Scan(&next))
	start := make(chan struct{})
	claims := make(chan int, 2)
	for _, operator := range []string{"OPS", "SHIFT_TWO"} {
		go func() {
			<-start
			claims <- c.postStatus(operator, fmt.Sprintf("alerts/%d/ack", next),
				M{"version": 1, "scope_id": scope, "reason": "next shift investigation"})
		}()
	}
	close(start)
	one, two := <-claims, <-claims
	if !((one == 200 && two == 409) || (one == 409 && two == 200)) {
		t.Fatalf("competing owners got %d and %d", one, two)
	}
	t.Logf("Concurrent claim responses %d, %d", one, two)
	history(fmt.Sprintf("alerts/%d/", next), "ACKNOWLEDGED", "OPEN")
	total(2)
	history(path, "CLOSED", "RECOVERED", "REMINDER", "ACKNOWLEDGED", "OPEN")
	raw, err := os.ReadFile("../../deploy/backup/relationships.sql")
	must(t, err)
	var consistent bool
	must(t, d.QueryRow(ctx, string(raw)).Scan(&consistent))
	if !consistent {
		t.Fatal("valid recovery, ownership or reminder rejected")
	}
	t.Log("Two scans, single acknowledgment, correction, separate actors, one concurrent reminder, protected closure and recurrence verified through PostgreSQL and the API.")
}
