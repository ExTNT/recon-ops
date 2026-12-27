package httpapi

import (
	"context"
	"github.com/jackc/pgx/v5"
	"net/url"
	"recon/internal/storage"
	"recon/internal/store/pg"
	"strconv"
)

// Compare each revision against its immutable inputs. Never substitute the
// latest deliveries for an older snapshot. Scope backlog is independent of
// pagination and date filters, and does not include another tenant's jobs.
const batchQuery = `select b.*,x.current_report_id,x.frozen,x.target_revision,a.id attempt_id,a.attempt_no,
 snap.rule_id,snap.created_at snapshot_at,
 ma.id source_a_id,ma.source_version source_a_version,ma.digest source_a_digest,
 mb.id source_b_id,mb.source_version source_b_version,mb.digest source_b_digest,
 (select count(*) from batch q where q.scope_id=$1 and q.state='QUEUED') scope_queued,
 a.state attempt_state,a.created_at attempt_started_at,a.heartbeat_at,a.finished_at,a.progress,
 failed.attempt_no last_failure_no,coalesce(failed.error_code,failed.state) last_failure_code,
 failed.finished_at last_failure_at,
 case when initial.created_at>=b.created_at then floor(extract(epoch from initial.created_at-b.created_at)*1000)::bigint
      when initial.id is null and b.state='QUEUED' and statement_timestamp()>=b.created_at
        then floor(extract(epoch from statement_timestamp()-b.created_at)*1000)::bigint end first_wait_ms,
 case when b.state='RUNNING' and a.state='RUNNING' and not x.frozen and b.revision=x.target_revision
           and a.lease_until>statement_timestamp() then a.lease_until end as lease_until,
 c.id candidate_id,c.summary->>'result' as result,r.id report_id,r.state report_state,
 f.observed_at,f.input_rows,f.sample_count,f.projected_at,f.beyond_window,f.status as forecast_state
 from batch b join day_control x using(scope_id,business_date)
 join input_snapshot snap on snap.id=b.snapshot_id and snap.scope_id=b.scope_id and snap.business_date=b.business_date
 join input_manifest ma on ma.id=snap.a and ma.scope_id=b.scope_id and ma.business_date=b.business_date and ma.source='A'
 join input_manifest mb on mb.id=snap.b and mb.scope_id=b.scope_id and mb.business_date=b.business_date and mb.source='B'
 left join attempt a on a.batch_id=b.id and a.fence_token=b.fence_token
 left join attempt initial on initial.batch_id=b.id and initial.attempt_no=1
 left join lateral(select h.attempt_no,h.state,h.error_code,h.finished_at from attempt h
     where h.batch_id=b.id and h.state in ('FAILED','LEASE_LOST') order by h.attempt_no desc limit 1) failed on true
 left join candidate c on c.attempt_id=a.id left join report r on r.candidate_id=c.id
 left join batch_forecast f on f.batch_id=b.id and f.batch_version=b.version
    and b.state in ('QUEUED','RUNNING') and not x.frozen and b.revision=x.target_revision
    and f.observed_at between statement_timestamp()-interval '150 seconds' and statement_timestamp()
    and exists(select from scope s where s.id=b.scope_id and s.enabled)
    and f.build=`

// Join the prior attempt before keyset pagination. Never report the full
// time since batch creation as the delay for each later retry. A negative
// interval after a clock correction is unknown, not a successful zero.
const attemptQuery = `select b.scope_id,b.business_date,a.*,
 case when a.finished_at>=a.created_at then floor(extract(epoch from a.finished_at-a.created_at)*1000)::bigint
      when a.state='RUNNING' and statement_timestamp()>=a.created_at
        then floor(extract(epoch from statement_timestamp()-a.created_at)*1000)::bigint end elapsed_ms,
 case when a.attempt_no=1 and a.created_at>=b.created_at then floor(extract(epoch from a.created_at-b.created_at)*1000)::bigint
      when a.attempt_no>1 and a.created_at>=prev.finished_at then floor(extract(epoch from a.created_at-prev.finished_at)*1000)::bigint end wait_ms
 from attempt a join batch b on a.batch_id=b.id
 left join attempt prev on prev.batch_id=b.id and prev.attempt_no=a.attempt_no-1
 where b.id=$8`

