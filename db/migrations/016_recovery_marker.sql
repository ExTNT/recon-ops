-- Earlier installations recorded only the time at which a copy finished.
-- Keep that history. Its WAL timestamp and provenance are unknown.
ALTER TABLE recovery_point
    ADD COLUMN instance_id text,
    ADD COLUMN release_version text,
    ADD COLUMN marker_at timestamptz,
    ADD CONSTRAINT recovery_point_provenance CHECK (
        num_nonnulls(instance_id, release_version, marker_at) = 0 OR
        (num_nonnulls(instance_id, release_version, marker_at) = 3 AND
         instance_id ~ '^[A-Za-z0-9_-]{3,64}$' AND
         release_version ~ '^[0-9]+[.][0-9]+[.][0-9]+(-[a-zA-Z0-9.-]+)?$' AND
         isfinite(marker_at) AND marker_at <= created_at AND marker_at >= timestamptz '1970-01-01 00:00:01+00')
    );
CREATE INDEX recovery_point_dashboard
    ON recovery_point(instance_id, release_version, created_at DESC, point_key DESC)
    WHERE marker_at IS NOT NULL;
