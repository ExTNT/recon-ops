BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='30s';
-- The gate serializes maintenance approvals, including repeats after a later UNKNOWN.
SELECT 1 FROM system_gate FOR UPDATE;
SELECT 1 FROM scope WHERE id=:'scope' FOR SHARE;
SELECT 1 FROM day_control WHERE scope_id=:'scope' AND current_report_id=:'report_id'::bigint FOR UPDATE;
SELECT 1 FROM report WHERE id=:'report_id'::bigint AND scope_id=:'scope' FOR UPDATE;
SELECT 1 FROM outbox WHERE id=:'outbox_id'::bigint FOR UPDATE;
SELECT 1 FROM delivery WHERE report_id=:'report_id'::bigint AND recipient=:'recipient' FOR UPDATE;
-- Reject stale or incomplete decisions with a constraint violation, rolling back every write.
CREATE TEMP TABLE outbox_decision(accepted boolean NOT NULL CHECK(accepted)) ON COMMIT DROP;
WITH reviewed AS (
 UPDATE outbox o
 SET state=CASE WHEN :'decision'='NO_DELIVERY' THEN 'PENDING' ELSE 'SENT' END,
     next_at=CASE WHEN :'decision'='NO_DELIVERY' THEN clock_timestamp() ELSE o.next_at END
 FROM report r JOIN day_control d ON d.current_report_id=r.id
    AND d.scope_id=r.scope_id AND d.business_date=r.business_date
 JOIN scope s ON s.id=r.scope_id
 WHERE o.id=:'outbox_id'::bigint AND o.report_id=:'report_id'::bigint AND o.report_id=r.id
   AND o.recipient=:'recipient' AND o.event_type='REPORT' AND o.state='UNKNOWN'
   AND o.tries=:'tries'::int AND o.tries>=0
   AND r.scope_id=:'scope' AND r.state='CURRENT' AND d.frozen AND s.mode<>'SHADOW'
   AND EXISTS(SELECT FROM system_gate WHERE frozen AND instance_id=:'instance')
   AND NOT EXISTS(SELECT FROM attempt WHERE state='RUNNING' AND lease_until>clock_timestamp())
   AND NOT EXISTS(SELECT FROM audit_event WHERE action='OUTBOX_REVIEWED' AND request_id=:'change')
   AND btrim(:'change')<>'' AND btrim(:'evidence')<>'' AND btrim(:'operator')<>''
   AND btrim(:'reviewer')<>'' AND :'operator'<>:'reviewer'
   AND (
    (:'decision'='NO_DELIVERY' AND s.enabled
      AND NOT EXISTS(SELECT FROM delivery WHERE report_id=o.report_id AND recipient=o.recipient)
      AND EXISTS(SELECT FROM role_grant g JOIN principal p ON p.username=g.username
           WHERE g.scope_id=r.scope_id AND g.username=o.recipient AND g.role='RECIPIENT' AND p.enabled
           FOR SHARE OF g,p))
    OR (:'decision'='ALREADY_AVAILABLE' AND EXISTS(
      SELECT FROM delivery l WHERE l.report_id=o.report_id AND l.recipient=o.recipient
        AND l.state IN ('AVAILABLE','OVERDUE','ACKED')
        AND (l.state='ACKED')=EXISTS(SELECT FROM receipt WHERE delivery_id=l.id)))
   )
 RETURNING o.id,o.report_id,o.recipient,o.tries,o.state,r.scope_id,r.business_date
), logged AS (
 INSERT INTO audit_event(scope_id,actor,request_id,action,detail)
 SELECT scope_id,:'operator',:'change','OUTBOX_REVIEWED',
        jsonb_build_object('instance',:'instance','reviewer',:'reviewer','evidence',:'evidence',
                           'decision',:'decision','date',business_date,'report_id',report_id,
                           'outbox_id',id,'recipient',recipient,'tries',tries,'previous_state','UNKNOWN','state',state)
 FROM reviewed RETURNING id
)
INSERT INTO outbox_decision SELECT count(*)=1 FROM logged;
COMMIT;