const fileQuery = `select id,scope_id,business_date,source,source_version,state,error_code,part_no,line,actor,created_at,digest,manifest->'part_count' part_count,manifest from input_manifest`

var lists = map[string]string{
	"deliveries": `select e.*,m.id manifest_id,m.source_version from expected_delivery e left join lateral(select id,source_version from input_manifest where scope_id=e.scope_id and business_date=e.business_date and source=e.source order by id desc limit 1)m on true where not e.retired`,
	"files":      fileQuery,
	"pending-inputs": `select p.*,p.observed_at not between statement_timestamp()-interval '5 minutes'
        and statement_timestamp() as stale from pending_input p
        where not exists(select from ingest_cursor i where i.scope_id=p.scope_id
         and i.business_date=p.business_date and i.source=p.source
         and i.source_version=p.source_version and i.channel=p.channel)`,
	"batches":               batchQuery + "$9::text",
	"batches/{id}/attempts": attemptQuery,
	"reports":               `select r.*,b.revision,c.summary,c.summary->>'result' as result,c.digest,c.content_digest from report r join batch b on b.id=r.batch_id join candidate c on c.id=r.candidate_id`,
	"cases":                 "select * from case_work",
	"cases/{id}/events": `select c.scope_id,c.business_date,e.*,
            case when e.row_version is null then 'LEGACY' else 'TRANSITION' end as history_format
            from case_event e join recon_case c on e.case_id=c.id where e.case_id=$8`,
	"alerts":             "select * from alert_queue",
	"alerts/{id}/events": `select a.scope_id,a.business_date,e.* from alert_event e join alert a on a.id=e.alert_id where a.id=$8`,
	"audit":              "select * from audit_event",
	"withdrawals":        "select * from withdrawal",
	"replay-requests":    "select q.*,p.mode,p.snapshot_id,p.expected_current_report_id from replay_request q join replay_preview p on p.id=q.preview_id",
	"config-versions":    "select * from config_version",
	"assignments": `select r.scope_id,r.business_date,b.revision,r.state report_state,d.*,d.id delivery_id,
      (select max(created_at) from delivery_event e where e.delivery_id=d.id and action='DOWNLOAD') downloaded_at,
      case when exists(select from pending_download p where p.delivery_id=d.id
          and (p.outcome<>'IN_PROGRESS' or p.opened_at<now()-interval '15 minutes')) then 'UNKNOWN'
         when exists(select from pending_download p where p.delivery_id=d.id) then 'STREAMING'
         when exists(select from delivery_event e where e.delivery_id=d.id and e.action='DOWNLOAD') then 'WRITTEN'
         else 'NOT_DOWNLOADED' end download_status
      from delivery d join report r on r.id=d.report_id join batch b on b.id=r.batch_id where d.recipient=$7`,
	"receipts": `select r.scope_id,r.business_date,b.revision,d.recipient,r.id report_id,y.* from receipt y join delivery d on d.id=y.delivery_id join report r on r.id=d.report_id join batch b on b.id=r.batch_id where d.recipient=$7`,
}

