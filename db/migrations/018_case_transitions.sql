-- Historical events record the actor, not the target of a dispatch. Leave
-- every missing historical field null. For new entries the database captures
-- the current publication, which can differ from the last occurrence.
ALTER TABLE case_event
    ADD COLUMN report_id bigint REFERENCES report,
    ADD COLUMN revision integer,
    ADD COLUMN row_version bigint,
    ADD COLUMN previous_state text,
    ADD COLUMN result_state text,
    ADD COLUMN previous_assignee text,
    ADD COLUMN assignee text,
    ADD COLUMN previous_submitter text,
    ADD COLUMN submitter text;
CREATE UNIQUE INDEX case_transition ON case_event(case_id,row_version) WHERE row_version IS NOT NULL;
-- Serialize on the day as publication does. Read the effective state before
-- the row changes, including automatic disappearance or reopening.
CREATE FUNCTION capture_case_transition() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE
    prior record;
    valid boolean;
BEGIN
    SELECT w.state,w.assignee,w.submitter,w.current_revision,w.version,w.row_version,d.current_report_id
      INTO prior FROM case_work w JOIN day_control d USING(scope_id,business_date)
      WHERE w.id=NEW.case_id FOR UPDATE OF d;
    IF NOT FOUND OR prior.version IS DISTINCT FROM NEW.version THEN
        RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='case event requires current publication and version';
    END IF;
    NEW.report_id:=prior.current_report_id;
    NEW.revision:=prior.current_revision;
    NEW.row_version:=prior.row_version+1;
    NEW.previous_state:=prior.state;
    NEW.previous_assignee:=prior.assignee;
    NEW.previous_submitter:=prior.submitter;
    valid:=CASE NEW.action
        WHEN 'ASSIGN' THEN prior.state IN ('OPEN','ASSIGNED','REOPENED')
            AND NEW.result_state='ASSIGNED' AND length(NEW.assignee)>0
        WHEN 'SUBMIT' THEN prior.state='ASSIGNED' AND prior.assignee=NEW.actor AND NEW.result_state='SUBMITTED'
        WHEN 'RETURN' THEN prior.state IN ('SUBMITTED','DISAPPEARED')
            AND NEW.result_state=CASE WHEN prior.assignee IS NULL THEN 'OPEN' ELSE 'ASSIGNED' END
        WHEN 'CLOSE' THEN prior.state IN ('SUBMITTED','DISAPPEARED') AND NEW.result_state='CLOSED'
        WHEN 'REOPEN' THEN prior.state='CLOSED' AND NEW.result_state='REOPENED'
        WHEN 'COMMENT' THEN NEW.result_state=prior.state
        ELSE false END;
    IF valid IS NOT TRUE OR (NEW.action<>'ASSIGN' AND NEW.assignee IS DISTINCT FROM prior.assignee)
       OR NEW.submitter IS DISTINCT FROM (CASE WHEN NEW.action='SUBMIT' THEN NEW.actor ELSE prior.submitter END) THEN
        RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid case transition';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER capture_transition BEFORE INSERT ON case_event
    FOR EACH ROW EXECUTE FUNCTION capture_case_transition();
-- Each row version can only be applied once. The event precedes the update
-- in one transaction. Both directions of this relation must hold at commit.
CREATE FUNCTION match_case_transition() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
    IF (OLD.id,OLD.scope_id,OLD.business_date,OLD.key,OLD.kind,OLD.reasons,OLD.created_at,OLD.due)
          IS DISTINCT FROM (NEW.id,NEW.scope_id,NEW.business_date,NEW.key,NEW.kind,NEW.reasons,NEW.created_at,NEW.due)
       OR NEW.version<>OLD.version+1 OR NOT EXISTS(
           SELECT FROM case_event e JOIN day_control d
             ON d.scope_id=NEW.scope_id AND d.business_date=NEW.business_date
           WHERE e.case_id=NEW.id AND e.row_version=NEW.version AND e.report_id=d.current_report_id
             AND e.version=OLD.version+d.version AND e.revision=NEW.handled_revision
             AND e.result_state=NEW.state AND e.assignee IS NOT DISTINCT FROM NEW.assignee
             AND e.submitter IS NOT DISTINCT FROM NEW.submitter
             AND e.previous_assignee IS NOT DISTINCT FROM OLD.assignee
             AND e.previous_submitter IS NOT DISTINCT FROM OLD.submitter) THEN
        RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='case update requires matching event';
    END IF;
    RETURN NULL;
END
$$;
CREATE TRIGGER match_transition AFTER UPDATE ON recon_case
    FOR EACH ROW EXECUTE FUNCTION match_case_transition();
CREATE FUNCTION require_case_update() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
    IF NOT EXISTS (SELECT FROM recon_case WHERE id=NEW.case_id AND version>=NEW.row_version) THEN
        RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='case event requires matching update';
    END IF;
    RETURN NULL;
END
$$;
CREATE CONSTRAINT TRIGGER applied_transition AFTER INSERT ON case_event
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION require_case_update();
REVOKE EXECUTE ON FUNCTION capture_case_transition(),match_case_transition(),require_case_update() FROM PUBLIC;
