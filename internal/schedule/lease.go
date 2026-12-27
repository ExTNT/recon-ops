package schedule

import (
	"context"
	"errors"
	"github.com/jackc/pgx/v5"
	"recon/internal/reconcile"
	"recon/internal/store/pg"
	"time"
)

type Lease struct {
	Scope, Date                     string
	Revision                        int
	Batch, Attempt, Token, Snapshot int64
}

var Lost = errors.New("LEASE_LOST")

// The first grant plus three automatic retries share one monotonically
// increasing token sequence. An approved manual retry permits one new grant.
const maxAutomaticRetries = 3

// The caller owns the day lock. Recheck the expired grant after the initial
// queue scan, lock the batch before the attempt, and keep both changes atomic.
func stopExpired(ctx context.Context, t pgx.Tx, l Lease) error {
	if err := t.QueryRow(ctx, `update batch b
 set state='FAILED',error_code='LEASE_LOST',version=b.version+1
 from day_control x where b.id=$1 and b.scope_id=x.scope_id and b.business_date=x.business_date
 and not x.frozen and x.target_revision=b.revision and b.state='RUNNING' and b.fence_token>$2
 and exists(select from attempt a where a.batch_id=b.id and a.fence_token=b.fence_token
            and a.state='RUNNING' and a.lease_until<=clock_timestamp())
 returning b.fence_token`, l.Batch, maxAutomaticRetries).Scan(&l.Token); err != nil {
		return err
	}
	if err := t.QueryRow(ctx, `update attempt set state='LEASE_LOST',finished_at=clock_timestamp()
 where batch_id=$1 and fence_token=$2 and state='RUNNING' and lease_until<=clock_timestamp()
 returning id`, l.Batch, l.Token).Scan(&l.Attempt); err != nil {
		return err
	}
	if err := pg.Alert(ctx, t, l.Scope, l.Date, "LEASE_LOST", "worker", false); err != nil {
		return err
	}
	return pg.Audit(ctx, t, l.Scope, "worker", pg.Token(), "RETRY_LIMIT", pg.Object{
		"attempt": l.Attempt, "batch": l.Batch, "token": l.Token, "code": "LEASE_LOST",
	})
}

