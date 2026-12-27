-- Resolve exactly one externally checked transfer while the writer is fenced.
-- This never issues a download, declares a successful transfer, or signs a receipt.
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='30s';
SELECT 1 FROM system_gate FOR UPDATE;
SELECT 1 FROM scope WHERE id=:'scope' FOR SHARE;
SELECT 1 FROM day_control d JOIN report r ON r.scope_id=d.scope_id AND r.business_date=d.business_date
 WHERE r.id=:'report'::bigint AND d.scope_id=:'scope' FOR UPDATE OF d;
SELECT 1 FROM report WHERE id=:'report'::bigint AND scope_id=:'scope' FOR UPDATE;
SELECT 1 FROM delivery WHERE id=:'delivery'::bigint FOR UPDATE;
SELECT 1 FROM download_attempt WHERE start_event_id=:'start'::bigint FOR UPDATE;
CREATE TEMP TABLE download_decision(accepted boolean NOT NULL CHECK(accepted)) ON COMMIT DROP;
CREATE TEMP TABLE eligible_download ON COMMIT DROP AS
 SELECT a.start_event_id,a.delivery_id,d.report_id,r.scope_id,r.business_date,a.outcome,d.recipient,
        nextval(pg_get_serial_sequence('delivery_event','id')) AS review_id
 FROM download_attempt a JOIN delivery d ON a.delivery_id=d.id JOIN report r ON r.id=d.report_id
 JOIN candidate c ON c.id=r.candidate_id JOIN scope s ON s.id=r.scope_id
 WHERE a.start_event_id=:'start'::bigint AND a.outcome=:'outcome' AND a.outcome<>'COMPLETE'
   AND a.review_event_id IS NULL AND a.confirmation_id IS NULL
   AND d.id=:'delivery'::bigint AND d.report_id=:'report'::bigint AND d.recipient=:'recipient'
   AND c.digest=:'digest' AND r.scope_id=:'scope' AND s.mode<>'SHADOW'
   AND (NOT :'test_only'::boolean OR s.mode='TEST')
   AND EXISTS(SELECT FROM system_gate WHERE frozen AND instance_id=:'instance')
   AND NOT EXISTS(SELECT FROM attempt WHERE state='RUNNING' AND lease_until>clock_timestamp())
   AND NOT EXISTS(SELECT FROM audit_event WHERE action='DOWNLOAD_REVIEWED' AND request_id=:'change')
   AND :'decision' IN ('NO_COMPLETE_COPY','COPY_VERIFIED')
   AND :'evidence' ~ '^[0-9a-f]{64}$' AND :'approval' ~ '^[0-9a-f]{64}$'
   AND btrim(:'change')<>'' AND btrim(:'operator')<>'' AND btrim(:'reviewer')<>''
   AND lower(:'operator')<>lower(:'reviewer') AND clock_timestamp()<to_timestamp(:'expires'::bigint);
INSERT INTO download_decision SELECT count(*)=1 FROM eligible_download;
INSERT INTO delivery_event(id,delivery_id,action,actor)
 SELECT review_id,delivery_id,'DOWNLOAD_REVIEWED',:'operator' FROM eligible_download;
WITH resolved AS (
 UPDATE download_attempt a SET review_event_id=e.review_id FROM eligible_download e
 WHERE a.start_event_id=e.start_event_id AND a.review_event_id IS NULL AND a.confirmation_id IS NULL
 RETURNING a.start_event_id
)
INSERT INTO download_decision SELECT count(*)=1 FROM resolved;
INSERT INTO audit_event(scope_id,actor,request_id,action,detail)
 SELECT scope_id,:'operator',:'change','DOWNLOAD_REVIEWED',
        jsonb_build_object('instance',:'instance','reviewer',:'reviewer','evidence_sha256',:'evidence',
         'approval_sha256',:'approval','decision',:'decision','outcome',outcome,'date',business_date,
         'report_id',report_id,'digest',:'digest','recipient',recipient,'delivery_id',delivery_id,
         'start_event_id',start_event_id,'review_event_id',review_id)
 FROM eligible_download;
UPDATE alert a SET state='CLOSED',closed_at=clock_timestamp(),version=version+1
 FROM eligible_download e WHERE e.scope_id=a.scope_id AND a.object_key=e.delivery_id::text
   AND a.code='DOWNLOAD_UNKNOWN' AND a.closed_at IS NULL
   AND NOT EXISTS(SELECT FROM pending_download p WHERE p.delivery_id=e.delivery_id);
COMMIT;
