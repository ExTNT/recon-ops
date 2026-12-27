package httpapi

import (
	"context"
	"regexp"

	"github.com/jackc/pgx/v5"
	"recon/internal/store/pg"
)

const candidateTotals = `select c.attempt_id from candidate c join batch b on b.id=c.batch_id
 where c.id=$1 and b.scope_id=$2
 and exists(select from role_grant g where g.scope_id=b.scope_id and g.username=$6 and g.role='REVIEWER')`

const reportTotals = `select c.attempt_id from report r
 join candidate c on c.id=r.candidate_id and c.batch_id=r.batch_id
 join batch b on b.id=c.batch_id and b.scope_id=r.scope_id and b.business_date=r.business_date
 join day_control x on x.scope_id=r.scope_id and x.business_date=r.business_date
 where r.id=$1 and r.scope_id=$2 and exists(
    select from role_grant g where g.username=$6 and g.scope_id=r.scope_id and
      (g.role in ('REVIEWER','AUDITOR') or
       (g.role='RECIPIENT' and r.state='CURRENT' and x.current_report_id=r.id and not x.frozen
        and exists(select from delivery d where d.report_id=r.id and d.recipient=g.username
                   and d.state in ('AVAILABLE','OVERDUE','ACKED')))))`

var currencyCursor = regexp.MustCompile("^[A-Z]{3}$")

func readTotals(ctx context.Context, t pgx.Tx, path, actor, scope, zone, cursor string, id int64, limit int) (pg.Object, error) {
	if cursor != "" && !currencyCursor.MatchString(cursor) {
		return nil, pg.Invalid
	}
	var access string
	switch path {
	case "candidates/{id}/totals":
		access = candidateTotals
	case "reports/{id}/totals":
		access = reportTotals
	default:
		return nil, pg.Missing
	}
	// Bind the sealed attempt and current object authorization to the same
	// statement. Array slicing retains an empty page for a valid object but
	// does not turn an inaccessible object into a successful empty result.
	return pg.Get(ctx, t, `with permitted as (`+access+`), controls as materialized (
      select array(select jsonb_build_object('currency',unit,'amount_a',amount_a::text,
        'amount_b',amount_b::text,'delta',delta::text) from control_total
        where attempt_id=p.attempt_id and unit>$3 order by unit limit ($4::int+1)) parts
      from permitted p)
      select parts[1:$4] items,case when cardinality(parts)>$4 then parts[$4]->>'currency'
        else '' end next_cursor,$5::text as timezone from controls`, id, scope, cursor, limit, zone, actor)
}