func read(ctx context.Context, t pgx.Tx, d *pg.DB, u, s, path, rawID string, id int64, q url.Values) (pg.Object, error) {
	switch path {
	case "dashboard":
		m, e := pg.Get(ctx, t, `select s.mode,s.enabled,now() as server_time,
 (g.frozen or g.boot_id<>$3 or g.instance_id<>$4) as gate_frozen,
 ceil(extract(epoch from now()-c.scan_at))::bigint scan_age_seconds,
 (select count(*) from batch where scope_id=$1 and state='REVIEW_PENDING') pending_reviews,
 (select count(*) from alert where scope_id=$1 and closed_at is null) open_alerts,
 coalesce((select jsonb_agg(to_jsonb(recent) order by recent.id desc) from (
   select b.id,b.business_date,b.revision,b.state,b.deadline,b.error_code,
          k.summary->>'result' result,r.state report_state
   from batch b left join attempt a on a.batch_id=b.id and a.fence_token=b.fence_token
   left join candidate k on k.attempt_id=a.id left join report r on r.candidate_id=k.id
   where b.scope_id=$1 order by b.id desc limit 5
 ) recent),'[]'::jsonb) recent_batches,
 p.created_at as backup_at,p.marker_at as backup_point_at,
 floor(extract(epoch from now()))::bigint-extract(epoch from p.marker_at)::bigint as backup_age_seconds,
 r.config->>'timezone' as timezone,c.scan_at,
 coalesce(r.config->'calendar'->>to_char(now() at time zone (r.config->>'timezone'),'YYYY-MM-DD'),'MISSING') as calendar,
 (select count(*) from expected_delivery where scope_id=$1 and not retired and state<>'VALIDATED') expected,
 (select count(*) from expected_delivery where scope_id=$1 and not retired and state<>'VALIDATED' and arrival<now()) late,
 (select count(*) from expected_delivery where scope_id=$1 and not retired and state<>'VALIDATED' and arrival between now() and now()+interval '30 minutes') due,
 (select count(*) from batch where scope_id=$1 and state in ('QUEUED','RUNNING')) processing,
 (select count(*) from delivery d join report z on z.id=d.report_id where z.scope_id=$1 and d.state in ('AVAILABLE','OVERDUE')
 and (d.recipient=$2 or not exists(select 1 from role_grant where username=$2 and scope_id=$1 and role='RECIPIENT'))) unacked,
 (select coalesce(sum(published_cases-closed_cases),0) from day_control
  where scope_id=$1 and current_report_id is not null) open_cases
 from scope s cross join system_gate g left join rule_version r on r.id=s.rule_id left join scan_cursor c on s.id=c.scope_id
 left join (
   select created_at,marker_at from recovery_point
   where instance_id=$4 and release_version=$5 and marker_at is not null
   order by created_at desc,point_key desc limit 1
 ) p on true where s.id=$1`, s, u, d.C.Boot, d.C.Instance, d.C.Version)
		if e != nil {
			return nil, e
		}
		free, ok := storage.Space(d.C.Root + "/reports")
		m["disk_ready"] = ok
		m["disk_free_bytes"] = free
		m["instance_id"] = d.C.Instance
		return m, nil
	case "candidates/{id}":
		return pg.Get(ctx, t, `select c.id,c.batch_id,c.attempt_id,c.digest,c.content_digest,c.summary,c.version,c.expected_current_report_id,b.revision,b.snapshot_id,b.business_date,b.state,b.actor from candidate c join batch b on b.id=c.batch_id where b.scope_id=$1 and c.id=$2`, s, id)
	case "batches/{id}":
		return pg.Get(ctx, t, batchQuery+"$3::text where b.scope_id=$1 and b.id=$2", s, id, d.C.Version)
	case "files/{id}":
		return pg.Get(ctx, t, fileQuery+" where scope_id=$1 and id=$2", s, id)
	case "requests/{id}":
		return pg.Get(ctx, t, "select status,operation,response,created_at from api_idempotency where actor=$1 and scope_id=$2 and request_id=$3", u, s, rawID)
	}
	sql, ok := lists[path]
	totals := path == "candidates/{id}/totals" || path == "reports/{id}/totals"
	if !ok && path != "candidates/{id}/differences" && !totals {
		return nil, pg.Missing
	}
	var zone string
	if err := t.QueryRow(ctx, `select coalesce(r.config->>'timezone','') from scope s left join rule_version r on s.rule_id=r.id where s.id=$1`, s).Scan(&zone); err != nil {
		return nil, err
	}
	limit := 50
	cursor := int64(0)
	var e error
	if x := q.Get("limit"); x != "" {
		if limit, e = strconv.Atoi(x); e != nil || limit < 1 || limit > 100 {
			return nil, pg.Invalid
		}
	}
	if totals {
		return readTotals(ctx, t, path, u, s, zone, q.Get("cursor"), id, limit)
	}
	if x := q.Get("cursor"); x != "" && path != "candidates/{id}/differences" {
		if cursor, e = strconv.ParseInt(x, 10, 64); e != nil || cursor <= 0 {
			return nil, pg.Invalid
		}
	}
	// Explicit casts keep all bind positions stable for the nested list queries.
	if path == "candidates/{id}/differences" {
		rows, e := t.Query(ctx, `select jsonb_build_object('key',f.key,'kind',f.kind,'a',f.a,'b',f.b,'reasons',f.reasons),f.key from stage_diff f join candidate c on c.attempt_id=f.attempt_id join batch b on c.batch_id=b.id where c.id=$1 and b.scope_id=$2 and f.key>$3 order by f.key limit $4`, id, s, q.Get("cursor"), limit+1)
		if e != nil {
			return nil, e
		}
		defer rows.Close()
		items := []pg.Object{}
		var key, next string
		for rows.Next() {
			if len(items) == limit {
				next = key
				break
			}
			var obj pg.Object
			if e = rows.Scan(&obj, &key); e != nil {
				return nil, e
			}
			items = append(items, obj)
		}
		return pg.Object{"items": items, "next_cursor": next, "timezone": zone}, rows.Err()
	}
	filter := ""
	if path == "cases" && q.Get("reason") != "" {
		// Containment uses the GIN index on reasons. Scalar ANY
		// would scan the entire history for an absent reason.
		filter = " and x.reasons @> array[$5::text]"
	}
	state := q.Get("state")
	if path == "cases" {
		// Pooled connections may switch to a generic plan based on
		// estimated selectivity. This page ranges from zero to millions
		// of matches. Only re-plan inside this transaction.
		if _, e := t.Exec(ctx, "SET LOCAL plan_cache_mode = force_custom_plan"); e != nil {
			return nil, e
		}
		// Effective state remains authoritative. Narrow the candidate set
		// before entering the lateral revision and history joins.
		sql += ` w where exists (select from day_control d where d.scope_id=$1
      and d.current_report_id is not null and ($4::text='' or d.business_date=nullif($4::text,'')::date))`
		if state == "OPEN" || state == "REOPENED" {
			// On a matched correction an untouched case can only be
			// DISAPPEARED. A reviewer may still return or reopen a
			// disappearance, so always retain manually edited rows.
			sql += " and (w.row_version>1 or w.business_date in (" + currentDiffDays + "))"
		}
		switch state {
		case "CLOSED", "ASSIGNED", "SUBMITTED":
			sql += ` and w.id in (select v.id from recon_case v where v.scope_id=$1 and v.state=$3
            and v.state in ('ASSIGNED','SUBMITTED','CLOSED'))`
		case "REOPENED", "DISAPPEARED":
			sql += ` and (exists (select from report r where r.scope_id=$1
         and ($4::text='' or r.business_date=nullif($4::text,'')::date)
         group by r.business_date having count(*)>1)`
			if state == "REOPENED" {
				sql += ` or exists (select from recon_case v where v.scope_id=$1 and v.state='REOPENED'
			    and ($4::text='' or v.business_date=nullif($4::text,'')::date))`
			}
			sql += ")"
		}
	}
	if extra := map[string]string{
		"deliveries/EXPECTING": " and x.state<>'VALIDATED'",
		"deliveries/LATE":      " and x.state<>'VALIDATED' and x.arrival<now()",
		"deliveries/DUE":       " and x.state<>'VALIDATED' and x.arrival between now() and now()+interval '30 minutes'",
		"batches/PROCESSING":   " and x.state in ('QUEUED','RUNNING')",
		"cases/UNCLOSED":       " and x.state<>'CLOSED'",
		"alerts/UNCLOSED":      " and x.closed_at is null",
		"assignments/UNACKED":  " and x.state in ('AVAILABLE','OVERDUE')",
	}[path+"/"+state]; extra != "" {
		state = ""
		filter += extra
	}
	// Bind typed fields directly instead of serializing each row before
	// applying filters. Audit events have an operation timestamp only.
	stateFilter := "($3::text='' or x.state=$3)"
	if path == "audit" || path == "receipts" || path == "cases/{id}/events" || path == "alerts/{id}/events" {
		stateFilter = "$3::text=''"
	}
	dayFilter := "($4::text='' or x.business_date=nullif($4::text,'')::date)"
	args := []any{s, cursor, state, q.Get("business_date"), q.Get("reason"), limit + 1, u, id}
	switch path {
	case "batches":
		args = append(args, d.C.Version)
	case "config-versions":
		dayFilter = "$4::text=''"
	case "audit":
		if zone == "" {
			zone = "Asia/Shanghai"
		}
		args = append(args, zone)
		// Convert each local midnight independently, including on DST transitions.
		dayFilter = `($4::text='' or (x.created_at >= (nullif($4::text,'')::date::timestamp at time zone $9::text)
	     and x.created_at < ((nullif($4::text,'')::date+1)::timestamp at time zone $9::text)))`
	}
	query := `select to_jsonb(x),x.id from (` + sql + `) x where x.scope_id=$1 and ($2::bigint=0 or x.id<$2) and ` +
		stateFilter + " and " + dayFilter + ` and $5::text is not null and $7::text is not null and $8::bigint is not null` + filter
	if path == "cases" {
		query = casePage(query, state, q.Get("reason") != "")
	} else {
		query += orderedPage
	}
	rows, e := t.Query(ctx, query, args...)
	if e != nil {
		return nil, e
	}
	defer rows.Close()
	items := []pg.Object{}
	next := ""
	var last int64
	for rows.Next() {
		if len(items) == limit {
			next = strconv.FormatInt(last, 10)
			break
		}
		var obj pg.Object
		if e = rows.Scan(&obj, &last); e != nil {
			return nil, e
		}
		if path == "files" {
			delete(obj, "manifest")
		}
		items = append(items, obj)
	}
	return pg.Object{"items": items, "next_cursor": next, "timezone": zone}, rows.Err()
}

