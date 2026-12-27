-- The source records and report index cannot change between the inventory and the WAL marker.
BEGIN;
SET LOCAL lock_timeout='5s';
LOCK TABLE candidate,input_manifest IN SHARE MODE;
SELECT 'archive',archive_key,digest FROM input_manifest WHERE state='VALIDATED' ORDER BY id;
SELECT 'reports',artifact,digest FROM candidate ORDER BY id;
SELECT 'point',extract(epoch from clock_timestamp())::bigint,pg_walfile_name(pg_create_restore_point(:'point'));
COMMIT;
