CREATE TABLE recon_case(id bigserial PRIMARY KEY,scope_id text NOT NULL,business_date date NOT NULL,key text NOT NULL,kind text NOT NULL,reasons text[] NOT NULL,
 state text NOT NULL DEFAULT 'OPEN' CHECK(state IN ('OPEN','ASSIGNED','SUBMITTED','CLOSED','REOPENED','DISAPPEARED')),assignee text,submitter text,
 version bigint NOT NULL DEFAULT 1,due timestamptz NOT NULL,created_at timestamptz DEFAULT now(),UNIQUE(scope_id,business_date,key,kind,reasons));
CREATE INDEX case_owner ON recon_case(scope_id,assignee,state,due,id);
CREATE TABLE case_occurrence(case_id bigint REFERENCES recon_case,attempt_id bigint,key text NOT NULL,PRIMARY KEY(case_id,attempt_id),FOREIGN KEY(attempt_id,key) REFERENCES stage_diff);
CREATE INDEX by_attempt ON case_occurrence(attempt_id,case_id);
CREATE TABLE case_event(id bigserial PRIMARY KEY,case_id bigint NOT NULL REFERENCES recon_case,actor text NOT NULL,action text NOT NULL,reason text NOT NULL,version bigint NOT NULL,created_at timestamptz DEFAULT now());
CREATE TABLE approval(id bigserial PRIMARY KEY,scope_id text NOT NULL REFERENCES scope,object_type text NOT NULL,object_id bigint NOT NULL,action text NOT NULL,
 digest text NOT NULL,version bigint NOT NULL,reviewer text NOT NULL,reason text NOT NULL,created_at timestamptz DEFAULT now(),UNIQUE(object_type,object_id,action,digest,version,reviewer));
