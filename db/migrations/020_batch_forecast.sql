-- Last observation for each batch. A projection never authorizes work.
-- Keep the original risk and its resolution separately in immutable audit.
CREATE TABLE batch_forecast(
    batch_id bigint PRIMARY KEY REFERENCES batch,
    batch_version bigint NOT NULL CHECK(batch_version>0),
    observed_at timestamptz NOT NULL,
    build text NOT NULL,
    input_rows bigint NOT NULL CHECK(input_rows>=0),
    sample_count int NOT NULL CHECK(sample_count BETWEEN 0 AND 20),
    history_rows bigint NOT NULL CHECK(history_rows>=0),
    history_us bigint NOT NULL CHECK(history_us>=0),
    floor_us bigint NOT NULL CHECK(floor_us>=0),
    projected_at timestamptz,
    beyond_window boolean NOT NULL,
    status text NOT NULL CHECK(status IN ('NO_HISTORY','ON_TIME','AT_RISK','OUT_OF_WINDOW','OVERDUE')),
    CHECK((sample_count=0 AND history_rows=0 AND history_us=0 AND floor_us=0
           AND status IN ('NO_HISTORY','OVERDUE') AND NOT beyond_window AND projected_at IS NULL)
       OR (sample_count>0 AND history_rows>0 AND history_us>=floor_us AND floor_us>0
           AND status<>'NO_HISTORY' AND beyond_window=(projected_at IS NULL))),
    CHECK(projected_at IS NULL OR (projected_at>observed_at AND projected_at<=observed_at+interval '720 hours')),
    CHECK(status<>'OUT_OF_WINDOW' OR beyond_window),
    CHECK(status<>'ON_TIME' OR NOT beyond_window)
);
CREATE INDEX recent_service ON attempt(build,finished_at DESC,id DESC)
    WHERE state='SUCCEEDED' AND finished_at>created_at;
CREATE INDEX forecast_work ON batch(id) WHERE state IN ('QUEUED','RUNNING');
CREATE INDEX recent_forecast ON batch_forecast(observed_at) WHERE status IN ('AT_RISK','OVERDUE');
GRANT SELECT ON batch_forecast TO recon_app,recon_backup;
GRANT INSERT,UPDATE ON batch_forecast TO recon_app;
-- Risk follows the processing queue, unlike an overdue alert which also
-- covers a candidate waiting for independent review.
CREATE OR REPLACE VIEW alert_queue AS
    SELECT a.*, (a.state='ACKNOWLEDGED' AND d.frozen IS FALSE
      AND a.code NOT IN ('MISSING','MISSING_CALENDAR','BATCH_OVERDUE','BATCH_AT_RISK','OVERDUE','DOWNLOAD_UNKNOWN')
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
-- Keep the previous checks on every existing reason. A forecast may recover
-- only on positive evidence, never just because a sample went stale.
DROP TRIGGER verify_automatic_recovery ON alert;
CREATE CONSTRAINT TRIGGER verify_automatic_recovery AFTER UPDATE OF state ON alert
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN
        (NEW.state='CLOSED' AND NEW.resolved_by IS NULL AND NEW.code<>'BATCH_AT_RISK')
    EXECUTE FUNCTION check_automatic_recovery();
CREATE FUNCTION check_forecast_alert() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE
    b batch%ROWTYPE;
    f batch_forecast%ROWTYPE;
    current_sample boolean;
BEGIN
    SELECT * INTO b FROM batch WHERE scope_id=NEW.scope_id AND business_date=NEW.business_date
        AND id::text=NEW.object_key;
    IF NOT FOUND OR NEW.resolved_by IS NOT NULL THEN
        RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='forecast needs the original batch';
    END IF;
    SELECT * INTO f FROM batch_forecast WHERE batch_id=b.id;
    current_sample:=FOUND AND f.batch_version=b.version AND f.observed_at BETWEEN
        transaction_timestamp() AND clock_timestamp();
    IF NEW.state='OPEN' THEN
        IF NOT current_sample OR b.state NOT IN ('QUEUED','RUNNING') OR NOT (f.status='AT_RISK'
            AND b.deadline>=f.observed_at AND CASE WHEN f.beyond_window THEN b.deadline<=f.observed_at+interval '720 hours'
                ELSE b.deadline<f.projected_at END) THEN
            RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='forecast cannot establish a deadline breach';
        END IF;
    ELSIF NEW.state='CLOSED' THEN
        IF b.state IN ('QUEUED','RUNNING') AND NOT (
            (current_sample AND f.status='ON_TIME' AND f.projected_at<=b.deadline)
            OR EXISTS(SELECT FROM alert a WHERE a.scope_id=b.scope_id AND a.business_date=b.business_date
                AND a.object_key=NEW.object_key AND a.code='BATCH_OVERDUE' AND a.closed_at IS NULL
                AND b.deadline<clock_timestamp())) THEN
            RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='missing deadline recovery or escalation';
        END IF;
    ELSE
        RETURN NULL;
    END IF;
    INSERT INTO audit_event(scope_id,actor,request_id,action,detail)
        VALUES(NEW.scope_id,'dispatch',gen_random_uuid()::text,'BATCH_AT_RISK_'||NEW.state,
            jsonb_build_object('alert_id',NEW.id,'batch_id',b.id,'business_date',b.business_date,
                'revision',b.revision,'batch_state',b.state,'deadline',b.deadline,
                'forecast',to_jsonb(f)-'history_rows'-'history_us'-'floor_us'));
    RETURN NULL;
END
$$;
CREATE CONSTRAINT TRIGGER verify_forecast_alert AFTER INSERT OR UPDATE OF state ON alert
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.code='BATCH_AT_RISK')
    EXECUTE FUNCTION check_forecast_alert();
REVOKE EXECUTE ON FUNCTION check_forecast_alert() FROM PUBLIC;
