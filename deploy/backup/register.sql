-- Publish only after sealing and syncing the directory and latest pointer.
-- The restore marker is sampled by point.sql and predates copying the files.
INSERT INTO recovery_point(point_key, instance_id, release_version, marker_at)
SELECT :'point', instance_id, :'release', to_timestamp(:'epoch'::bigint)
  FROM system_gate WHERE instance_id = :'instance'
RETURNING point_key;
