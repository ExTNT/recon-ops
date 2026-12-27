package integration

import (
	"errors"
	"fmt"
	"sync"
	"testing"

	"github.com/jackc/pgx/v5"
	"recon/internal/app"
	"recon/internal/schedule"
)

// A worker that dies before reporting a retryable error must not get an
// unlimited number of retries. Exercise real claims and independent approval.
func TestTakeoverLimit(t *testing.T) {
	ctx := t.Context()
	d, c, now, _, approve := calendarFixture(t, "recon_takeover_test")
	approve("OPEN")
	place(t, d, "A")
	place(t, d, "B")
	must(t, schedule.Scan(ctx, d, scope, now))
	claim := func(token int64) schedule.Lease {
		t.Helper()
		next, err := schedule.Claim(ctx, d)
		must(t, err)
		if next.Token != token || next.Batch != 1 || next.Snapshot != 1 {
			t.Fatalf("wrong attempt after takeover: got %+v", next)
		}
		return next
	}
	expire := func(l schedule.Lease) {
		t.Helper()
		tag, err := d.Exec(ctx, `update attempt set lease_until=clock_timestamp()-interval '1 second'
			where id=$1 and state='RUNNING'`, l.Attempt)
		must(t, err)
		if tag.RowsAffected() != 1 {
			t.Fatal("missing active lease")
		}
	}
	var last schedule.Lease
	for n := int64(1); n <= 4; n++ {
		last = claim(n)
		expire(last)
	}
	noGrant := func() {
		next, err := schedule.Claim(ctx, d)
		if !errors.Is(err, pgx.ErrNoRows) || next != (schedule.Lease{}) {
			t.Errorf("expected no automatic grant after four losses, token=%d error=%v", next.Token, err)
		}
	}
	var workers sync.WaitGroup
	for range 6 {
		workers.Go(noGrant)
	}
	workers.Wait()
	if t.Failed() {
		return
	}
	// Neither a new scan nor the former holder can restart this job.
	must(t, schedule.Scan(ctx, d, scope, now))
	noGrant()
	if !errors.Is(last.Renew(ctx, d), schedule.Lost) {
		t.Fatal("expired lease renewed after exhaustion")
	}
	count(t, d, "batch where state='FAILED' and fence_token=4 and error_code='LEASE_LOST'", 1)
	count(t, d, "attempt where state='LEASE_LOST' and finished_at is not null", 4)
	count(t, d, "alert where code='LEASE_LOST' and object_key='worker' and closed_at is null", 1)
	count(t, d, "audit_event where action='RETRY_LIMIT'", 1)
	count(t, d, "candidate", 0)
	count(t, d, "report", 0)
	var incident int64
	must(t, d.QueryRow(ctx, "select id from alert where code='LEASE_LOST'").Scan(&incident))
	actions := fmt.Sprintf("alerts/%d/", incident)
	c.call("OPS", actions+"ack", M{"reason": "investigating lease timeout", "version": 1}, "", 200)
	c.call("REVIEWER", actions+"resolve", M{"reason": "no recovery evidence yet", "version": 2}, "", 409)
	if _, err := d.Exec(ctx, "update alert set state='CLOSED' where id=$1", incident); err == nil {
		t.Fatal("lease alert closed without a recovered candidate")
	}
	retry := func() {
		t.Helper()
		p := c.call("OPS", "replay-previews", M{"business_date": day, "mode": "RETRY"}, "", 200)
		r := c.call("OPS", "replay-requests", M{"reason": "reviewed crash", "business_date": day, "mode": "RETRY",
			"preview_id": p["id"], "snapshot_id": p["snapshot_id"], "expected_current_report_id": 0}, "", 202)
		noGrant()
		c.call("REVIEWER", fmt.Sprintf("replay-requests/%.0f/approve", r["id"]),
			M{"reason": "checked environment", "version": r["version"]}, "", 200)
	}
	retry()
	expire(claim(5))
	noGrant()
	count(t, d, "batch where state='FAILED' and fence_token=5", 1)
	count(t, d, "alert where code='LEASE_LOST' and closed_at is null", 1)
	count(t, d, "audit_event where action='RETRY_LIMIT'", 2)
	retry()
	must(t, app.Work(ctx, d))
	count(t, d, "batch where state='REVIEW_PENDING' and fence_token=6 and error_code is null", 1)
	count(t, d, "alert where code='LEASE_LOST' and closed_at is not null", 1)
	count(t, d, `alert_event e join alert a on a.id=e.alert_id where a.code='LEASE_LOST'
		and e.event_type in ('OPEN','ACKNOWLEDGED','RECOVERED','CLOSED') and e.occurred_at is not null`, 4)
	count(t, d, "attempt where state='LEASE_LOST'", 5)
	count(t, d, "candidate", 1)
	count(t, d, "report", 0)
	t.Log("four expired leases, six competing claimants, no automatic fifth grant; two independent retries, one candidate")
}
