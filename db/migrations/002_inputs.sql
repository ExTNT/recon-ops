CREATE TABLE expected_delivery(id bigserial PRIMARY KEY,scope_id text NOT NULL,business_date date NOT NULL,source text NOT NULL,
 file_type text NOT NULL DEFAULT 'trades' CHECK(file_type='trades'),rule_id bigint NOT NULL,arrival timestamptz NOT NULL,deadline timestamptz NOT NULL,
 state text NOT NULL DEFAULT 'EXPECTED' CHECK(state IN ('EXPECTED','RECEIVED','VALIDATED','QUARANTINED')),created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(scope_id,source) REFERENCES source,FOREIGN KEY(scope_id,rule_id) REFERENCES rule_version(scope_id,id),UNIQUE(scope_id,business_date,source,file_type));
CREATE TABLE input_manifest(id bigserial PRIMARY KEY,scope_id text NOT NULL,business_date date NOT NULL,source text NOT NULL,source_version int NOT NULL CHECK(source_version>0),
 digest text NOT NULL,archive_key text NOT NULL UNIQUE,manifest jsonb,actor text NOT NULL,
 state text NOT NULL CHECK(state IN ('RECEIVED','VALIDATED','QUARANTINED')),error_code text,part_no int,line bigint,created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(scope_id,source) REFERENCES source,UNIQUE(scope_id,business_date,source,source_version,archive_key));
CREATE UNIQUE INDEX input_accepted ON input_manifest(scope_id,business_date,source,source_version) WHERE state='VALIDATED';
CREATE TABLE input_file(manifest_id bigint REFERENCES input_manifest,part_no int CHECK(part_no>0),name text NOT NULL,digest text NOT NULL,bytes bigint CHECK(bytes>0),records bigint CHECK(records>=0),PRIMARY KEY(manifest_id,part_no));
CREATE TABLE input_snapshot(id bigserial PRIMARY KEY,scope_id text NOT NULL,business_date date NOT NULL,rule_id bigint NOT NULL,
 a bigint NOT NULL REFERENCES input_manifest,b bigint NOT NULL REFERENCES input_manifest,created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(scope_id,rule_id) REFERENCES rule_version(scope_id,id),UNIQUE(scope_id,business_date,a,b,rule_id),UNIQUE(scope_id,business_date,id),CHECK(a<>b));
CREATE TABLE snapshot_file(snapshot_id bigint REFERENCES input_snapshot,source text CHECK(source IN ('A','B')),part_no int,manifest_id bigint NOT NULL,
 PRIMARY KEY(snapshot_id,source,part_no),FOREIGN KEY(manifest_id,part_no) REFERENCES input_file);
CREATE TABLE upload(id bigserial PRIMARY KEY,scope_id text NOT NULL,business_date date NOT NULL,source text NOT NULL,source_version int NOT NULL,name text NOT NULL,
 actor text NOT NULL,digest text NOT NULL,created_at timestamptz DEFAULT now(),FOREIGN KEY(scope_id,source) REFERENCES source,UNIQUE(scope_id,business_date,source,source_version,name));
