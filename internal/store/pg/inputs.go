package pg

import (
	"context"

	"github.com/jackc/pgx/v5"
)

// ChainMember is shared with intake's predecessor lookup. A stale upload, a
// conflicting copy or an unrelated correction does not advance a source. An
// actual replacement that fails validation DOES occupy its version until
// corrected. Do not fall back to an older valid file while the tip is bad.
const ChainMember = "(error_code is null or error_code not in ('VERSION_CONFLICT','INVALID_CORRECTION','STALE_VERSION'))"

// Find the tip of each source independently BEFORE testing its state. Callers
// hold the same business-day row lock as registration and late quarantine.
const CurrentInputs = `select a.id as a,b.id as b,s.rule_id,
 case when a.id>b.id then a.actor else b.actor end as actor
 from scope s
 join lateral (select id,actor,state from input_manifest where scope_id=s.id and business_date=$2::text::date
   and source='A' and ` + ChainMember + ` order by source_version desc limit 1) a on a.state='VALIDATED'
 join lateral (select id,actor,state from input_manifest where scope_id=s.id and business_date=$2::text::date
   and source='B' and ` + ChainMember + ` order by source_version desc limit 1) b on b.state='VALIDATED'
 where s.id=$1 and s.enabled`

// CheckSnapshot serializes preview, approval and publication with registration.
// A retry keeps its frozen rule. A new correction must still match the rule
// reviewed at preview time. Neither may use superseded or quarantined files.
func CheckSnapshot(ctx context.Context, t pgx.Tx, x Day, snapshot int64, currentRule bool) error {
	var valid bool
	err := t.QueryRow(ctx, `select exists(select from (`+CurrentInputs+`) f join input_snapshot i
 on i.a=f.a and i.b=f.b and (not $4::boolean or i.rule_id=f.rule_id)
 where i.scope_id=$1 and i.business_date=$2::text::date and i.id=$3)`, x.Scope, x.Date, snapshot, currentRule).Scan(&valid)
	if err != nil {
		return err
	}
	if !valid {
		return Conflict
	}
	return nil
}
