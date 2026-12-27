-- The source records and report index cannot change between the inventory and the WAL marker.
-- file_references is the release's read-only references.sql, never operator input.
BEGIN;
SET LOCAL lock_timeout='5s';
LOCK TABLE candidate,input_manifest,upload,alert IN SHARE MODE;
:file_references
SELECT 'point',floor(extract(epoch from clock_timestamp()))::bigint,pg_walfile_name(pg_create_restore_point(:'point'));
COMMIT;
