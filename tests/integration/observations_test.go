package integration

import (
	"encoding/json"
	"os"
	"testing"

	"recon/internal/store/pg"
)

// Each observation is taken at the assertion boundary, before later cases
// amend the same fixture. Never export payloads, principals, session identifiers
// or arbitrary database rows to the acceptance bundle.
var observations = map[string]string{
	"A01": `select json_build_object(
        'business_date',min(business_date),
        'due_next_day',count(*) filter(where (deadline at time zone 'Asia/Shanghai')::date=business_date+1),
        'closed_day_due',count(*) filter(where business_date='2026-12-19')) from expected_delivery`,
	"A02": `select json_build_object(
        'missing_closed',(select count(*) from alert where code='MISSING' and closed_at is not null),
        'zero_manifests',(select count(*) from input_manifest where state='VALIDATED' and manifest->>'zero_declared'='true'),
        'count_b',(summary->>'count_b')::bigint,'only_a',(summary->>'only_a')::bigint)
        from candidate order by id desc limit 1`,
	"A04": `select json_build_object('duplicate_line',line,'part',part_no,
        'invalid_records',(select count(*) from input_manifest where error_code='INVALID_RECORD' and state='QUARANTINED'),
        'current_report',(select current_report_id from day_control where business_date='2026-12-18'))
        from input_manifest where error_code='DUPLICATE_KEY'`,
	"A05": `select json_build_object('versions',count(distinct source_version),
        'first_sha256',min(digest) filter(where source_version=1),
        'second_sha256',min(digest) filter(where source_version=2))
        from input_manifest where source='B' and state='VALIDATED'`,
	"A06": `select json_build_object(
        'watermark',watermark,'expected_rows',(select count(*) from expected_delivery),
        'missing_open',(select count(*) from alert where code='MISSING' and closed_at is null),
        'calendar_gaps',(select count(*) from alert where code='MISSING_CALENDAR' and closed_at is null))
        from scan_cursor where scope_id='TEST01'`,
	"A07": `select json_build_object(
        'queued_at_target',(select count(*) from batch where revision=target_revision and state='QUEUED'),
        'total_batches',(select count(*) from batch),'current_report',current_report_id,
        'target_revision',target_revision) from day_control where business_date='2026-12-18'`,
	"A08": `select json_build_object(
        'stale_token',min(fence_token) filter(where state='LEASE_LOST'),
        'current_token',max(fence_token) filter(where state='SUCCEEDED'),
        'stale_progress',sum(progress) filter(where state='LEASE_LOST'),
        'stale_candidates',(select count(*) from candidate c join attempt a on a.id=c.attempt_id where a.state='LEASE_LOST'),
        'candidates',(select count(*) from candidate)) from attempt`,
	"A12": `select json_build_object(
        'storage_failures',(select count(*) from attempt where batch_id=3 and error_code='STORAGE_ERROR'),
        'stale_rows',(select count(*) from stage_diff f join candidate c using(attempt_id) where f.key='abandoned'),
        'retry_candidates',(select count(*) from candidate where batch_id=3),
        'current_report',current_report_id) from day_control where business_date='2026-12-18'`,
	"A13": `select json_build_object(
        'current_report',max(id) filter(where state='CURRENT'),'current',count(*) filter(where state='CURRENT'),
        'superseded',count(*) filter(where state='SUPERSEDED'),
        'published_outbox',(select count(*) from outbox where state='SENT')) from report`,
	"A14": `select json_build_object('reopened',(select count(*) from case_work where state='REOPENED'),
        'case_events',(select count(*) from case_event),'first_receipts',(select count(*) from receipt),
        'published_cases',published_cases,'closed_cases',closed_cases) from day_control where business_date='2026-12-18'`,
	"A15": `select json_build_object(
        'receipts',count(*),'distinct_deliveries',count(distinct delivery_id),
        'downloads',(select count(*) from delivery_event where action='DOWNLOAD'),
        'incomplete',(select count(*) from delivery_event where action='DOWNLOAD_UNKNOWN')) from receipt`,
	"A16": `select json_build_object(
        'denials',(select count(*) from audit_event where actor='AUDITOR' and action='DENIED'),
        'extra_roles',(select count(*) from role_grant where username='AUDITOR' and role<>'AUDITOR'),
        'auditor_approvals',(select count(*) from approval where reviewer='AUDITOR'))`,
	"A21": `select json_build_object(
        'capacity_alerts',(select count(*) from alert where code='RESOURCE_LIMIT'),
        'source_manifests',(select count(*) from input_manifest where state='VALIDATED'),
        'failed_attempts',count(*) filter(where error_code='RESOURCE_LIMIT' and state='FAILED'),
        'successful_attempts',count(*) filter(where state='SUCCEEDED')) from attempt where batch_id=3`,
}

func observe(t *testing.T, d *pg.DB, name string, extra M) {
	t.Helper()
	var raw string
	must(t, d.QueryRow(t.Context(), "select ("+observations[name]+")::text").Scan(&raw))
	var actual M
	must(t, json.Unmarshal([]byte(raw), &actual))
	if len(actual) == 0 {
		t.Fatal("empty observation", name)
	}
	for k, v := range extra {
		if _, ok := actual[k]; ok {
			t.Fatal("duplicate measurement", k)
		}
		actual[k] = v
	}
	// test-fault runs this workflow more than once in separate databases.
	// Keep the supplemental fault measurements separate from the canonical
	// acceptance assertion, which must occur exactly once per invocation.
	if os.Getenv("RECON_DOWNLOAD_CRASH_TEST") == "1" {
		t.Logf("DOWNLOAD_FAULT %s %s", name, pg.JSON(actual))
		return
	}
	if os.Getenv("RECON_SPACE_MODE") != "" {
		t.Logf("KERNEL_FAULT %s %s", name, pg.JSON(actual))
		return
	}
	t.Logf("OBSERVED %s %s", name, pg.JSON(actual))
	t.Logf("EVIDENCE %s", name)
}
