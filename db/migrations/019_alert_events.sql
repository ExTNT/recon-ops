-- Keep ownership separate from recovery. Reminders must not invalidate an
-- operator's version or update the last time the detector saw the fault.
ALTER TABLE alert
    ADD COLUMN acknowledged_at timestamptz,
    ADD COLUMN recovered_at timestamptz,
    ADD COLUMN resolved_by text,
    ADD COLUMN last_reminded_at timestamptz,
    ADD COLUMN reminder_count integer NOT NULL DEFAULT 0 CHECK(reminder_count>=0),
    ADD CONSTRAINT valid_alert_state CHECK(state IN ('OPEN','ACKNOWLEDGED','CLOSED')
        AND ((state='CLOSED')=(closed_at IS NOT NULL))
        AND ((state<>'ACKNOWLEDGED') OR actor IS NOT NULL)
        AND ((reminder_count=0)=(last_reminded_at IS NULL)));
CREATE INDEX alert_due ON alert((coalesce(last_reminded_at,created_at)),id) WHERE closed_at IS NULL;
CREATE TABLE alert_event(
    id bigserial PRIMARY KEY,
    alert_id bigint NOT NULL REFERENCES alert,
    event_type text NOT NULL CHECK(event_type IN ('OPEN','ACKNOWLEDGED','REMINDER','RECOVERED','CLOSED')),
    occurred_at timestamptz,
    actor text,
    legacy boolean NOT NULL DEFAULT false,
    reminder_no integer NOT NULL DEFAULT 0,
    UNIQUE(alert_id,event_type,reminder_no),
    CHECK ((event_type='REMINDER' AND reminder_no>0) OR (event_type<>'REMINDER' AND reminder_no=0)),
    CHECK (legacy OR occurred_at IS NOT NULL)
);
CREATE INDEX alert_timeline ON alert_event(alert_id,id);
-- Original timestamps for legacy acknowledgments and recovery are unknown.
-- Preserve known facts without assigning them the migration time.
INSERT INTO alert_event(alert_id,event_type,occurred_at,actor,legacy)
    SELECT id,'OPEN',created_at,NULL,true FROM alert ORDER BY id;
INSERT INTO alert_event(alert_id,event_type,occurred_at,actor,legacy)
    SELECT id,'ACKNOWLEDGED',NULL,actor,true FROM alert WHERE actor IS NOT NULL ORDER BY id;
INSERT INTO alert_event(alert_id,event_type,occurred_at,actor,legacy)
    SELECT id,'CLOSED',closed_at,NULL,true FROM alert WHERE closed_at IS NOT NULL ORDER BY id;
CREATE TRIGGER append_only BEFORE DELETE OR UPDATE ON alert_event
    FOR EACH ROW EXECUTE FUNCTION immutable_history();
