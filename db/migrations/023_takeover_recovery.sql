-- Preserve the review rules from 020 and all the automatic proofs from 019.
-- Repeated lease loss needs a new sealed attempt for the current day target.
-- Neither acknowledgment nor a human closing a ticket can supply that proof.
CREATE OR REPLACE VIEW alert_queue AS
    SELECT a.*, (a.state='ACKNOWLEDGED' AND d.frozen IS FALSE
      AND a.code NOT IN ('MISSING','MISSING_CALENDAR','BATCH_OVERDUE','BATCH_AT_RISK','LEASE_LOST','OVERDUE','DOWNLOAD_UNKNOWN')
      AND NOT (a.code IN ('MISSING_PART','MISSING_PREDECESSOR','SOURCE_CHANGED') AND EXISTS(
          SELECT FROM expected_delivery e WHERE e.scope_id=a.scope_id AND e.business_date=a.business_date
            AND NOT e.retired AND e.source=left(a.object_key,1) AND e.state<>'VALIDATED'))
      AND NOT (a.object_key='worker' AND a.code IN ('STORAGE_ERROR','RESOURCE_LIMIT','CANCELLED') AND EXISTS(
          SELECT FROM batch b WHERE b.scope_id=a.scope_id AND b.business_date=a.business_date
              AND b.state IN ('RUNNING','QUEUED')))
      AND NOT EXISTS(SELECT FROM pending_download p WHERE p.scope_id=a.scope_id AND p.business_date=a.business_date)
      AND NOT EXISTS(SELECT FROM outbox o JOIN report r ON r.id=o.report_id
          WHERE r.scope_id=a.scope_id AND r.business_date=a.business_date AND o.state='UNKNOWN')
      AND NOT (a.code='ARTIFACT_UNAVAILABLE' AND EXISTS(SELECT FROM outbox o
          WHERE o.report_id::text=a.object_key AND o.state='PENDING'))) AS reviewable
      FROM alert a LEFT JOIN day_control d USING(scope_id,business_date);

CREATE OR REPLACE FUNCTION check_automatic_recovery() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE
    satisfied boolean;
BEGIN
    satisfied:=CASE
        WHEN NEW.code='MISSING' THEN EXISTS(
            SELECT FROM expected_delivery e WHERE e.scope_id=NEW.scope_id AND e.business_date=NEW.business_date
            AND e.source=split_part(NEW.object_key,'/',1) AND (e.retired OR e.state='VALIDATED'))
        WHEN NEW.code='MISSING_CALENDAR' THEN EXISTS(
            SELECT FROM scope s JOIN calendar_day c ON c.rule_id=s.rule_id
            WHERE s.id=NEW.scope_id AND c.business_date=NEW.business_date AND NEW.object_key='calendar')
        WHEN NEW.code='BATCH_OVERDUE' THEN EXISTS(
            SELECT FROM batch b WHERE b.scope_id=NEW.scope_id AND b.business_date=NEW.business_date
            AND b.id::text=NEW.object_key AND b.state NOT IN ('QUEUED','RUNNING','REVIEW_PENDING'))
        WHEN NEW.code IN ('OVERDUE','DOWNLOAD_UNKNOWN') THEN EXISTS(
            SELECT FROM delivery d JOIN report r ON r.id=d.report_id
            WHERE r.scope_id=NEW.scope_id AND r.business_date=NEW.business_date AND d.id::text=NEW.object_key
            AND CASE WHEN NEW.code='OVERDUE' THEN d.state IN ('FROZEN','ACKED')
                ELSE EXISTS(SELECT FROM download_attempt a WHERE a.delivery_id=d.id)
                     AND NOT EXISTS(SELECT FROM pending_download p WHERE p.delivery_id=d.id) END)
        WHEN NEW.code='ARTIFACT_UNAVAILABLE' THEN EXISTS(
            SELECT FROM outbox o JOIN report r ON r.id=o.report_id
            WHERE r.scope_id=NEW.scope_id AND r.business_date=NEW.business_date
            AND r.id::text=NEW.object_key AND o.state IN ('SENT','FROZEN'))
        WHEN NEW.object_key='worker' AND NEW.code='LEASE_LOST' THEN EXISTS(
            SELECT FROM day_control d JOIN batch b USING(scope_id,business_date)
            JOIN candidate c ON c.batch_id=b.id
            JOIN attempt a ON a.id=c.attempt_id AND a.batch_id=b.id
            WHERE d.scope_id=NEW.scope_id AND d.business_date=NEW.business_date AND b.revision=d.target_revision
            AND b.state='REVIEW_PENDING' AND a.state='SUCCEEDED' AND a.fence_token=b.fence_token
            AND a.created_at>=NEW.last_seen AND a.finished_at>=a.created_at)
        WHEN NEW.object_key='worker' AND NEW.code IN ('STORAGE_ERROR','RESOURCE_LIMIT','CANCELLED') THEN EXISTS(
            SELECT FROM day_control d JOIN batch b USING(scope_id,business_date) JOIN candidate c ON c.batch_id=b.id
            WHERE d.scope_id=NEW.scope_id AND d.business_date=NEW.business_date AND b.revision=d.target_revision
            AND b.state='REVIEW_PENDING')
        WHEN NEW.code IN ('MISSING_PREDECESSOR','MISSING_PART','SOURCE_CHANGED','STORAGE_ERROR','RESOURCE_LIMIT') THEN EXISTS(
            SELECT FROM input_manifest m WHERE m.scope_id=NEW.scope_id AND m.business_date=NEW.business_date
            AND m.source||m.source_version::text=split_part(NEW.object_key,'/',1)
            AND m.state IN ('VALIDATED','QUARANTINED'))
        ELSE false END;
    IF satisfied IS NOT TRUE THEN
        RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='automatic recovery lacks object evidence';
    END IF;
    RETURN NULL;
END
$$;