const orderedPage = " order by x.id desc limit $6"
const currentDiffDays = `select r.business_date from report r join candidate k on k.id=r.candidate_id
 join attempt a on a.id=k.attempt_id where r.scope_id=$1 and r.state='CURRENT'
 and ($4::text='' or r.business_date=nullif($4::text,'')::date)
 and a.progress is distinct from 0`

// For sparse matches an ordered backward index scan under LIMIT
// can visit every identity. Probe an unordered, bounded set first.
// Both branches share a snapshot. If the probe fills, the original
// ordered query runs on all qualifying rows with the same keyset cursor.
func casePage(query, state string, hasReason bool) string {
	const keys = `c.scope_id=$1 and ($4::text='' or c.business_date=nullif($4::text,'')::date)
 and ($2::bigint=0 or c.id<$2)`
	const reasonIDs = "select c.id from recon_case c where " + keys + " and c.reasons @> array[$5::text]"
	var prelude, probe, guard string
	if state == "OPEN" || state == "REOPENED" {
		// With no current discrepancies, only an explicit case event
		// can have returned or reopened an old identity. The authoritative
		// view still decides its effective state and which rows are visible.
		prelude = "has_diff as (select exists(" + currentDiffDays + ") as present), "
		probe = `select e.case_id as id from case_event e join recon_case c on c.id=e.case_id
 where not (select present from has_diff) and ` + keys
		if hasReason {
			probe += " union all " + reasonIDs + " and (select present from has_diff)"
		} else {
			guard = "not (select present from has_diff) and "
		}
	} else if hasReason {
		probe = reasonIDs
	} else {
		return query + orderedPage
	}
	return "with " + prelude + "picked as materialized (" + probe + " limit 1025), strategy as (select " +
		guard + "count(*)<1025 as sparse from picked) (" + query +
		" and (select sparse from strategy) and x.id=any(array(select id from picked))" + orderedPage +
		") union all (" + query + " and not (select sparse from strategy)" + orderedPage + ") order by 2 desc"
}