// Lock the gate and day before the batch. Serialize only claim decisions,
// including the global single-heavy-job capacity check.
func Claim(ctx context.Context, d *pg.DB) (Lease, error) {
	var l Lease
	var exhausted bool
	e := d.Tx(ctx, func(t pgx.Tx) error {
		l, exhausted = Lease{}, false
		if e := d.Gate(ctx, t); e != nil {
			return e
		}
		if _, e := t.Exec(ctx, "select pg_advisory_xact_lock(937541)"); e != nil {
			return e
		}
		e := t.QueryRow(ctx, `select b.scope_id,b.business_date::text,b.revision,b.id,b.snapshot_id,
 b.state='RUNNING' and b.fence_token>$1
 from batch b join day_control x using(scope_id,business_date) join scope s on s.id=b.scope_id
 where not x.frozen and b.revision=x.target_revision and s.enabled
 and not exists(select 1 from attempt where state='RUNNING' and lease_until>clock_timestamp())
 and ((b.state='QUEUED' and available_at<=clock_timestamp()) or b.state='RUNNING')
 order by (deadline>=clock_timestamp()) desc,deadline,b.id for update of x skip locked limit 1`,
			maxAutomaticRetries).Scan(&l.Scope, &l.Date, &l.Revision, &l.Batch, &l.Snapshot, &exhausted)
		if e != nil {
			return e
		}
		if e = d.Active(ctx, t, l.Scope); e != nil {
			return e
		}
		if exhausted {
			return stopExpired(ctx, t, l)
		}
		// READ COMMITTED takes a new snapshot for this statement. Recheck all
		// eligibility after obtaining the day lock. A cancellation, newer target
		// or renewal can have committed during the initial queue scan.
		if e = t.QueryRow(ctx, `update batch b set fence_token=fence_token+1,state='RUNNING',version=b.version+1
 from day_control x where b.id=$1 and b.scope_id=x.scope_id and b.business_date=x.business_date
 and not x.frozen and b.revision=x.target_revision
 and ((b.state='QUEUED' and b.available_at<=clock_timestamp()) or (b.state='RUNNING' and b.fence_token<=$2))
 and not exists(select from attempt where state='RUNNING' and lease_until>clock_timestamp())
 returning b.fence_token`, l.Batch, maxAutomaticRetries).Scan(&l.Token); e != nil {
			return e
		}
		if _, e = t.Exec(ctx, `update attempt set state='LEASE_LOST',finished_at=clock_timestamp() where batch_id=$1 and state='RUNNING' and lease_until<=clock_timestamp()`, l.Batch); e != nil {
			return e
		}
		// The transaction may have waited for the queue lock or just closed
		// an expired attempt. now() would predate that work. Capture the
		// actual grant once for the start, heartbeat and lease deadline.
		if e = t.QueryRow(ctx, `insert into attempt(batch_id,attempt_no,fence_token,state,created_at,heartbeat_at,lease_until,build)
 select $1,$2::bigint,$2,'RUNNING',at_grant,at_grant,at_grant+interval '90 seconds',$3
 from (select clock_timestamp() at_grant) grant_time returning id`, l.Batch, l.Token, d.C.Version).Scan(&l.Attempt); e != nil {
			return e
		}
		return pg.Audit(ctx, t, l.Scope, "worker", pg.Token(), "CLAIM", pg.Object{"attempt": l.Attempt, "batch": l.Batch, "token": l.Token})
	})
	if e != nil {
		return Lease{}, e
	}
	if exhausted {
		// Return no work only after the terminal state and alert commit.
		return Lease{}, pgx.ErrNoRows
	}
	return l, nil
}
func (l Lease) Guard(ctx context.Context, d *pg.DB, t pgx.Tx) (pg.Day, error) {
	if e := d.Active(ctx, t, l.Scope); e != nil {
		return pg.Day{}, e
	}
	x, e := pg.Lock(ctx, t, l.Scope, l.Date)
	if e != nil {
		return x, e
	}
	if x.Frozen || x.Revision != l.Revision {
		return x, Lost
	}
	var id int64
	e = t.QueryRow(ctx, `select id from batch where id=$1 and scope_id=$2 and business_date=$3::text::date and revision=$4 and fence_token=$5 and state='RUNNING' for update`, l.Batch, l.Scope, l.Date, l.Revision, l.Token).Scan(&id)
	if e == nil {
		e = t.QueryRow(ctx, `select id from attempt where id=$1 and batch_id=$2 and fence_token=$3 and state='RUNNING' and lease_until>clock_timestamp() for update`, l.Attempt, l.Batch, l.Token).Scan(&id)
	}
	if errors.Is(e, pgx.ErrNoRows) {
		return x, Lost
	}
	return x, e
}
func (l Lease) Renew(ctx context.Context, d *pg.DB) error {
	return d.Tx(ctx, func(t pgx.Tx) error {
		if _, e := l.Guard(ctx, d, t); e != nil {
			return e
		}
		return pg.One(ctx, t, `update attempt set heartbeat_at=clock_timestamp(),lease_until=clock_timestamp()+interval '90 seconds' where id=$1 and lease_until>clock_timestamp()`, l.Attempt)
	})
}
func (l Lease) Fail(ctx context.Context, d *pg.DB, code string, detail *reconcile.Error) error {
	return d.Tx(ctx, func(t pgx.Tx) error {
		if _, e := l.Guard(ctx, d, t); e != nil {
			return e
		}
		state := "FAILED"
		delay := 0
		if (code == "STORAGE_ERROR" || code == "RESOURCE_LIMIT" || code == "CANCELLED") && l.Token <= maxAutomaticRetries {
			state = "QUEUED"
			delay = []int{0, 30, 120, 600}[l.Token] + int(time.Now().UnixNano()%5)
		}
		if e := pg.One(ctx, t, `update attempt set state='FAILED',finished_at=clock_timestamp(),error_code=$2 where id=$1 and lease_until>clock_timestamp()`, l.Attempt, code); e != nil {
			return e
		}
		if e := pg.One(ctx, t, `update batch set state=$2,error_code=$3,version=version+1,available_at=clock_timestamp()+make_interval(secs=>$4) where id=$1`, l.Batch, state, code, float64(delay)); e != nil {
			return e
		}
		if code == "DUPLICATE_KEY" && detail != nil {
			if e := pg.One(ctx, t, `update input_manifest m set state='QUARANTINED',error_code=$2,part_no=$3,line=$4 from input_snapshot s where s.id=$1 and m.id=case when $5='A' then s.a else s.b end`, l.Snapshot, code, detail.PartNo, detail.Line, detail.Source); e != nil {
				return e
			}
			if _, e := t.Exec(ctx, `update expected_delivery set state='QUARANTINED' where scope_id=$1 and business_date=$2::text::date and source=$3
 and not exists(select from input_manifest n join input_snapshot s on s.id=$4
   where n.scope_id=$1 and n.business_date=$2::text::date and n.source=$3 and n.state='VALIDATED'
   and n.id>case when $3='A' then s.a else s.b end)`, l.Scope, l.Date, detail.Source, l.Snapshot); e != nil {
				return e
			}
		}
		if e := pg.Alert(ctx, t, l.Scope, l.Date, code, "worker", code == "INVARIANT_FAILED" || code == "BAD_DIGEST"); e != nil {
			return e
		}
		return pg.Audit(ctx, t, l.Scope, "worker", pg.Token(), "ATTEMPT_FAILED", pg.Object{"attempt": l.Attempt, "code": code})
	})
}
