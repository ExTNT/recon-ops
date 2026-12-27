BEGIN;
SET LOCAL lock_timeout='5s';
SELECT 1 FROM system_gate FOR UPDATE;
-- A zero-row decision must abort, including a stale repeat or a mismatched instance.
CREATE TEMP TABLE decision(accepted boolean NOT NULL CHECK(accepted)) ON COMMIT DROP;
WITH reviewed AS (
 UPDATE day_control d SET frozen=false,version=version+1
 WHERE d.scope_id=:'scope' AND d.business_date=:'day'::date AND d.frozen AND d.version=:'version'::bigint
 AND EXISTS(SELECT FROM system_gate WHERE instance_id=:'instance' AND frozen)
 AND NOT EXISTS(SELECT FROM outbox WHERE state='UNKNOWN')
 AND NOT EXISTS(SELECT FROM pending_download)
 AND NOT EXISTS(SELECT FROM attempt WHERE state='RUNNING' AND lease_until>clock_timestamp())
 RETURNING d.scope_id,d.business_date,d.version,d.reason
), logged AS (
 INSERT INTO audit_event(scope_id,actor,request_id,action,detail)
 SELECT scope_id,'maintenance',:'change','DAY_REVIEWED',jsonb_build_object('reason',reason,'date',business_date,'version',version)
 FROM reviewed RETURNING id
)
INSERT INTO decision SELECT count(*)=1 FROM logged;
UPDATE batch SET state='CANCELLED',version=version+1
 WHERE scope_id=:'scope' AND business_date=:'day'::date AND state IN ('RUNNING','QUEUED','REVIEW_PENDING');
UPDATE attempt a SET state='CANCELLED',finished_at=clock_timestamp() FROM batch b
 WHERE a.batch_id=b.id AND a.state='RUNNING' AND b.scope_id=:'scope' AND b.business_date=:'day'::date AND b.state='CANCELLED';
COMMIT;
