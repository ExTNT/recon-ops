GRANT SELECT(id,summary) ON candidate TO recon_read;
-- Prevent accidental linking of a snapshot to an unvalidated or foreign side.
CREATE FUNCTION check_snapshot() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NOT EXISTS (SELECT FROM input_manifest a,input_manifest b
  WHERE a.id=NEW.a AND b.id=NEW.b AND a.source='A' AND b.source='B'
  AND a.scope_id=NEW.scope_id AND b.scope_id=NEW.scope_id
  AND a.business_date=NEW.business_date AND b.business_date=NEW.business_date
  AND a.state='VALIDATED' AND b.state='VALIDATED') THEN
  RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='unverified input snapshot';
 END IF;
 RETURN NEW;
END$$;
CREATE TRIGGER snapshot_identity BEFORE INSERT ON input_snapshot FOR EACH ROW EXECUTE FUNCTION check_snapshot();
CREATE FUNCTION check_snapshot_part() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NOT EXISTS(SELECT FROM input_snapshot s WHERE s.id=NEW.snapshot_id
  AND NEW.manifest_id=CASE WHEN NEW.source='A' THEN s.a ELSE s.b END) THEN
  RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='snapshot part source mismatch';
 END IF;
 RETURN NEW;
END$$;
CREATE TRIGGER snapshot_part BEFORE INSERT ON snapshot_file FOR EACH ROW EXECUTE FUNCTION check_snapshot_part();
ALTER TABLE candidate ADD CONSTRAINT verify_summary CHECK(summary ? 'conserved' AND jsonb_typeof(summary->'conserved')='boolean');
ALTER TABLE expected_delivery ADD COLUMN retired boolean NOT NULL DEFAULT false;
CREATE INDEX active_expected ON expected_delivery(scope_id,business_date,source) WHERE NOT retired;
CREATE INDEX lookup_candidate ON candidate(batch_id);
CREATE INDEX lookup_report ON report(scope_id,business_date,id);
CREATE INDEX request_history ON replay_request(scope_id,id);
CREATE INDEX list_decisions ON config_version(scope_id,id);
CREATE INDEX list_manifest_parts ON input_file(manifest_id,name);
CREATE INDEX historical_claims ON delivery_event(delivery_id,action,created_at);
CREATE INDEX case_history ON case_event(case_id,id);
CREATE INDEX per_day_revision ON batch(scope_id,business_date,revision DESC) INCLUDE(id);
