package pg

import (
	"context"
	"encoding/hex"
	"time"

	"github.com/jackc/pgx/v5"

	"recon/db"
)

// ControlGate is the privileged maintenance transaction. Configuration
// approvals share-lock the gate first, even during a freeze. Once we hold the
// exclusive gate lock a fresh read must still match the reviewed snapshot.
func (d *DB) ControlGate(ctx context.Context, action, expected string, deadline int64) (Object, error) {
	switch action {
	case "open":
		if b, err := hex.DecodeString(expected); err != nil || len(b) != 32 || deadline <= 0 || deadline > 253402300799 {
			return nil, Invalid
		}
	case "freeze", "status":
		if expected != "" || deadline != 0 {
			return nil, Invalid
		}
	default:
		return nil, Invalid
	}
	var result Object
	err := d.Tx(ctx, func(t pgx.Tx) error {
		if action == "open" {
			var instance, snapshot string
			if err := t.QueryRow(ctx, "select instance_id from system_gate for update").Scan(&instance); err != nil {
				return err
			}
			if instance != d.C.Instance {
				return Frozen
			}
			if err := t.QueryRow(ctx, db.ActivationSQL).Scan(&snapshot); err != nil {
				return err
			}
			if snapshot != expected {
				return Conflict
			}
			var blocked bool
			if err := t.QueryRow(ctx, `select exists(select 1 from outbox where state='UNKNOWN')
                    or exists(select 1 from pending_download)
                    or exists(select 1 from day_control d left join report r on d.current_report_id=r.id
                     where d.current_report_id is not null and
                     (r.id is null or r.state<>'CURRENT' or r.scope_id<>d.scope_id or r.business_date<>d.business_date))
                    or exists(select 1 from report r where r.state='CURRENT' and not exists(
                      select 1 from day_control d where d.current_report_id=r.id))`).Scan(&blocked); err != nil {
				return err
			}
			if blocked {
				return Frozen
			}
		}
		if action != "status" {
			// Use wall time after all lock waits, never the time the Job or its
			// transaction started. An emergency freeze has no opening deadline.
			if err := One(ctx, t, `update system_gate set frozen=$1,boot_id=$2,reason=$3,version=version+1
				where instance_id=$4 and ($1 or clock_timestamp() < to_timestamp($5::bigint::double precision))`,
				action == "freeze", d.C.Boot, action, d.C.Instance, deadline); err != nil {
				if action == "open" && err == Conflict {
					return Frozen
				}
				return err
			}
			detail := Object{"boot": d.C.Boot, "at": time.Now().UTC()}
			if action == "open" {
				detail["reviewed_state"] = expected
				detail["open_before_epoch"] = deadline
			}
			if err := Audit(ctx, t, "", "system", Token(), "GATE_"+action, detail); err != nil {
				return err
			}
		}
		var err error
		result, err = Get(ctx, t, "select * from system_gate")
		return err
	})
	return result, err
}
