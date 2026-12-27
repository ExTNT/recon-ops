-- One durable identity for each streamed ZIP. X-Request-ID may be reused by
-- a client, so only the primary key of DOWNLOAD_STARTED identifies a stream.
CREATE TABLE download_attempt (
    start_event_id bigint PRIMARY KEY REFERENCES delivery_event,
    delivery_id bigint NOT NULL REFERENCES delivery,
    request_id text,
    boot_id text,
    opened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    outcome text NOT NULL DEFAULT 'IN_PROGRESS' CHECK (outcome IN ('IN_PROGRESS','COMPLETE','UNKNOWN','LEGACY')),
    terminal_event_id bigint UNIQUE REFERENCES delivery_event,
    confirmation_id bigint REFERENCES delivery_event,
    review_event_id bigint UNIQUE REFERENCES delivery_event,
    CHECK ((outcome='LEGACY' AND request_id IS NULL AND boot_id IS NULL)
        OR (outcome<>'LEGACY' AND request_id IS NOT NULL AND boot_id IS NOT NULL
            AND length(request_id) BETWEEN 1 AND 128 AND length(boot_id)>0)),
    CHECK ((outcome IN ('COMPLETE','UNKNOWN')) = (terminal_event_id IS NOT NULL)),
    CHECK (confirmation_id IS NULL OR outcome='UNKNOWN'),
    CHECK (review_event_id IS NULL OR outcome<>'COMPLETE'),
    CHECK (num_nonnulls(confirmation_id,review_event_id)<=1)
);
CREATE INDEX pending_download_by_delivery ON download_attempt(delivery_id,opened_at)
    WHERE outcome<>'COMPLETE' AND confirmation_id IS NULL AND review_event_id IS NULL;
CREATE VIEW pending_download AS
    SELECT a.start_event_id,a.delivery_id,d.report_id,r.scope_id,r.business_date,d.recipient,a.outcome,a.opened_at
    FROM download_attempt a JOIN delivery d ON d.id=a.delivery_id JOIN report r ON r.id=d.report_id
    WHERE a.outcome<>'COMPLETE' AND a.confirmation_id IS NULL AND a.review_event_id IS NULL;
-- Older releases did not pair individual start and end events. Preserve all
-- existing events and flag the delivery as a whole, without guessing which
-- concurrent request was interrupted or inventing a clock/boot identifier.
WITH history AS (
    SELECT delivery_id,min(id) AS first_event,min(created_at) AS first_seen,
           count(*) FILTER (WHERE action='DOWNLOAD_STARTED') AS starts,
           count(*) FILTER (WHERE action IN ('DOWNLOAD','DOWNLOAD_UNKNOWN')) AS ends,
           max(id) FILTER (WHERE action='DOWNLOAD_UNKNOWN') AS last_failure,
           max(id) FILTER (WHERE action='ACKED') AS last_ack
    FROM delivery_event WHERE action IN ('DOWNLOAD_STARTED','DOWNLOAD','DOWNLOAD_UNKNOWN','ACKED')
    GROUP BY delivery_id
)
INSERT INTO download_attempt(start_event_id,delivery_id,outcome,opened_at)
SELECT first_event,delivery_id,'LEGACY',first_seen FROM history
 WHERE starts<>ends OR last_failure>coalesce(last_ack,0);
CREATE FUNCTION protect_download() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE valid boolean;
BEGIN
    IF TG_OP='INSERT' THEN
        valid:=NEW.outcome='IN_PROGRESS' AND NEW.review_event_id IS NULL AND EXISTS(
            SELECT FROM delivery_event e JOIN delivery d ON d.id=e.delivery_id
             WHERE e.id=NEW.start_event_id AND d.id=NEW.delivery_id
               AND e.action='DOWNLOAD_STARTED' AND e.actor=d.recipient);
    ELSIF TG_OP='UPDATE' AND OLD.outcome<>'COMPLETE' AND OLD.confirmation_id IS NULL AND OLD.review_event_id IS NULL
       AND (OLD.start_event_id,OLD.delivery_id,OLD.request_id,OLD.boot_id,OLD.opened_at)
         IS NOT DISTINCT FROM (NEW.start_event_id,NEW.delivery_id,NEW.request_id,NEW.boot_id,NEW.opened_at) THEN
        IF OLD.outcome='IN_PROGRESS' AND NEW.outcome IN ('COMPLETE','UNKNOWN') AND
           NEW.confirmation_id IS NULL AND NEW.review_event_id IS NULL THEN
            valid:=EXISTS(SELECT FROM delivery_event e JOIN delivery d ON d.id=e.delivery_id
                 WHERE e.id=NEW.terminal_event_id AND e.id>NEW.start_event_id AND d.id=NEW.delivery_id
                   AND e.actor=d.recipient AND e.action=CASE WHEN NEW.outcome='COMPLETE' THEN 'DOWNLOAD' ELSE 'DOWNLOAD_UNKNOWN' END);
        ELSIF OLD.outcome=NEW.outcome AND OLD.terminal_event_id IS NOT DISTINCT FROM NEW.terminal_event_id THEN
            IF NEW.confirmation_id IS NOT NULL THEN
                valid:=EXISTS(SELECT FROM delivery_event e JOIN delivery d ON d.id=e.delivery_id
                    JOIN receipt r ON r.delivery_id=d.id
                    WHERE e.id=NEW.confirmation_id AND e.id>OLD.terminal_event_id AND d.id=NEW.delivery_id
                      AND e.actor=d.recipient AND e.action='ACKED' AND d.state='ACKED');
            ELSIF NEW.review_event_id IS NOT NULL THEN
                valid:=EXISTS(SELECT FROM delivery_event e WHERE e.id=NEW.review_event_id
                    AND e.delivery_id=NEW.delivery_id AND e.id>coalesce(OLD.terminal_event_id,OLD.start_event_id)
                    AND e.action='DOWNLOAD_REVIEWED');
            END IF;
        END IF;
    END IF;
    IF valid IS NOT TRUE THEN
        RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='invalid download transition';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER download_transition BEFORE INSERT OR UPDATE OR DELETE ON download_attempt
    FOR EACH ROW EXECUTE FUNCTION protect_download();
-- Events allocate their IDs before the attempt references them. Check the
-- reverse link at commit so that a missing second write cannot be accepted.
CREATE FUNCTION require_download_attempt() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
    IF NOT EXISTS (SELECT FROM download_attempt a WHERE a.delivery_id=NEW.delivery_id AND
        ((NEW.action='DOWNLOAD_STARTED' AND a.start_event_id=NEW.id AND a.outcome<>'LEGACY')
          OR (NEW.action IN ('DOWNLOAD','DOWNLOAD_UNKNOWN') AND a.terminal_event_id=NEW.id)
          OR (NEW.action='DOWNLOAD_REVIEWED' AND a.review_event_id=NEW.id))) THEN
        RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='unpaired download event';
    END IF;
    RETURN NULL;
END
$$;
CREATE CONSTRAINT TRIGGER download_pair AFTER INSERT ON delivery_event
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    WHEN (NEW.action IN ('DOWNLOAD_STARTED','DOWNLOAD','DOWNLOAD_UNKNOWN','DOWNLOAD_REVIEWED'))
    EXECUTE FUNCTION require_download_attempt();
GRANT SELECT ON download_attempt TO recon_app,recon_backup;
GRANT SELECT ON pending_download TO recon_read,recon_app,recon_backup;
GRANT INSERT(start_event_id,delivery_id,request_id,boot_id) ON download_attempt TO recon_app;
GRANT UPDATE(outcome,terminal_event_id,confirmation_id) ON download_attempt TO recon_app;
