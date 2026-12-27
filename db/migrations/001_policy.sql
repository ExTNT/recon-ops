CREATE TABLE system_gate(
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 instance_id text NOT NULL UNIQUE, boot_id text NOT NULL, frozen boolean NOT NULL DEFAULT true,
 reason text NOT NULL DEFAULT 'INITIAL', version bigint NOT NULL DEFAULT 1);
CREATE TABLE scope(id text PRIMARY KEY CHECK(id ~ '^[A-Za-z0-9_-]{3,64}$'),
 mode text NOT NULL CHECK(mode IN ('TEST','PRODUCTION','SHADOW')),enabled boolean NOT NULL DEFAULT false,
 rule_id bigint, version bigint NOT NULL DEFAULT 1);
CREATE TABLE source(scope_id text REFERENCES scope, source text CHECK(source IN ('A','B')), PRIMARY KEY(scope_id,source));
CREATE TABLE config_version(
 id bigserial PRIMARY KEY,scope_id text NOT NULL REFERENCES scope,config jsonb,grant_change jsonb,
 reason text NOT NULL,actor text NOT NULL,version bigint NOT NULL,state text NOT NULL DEFAULT 'PENDING' CHECK(state IN ('PENDING','APPROVED','REJECTED')),
 created_at timestamptz NOT NULL DEFAULT now(),CHECK((config IS NULL)<>(grant_change IS NULL)));
CREATE TABLE rule_version(id bigint PRIMARY KEY REFERENCES config_version, scope_id text NOT NULL REFERENCES scope, config jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),UNIQUE(scope_id,id));
ALTER TABLE scope ADD FOREIGN KEY(id,rule_id) REFERENCES rule_version(scope_id,id);
CREATE TABLE calendar_day(rule_id bigint REFERENCES rule_version,business_date date,kind text NOT NULL,PRIMARY KEY(rule_id,business_date));
