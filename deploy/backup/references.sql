-- This query is shared by the WAL marker, restart check and isolated restore.
-- A malformed declaration cannot be trusted to describe quarantined bytes.
SELECT CASE WHEN state='VALIDATED' THEN 'archive' ELSE 'quarantine' END AS kind,
       archive_key AS file_key,digest FROM input_manifest
UNION ALL
SELECT 'reports',artifact,digest FROM candidate
UNION ALL
SELECT 'uploads',concat_ws('/',scope_id,to_char(business_date,'YYYY-MM-DD'),source,source_version,name),digest
  FROM upload
UNION ALL
SELECT DISTINCT 'uploads','conflict-'||split_part(object_key,'/',2),split_part(object_key,'/',2)
  FROM alert WHERE code='VERSION_CONFLICT' AND object_key ~ '^[AB][1-9][0-9]*/[a-f0-9]{64}$'
ORDER BY kind,file_key,digest;
