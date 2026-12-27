CREATE TABLE scan_cursor(scope_id text PRIMARY KEY REFERENCES scope,watermark date,scan_at timestamptz);
CREATE TABLE day_control(scope_id text REFERENCES scope,business_date date,target_revision int NOT NULL DEFAULT 0,current_report_id bigint,
 frozen boolean NOT NULL DEFAULT false,reason text,version bigint NOT NULL DEFAULT 1,PRIMARY KEY(scope_id,business_date));
CREATE TABLE batch(id bigserial PRIMARY KEY,scope_id text NOT NULL,business_date date NOT NULL,revision int NOT NULL CHECK(revision>0),snapshot_id bigint NOT NULL,
 state text NOT NULL DEFAULT 'QUEUED' CHECK(state IN ('QUEUED','RUNNING','FAILED','REVIEW_PENDING','PUBLISHED','REJECTED','SUPERSEDED','CANCELLED')),
 fence_token bigint NOT NULL DEFAULT 0,deadline timestamptz NOT NULL,available_at timestamptz DEFAULT now(),created_at timestamptz DEFAULT now(),actor text NOT NULL,reason text NOT NULL,
 error_code text,version bigint NOT NULL DEFAULT 1,UNIQUE(scope_id,business_date,revision),UNIQUE(scope_id,business_date,id),
 FOREIGN KEY(scope_id,business_date) REFERENCES day_control,FOREIGN KEY(scope_id,business_date,snapshot_id) REFERENCES input_snapshot(scope_id,business_date,id));
CREATE INDEX queue ON batch(available_at,deadline,id) WHERE state='QUEUED';
CREATE TABLE attempt(id bigserial PRIMARY KEY,batch_id bigint NOT NULL REFERENCES batch,attempt_no int NOT NULL,fence_token bigint NOT NULL,
 state text NOT NULL CHECK(state IN ('RUNNING','FAILED','LEASE_LOST','CANCELLED','SUCCEEDED')),created_at timestamptz NOT NULL DEFAULT now(),
 heartbeat_at timestamptz DEFAULT now(),lease_until timestamptz NOT NULL,progress bigint DEFAULT 0,build text NOT NULL,error_code text,finished_at timestamptz,
 UNIQUE(batch_id,attempt_no),UNIQUE(batch_id,id),UNIQUE(batch_id,fence_token));
CREATE UNIQUE INDEX active_attempt ON attempt(batch_id) WHERE state='RUNNING';
CREATE INDEX expired ON attempt(lease_until) WHERE state='RUNNING';
CREATE TABLE replay_preview(id bigserial PRIMARY KEY,scope_id text NOT NULL,business_date date NOT NULL,mode text NOT NULL CHECK(mode IN ('CORRECTION','RETRY')),
 snapshot_id bigint NOT NULL,version bigint NOT NULL,actor text NOT NULL,expected_current_report_id bigint NOT NULL,created_at timestamptz DEFAULT now(),
 FOREIGN KEY(scope_id,business_date,snapshot_id) REFERENCES input_snapshot(scope_id,business_date,id));
CREATE TABLE replay_request(id bigserial PRIMARY KEY,scope_id text NOT NULL,business_date date NOT NULL,preview_id bigint NOT NULL UNIQUE REFERENCES replay_preview,
 actor text NOT NULL,reason text NOT NULL,version bigint NOT NULL,state text NOT NULL DEFAULT 'PENDING',created_at timestamptz DEFAULT now());
