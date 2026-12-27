CREATE TABLE stage_diff(attempt_id bigint REFERENCES attempt,key text,kind text NOT NULL CHECK(kind IN ('D','L','R')),reasons text[] NOT NULL,
 a jsonb,b jsonb,PRIMARY KEY(attempt_id,key),CHECK((kind='R')=(a IS NULL) AND (kind='L')=(b IS NULL)));
CREATE TABLE control_total(attempt_id bigint REFERENCES attempt,unit text,amount_a numeric(38,0) NOT NULL,amount_b numeric(38,0) NOT NULL,delta numeric(38,0) NOT NULL,PRIMARY KEY(attempt_id,unit),CHECK(amount_a-amount_b=delta));
CREATE TABLE candidate(id bigserial PRIMARY KEY,batch_id bigint NOT NULL,attempt_id bigint NOT NULL UNIQUE,artifact text NOT NULL UNIQUE,digest text NOT NULL,content_digest text NOT NULL,
 summary jsonb NOT NULL CHECK(summary->>'conserved'='true'),version bigint NOT NULL,expected_current_report_id bigint NOT NULL,created_at timestamptz DEFAULT now(),
 FOREIGN KEY(batch_id,attempt_id) REFERENCES attempt(batch_id,id),UNIQUE(batch_id,id));
CREATE TABLE report(id bigserial PRIMARY KEY,scope_id text NOT NULL,business_date date NOT NULL,batch_id bigint NOT NULL UNIQUE,candidate_id bigint NOT NULL UNIQUE,
 state text NOT NULL DEFAULT 'CURRENT' CHECK(state IN ('CURRENT','WITHDRAWN','SUPERSEDED')),version bigint NOT NULL DEFAULT 1,created_at timestamptz DEFAULT now(),
 FOREIGN KEY(scope_id,business_date,batch_id) REFERENCES batch(scope_id,business_date,id),FOREIGN KEY(batch_id,candidate_id) REFERENCES candidate(batch_id,id),UNIQUE(scope_id,business_date,id));
CREATE UNIQUE INDEX official ON report(scope_id,business_date) WHERE state='CURRENT';
ALTER TABLE day_control ADD FOREIGN KEY(scope_id,business_date,current_report_id) REFERENCES report(scope_id,business_date,id);
CREATE TABLE report_event(id bigserial PRIMARY KEY,report_id bigint NOT NULL REFERENCES report,action text NOT NULL,actor text NOT NULL,reason text NOT NULL,created_at timestamptz DEFAULT now());
CREATE TABLE withdrawal(id bigserial PRIMARY KEY,scope_id text NOT NULL,business_date date NOT NULL,report_id bigint NOT NULL REFERENCES report,
 actor text NOT NULL,reason text NOT NULL,version bigint NOT NULL,state text NOT NULL DEFAULT 'PENDING',created_at timestamptz DEFAULT now());
CREATE UNIQUE INDEX pending_withdrawal ON withdrawal(report_id) WHERE state='PENDING';