-- Only a current, independently reviewed incident may use manual closure.
-- A receipt, missing delivery, scan backlog or interrupted transfer has a
-- specific authoritative resolution and cannot be waived by an operator.
CREATE VIEW alert_queue AS
    SELECT a.*, (a.state='ACKNOWLEDGED' AND d.frozen IS FALSE
      AND a.code NOT IN ('MISSING','MISSING_CALENDAR','BATCH_OVERDUE','OVERDUE','DOWNLOAD_UNKNOWN')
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
CREATE FUNCTION check_alert_transition() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE
    at_time timestamptz:=clock_timestamp();
BEGIN
    IF TG_OP='INSERT' THEN
        IF NEW.state<>'OPEN' OR NEW.version<>1 OR NEW.reminder_count<>0 OR NEW.created_at IS NULL
            OR num_nonnulls(NEW.actor,NEW.closed_at,NEW.acknowledged_at,NEW.recovered_at,
                             NEW.last_reminded_at,NEW.resolved_by)<>0 THEN
            RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid initial alert';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.closed_at IS NOT NULL OR
       (NEW.id,NEW.scope_id,NEW.business_date,NEW.object_key,NEW.code,NEW.created_at,
        NEW.acknowledged_at,NEW.recovered_at,NEW.last_reminded_at)
        IS DISTINCT FROM
       (OLD.id,OLD.scope_id,OLD.business_date,OLD.object_key,OLD.code,OLD.created_at,
        OLD.acknowledged_at,OLD.recovered_at,OLD.last_reminded_at) THEN
        RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='immutable alert identity or history';
    END IF;
    IF NEW.state<>OLD.state THEN
        IF NEW.reminder_count<>OLD.reminder_count OR NEW.last_seen IS DISTINCT FROM OLD.last_seen THEN
            RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='mixed alert change';
        END IF;
        NEW.version:=OLD.version+1;
        IF NEW.state='ACKNOWLEDGED' AND OLD.state='OPEN' AND NEW.actor IS NOT NULL AND NEW.resolved_by IS NULL THEN
            NEW.acknowledged_at:=at_time;
        ELSIF NEW.state='CLOSED' AND NEW.actor IS NOT DISTINCT FROM OLD.actor THEN
            IF NEW.resolved_by IS NOT NULL AND NOT EXISTS(
                SELECT FROM alert_queue a JOIN approval p
                  ON p.object_type='alert' AND p.object_id=a.id AND p.scope_id=a.scope_id
                JOIN principal x ON x.username=p.reviewer JOIN principal y ON y.username=a.actor
                JOIN role_grant g ON g.scope_id=a.scope_id AND g.username=p.reviewer AND g.role='REVIEWER'
                WHERE a.id=OLD.id AND a.reviewable AND p.action='RESOLVED'
                    AND p.version=OLD.version AND p.reviewer=NEW.resolved_by
                    AND lower(x.person)<>lower(y.person) AND x.enabled) THEN
                RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='independent incident review required';
            END IF;
            NEW.recovered_at:=at_time;
            NEW.closed_at:=at_time;
        ELSE
            RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid alert transition';
        END IF;
    ELSE
        IF (NEW.actor,NEW.version,NEW.resolved_by) IS DISTINCT FROM (OLD.actor,OLD.version,OLD.resolved_by) THEN
            RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid alert owner change';
        END IF;
        IF NEW.reminder_count<>OLD.reminder_count THEN
            IF NEW.reminder_count<>OLD.reminder_count+1 OR NEW.last_seen IS DISTINCT FROM OLD.last_seen
               OR coalesce(OLD.last_reminded_at,OLD.created_at)>at_time-interval '30 minutes' THEN
                RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid reminder interval';
            END IF;
            NEW.last_reminded_at:=at_time;
        END IF;
        NEW.last_seen:=greatest(NEW.last_seen,OLD.last_seen);
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER check_alert BEFORE INSERT OR UPDATE ON alert
    FOR EACH ROW EXECUTE FUNCTION check_alert_transition();
-- A detector must prove a corresponding change on this exact object.
-- Intake and dispatch update their evidence later in the same transaction,
-- so check the committed outcome after all statements, including CTEs.
CREATE FUNCTION check_automatic_recovery() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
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
CREATE CONSTRAINT TRIGGER verify_automatic_recovery AFTER UPDATE OF state ON alert
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.state='CLOSED' AND NEW.resolved_by IS NULL)
    EXECUTE FUNCTION check_automatic_recovery();
REVOKE EXECUTE ON FUNCTION check_automatic_recovery() FROM PUBLIC;
-- Only this trigger writes the event journal. The application cannot insert
-- or change history even when it holds the right to claim an alert.
CREATE FUNCTION record_alert_transition() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
    IF TG_OP='INSERT' THEN
        INSERT INTO public.alert_event(alert_id,event_type,occurred_at) VALUES(NEW.id,'OPEN',NEW.created_at);
    ELSIF NEW.state='CLOSED' THEN
        INSERT INTO public.alert_event(alert_id,event_type,occurred_at,actor)
            VALUES(NEW.id,'RECOVERED',NEW.recovered_at,NEW.resolved_by),(NEW.id,'CLOSED',NEW.closed_at,NEW.resolved_by);
    ELSIF OLD.state<>NEW.state THEN
        INSERT INTO public.alert_event(alert_id,event_type,occurred_at,actor)
            VALUES(NEW.id,'ACKNOWLEDGED',NEW.acknowledged_at,NEW.actor);
    ELSIF OLD.reminder_count<>NEW.reminder_count THEN
        INSERT INTO public.alert_event(alert_id,event_type,occurred_at,actor,reminder_no)
            VALUES(NEW.id,'REMINDER',NEW.last_reminded_at,NEW.actor,NEW.reminder_count);
    END IF;
    RETURN NULL;
END
$$;
CREATE TRIGGER record_alert AFTER INSERT OR UPDATE ON alert
    FOR EACH ROW EXECUTE FUNCTION record_alert_transition();
REVOKE EXECUTE ON FUNCTION check_alert_transition(),record_alert_transition() FROM PUBLIC;
GRANT SELECT ON alert_event,alert_queue TO recon_app,recon_backup;
