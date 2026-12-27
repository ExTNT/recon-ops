CREATE TABLE principal(username text PRIMARY KEY,person text NOT NULL,hash text NOT NULL,enabled boolean NOT NULL DEFAULT true,failures int DEFAULT 0,locked_until timestamptz);
CREATE TABLE role_grant(username text REFERENCES principal,scope_id text REFERENCES scope,role text CHECK(role IN ('ADMIN','OPS','HANDLER','REVIEWER','RECIPIENT','AUDITOR','SOURCE_A','SOURCE_B')),PRIMARY KEY(username,scope_id,role));
CREATE TABLE session(token_hash text PRIMARY KEY,username text NOT NULL REFERENCES principal,expires_at timestamptz NOT NULL,revoked boolean NOT NULL DEFAULT false);
CREATE INDEX session_expiry ON session(expires_at);
CREATE TABLE api_idempotency(actor text,scope_id text,operation text,key text,digest text NOT NULL,request_id text NOT NULL,response jsonb NOT NULL,status int NOT NULL,created_at timestamptz DEFAULT now(),
 PRIMARY KEY(actor,scope_id,operation,key),UNIQUE(actor,request_id));
CREATE TABLE audit_event(id bigserial PRIMARY KEY,scope_id text,actor text NOT NULL,request_id text NOT NULL,action text NOT NULL,detail jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX audit_scope ON audit_event(scope_id,id DESC);
CREATE FUNCTION immutable_history() RETURNS trigger LANGUAGE plpgsql AS $$BEGIN RAISE EXCEPTION 'immutable history'; END$$;
DO $$ DECLARE n text; BEGIN
 FOREACH n IN ARRAY ARRAY['audit_event','approval','rule_version','calendar_day','receipt','delivery_event','report_event','case_event','input_file','input_snapshot','snapshot_file','candidate','stage_diff','control_total','case_occurrence'] LOOP
 EXECUTE format('CREATE TRIGGER append_only BEFORE DELETE OR UPDATE ON %I FOR EACH ROW EXECUTE FUNCTION immutable_history()',n); END LOOP;END$$;
CREATE TABLE alert(id bigserial PRIMARY KEY,scope_id text NOT NULL REFERENCES scope,business_date date NOT NULL,code text NOT NULL,object_key text NOT NULL,
 state text NOT NULL DEFAULT 'OPEN',version bigint NOT NULL DEFAULT 1,actor text,created_at timestamptz DEFAULT now(),last_seen timestamptz DEFAULT now(),closed_at timestamptz);
CREATE UNIQUE INDEX ongoing ON alert(scope_id,business_date,code,object_key) WHERE closed_at IS NULL;
CREATE INDEX list_batch ON batch(scope_id,id DESC);
CREATE INDEX list_alert ON alert(scope_id,id DESC);
CREATE INDEX list_case ON recon_case(scope_id,id DESC);
CREATE INDEX list_report ON report(scope_id,id DESC);
CREATE INDEX list_input ON input_manifest(scope_id,id DESC);
GRANT USAGE ON SCHEMA public TO recon_app,recon_read,recon_backup;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO recon_app,recon_backup;
GRANT SELECT ON system_gate,schema_migration,scan_cursor,day_control,batch,attempt,alert,report,outbox,delivery,receipt TO recon_read;
GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO recon_app;
GRANT INSERT ON config_version,rule_version,calendar_day,expected_delivery,input_manifest,input_file,input_snapshot,snapshot_file,upload,scan_cursor,day_control,batch,attempt,replay_preview,replay_request,stage_diff,control_total,candidate,report,report_event,withdrawal,recon_case,case_occurrence,case_event,approval,outbox,delivery,receipt,delivery_event,role_grant,session,api_idempotency,audit_event,alert TO recon_app;
GRANT UPDATE ON scope,config_version,expected_delivery,input_manifest,scan_cursor,day_control,batch,attempt,replay_request,report,withdrawal,recon_case,outbox,delivery,session,alert TO recon_app;
GRANT UPDATE(failures,locked_until) ON principal TO recon_app;
GRANT DELETE ON role_grant TO recon_app;
GRANT UPDATE(reason) ON system_gate TO recon_app;
