-- Source file identities only accelerate discovery. The sealed archive key,
-- immutable bytes and PostgreSQL registration remain authoritative.
CREATE TABLE ingest_cursor (
    scope_id text NOT NULL,
    business_date date NOT NULL,
    source text NOT NULL,
    source_version int NOT NULL CHECK (source_version > 0),
    channel text NOT NULL CHECK (channel IN ('inbox','uploads')),
    stamp text NOT NULL CHECK (stamp ~ '^[0-9a-f]{64}$'),
    names jsonb NOT NULL CHECK (jsonb_typeof(names)='array'),
    archive_key text NOT NULL REFERENCES input_manifest(archive_key),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (scope_id, business_date, source, source_version, channel),
    FOREIGN KEY (scope_id,source) REFERENCES source
);
GRANT SELECT, INSERT, UPDATE ON ingest_cursor TO recon_app;
GRANT SELECT ON ingest_cursor TO recon_backup;
