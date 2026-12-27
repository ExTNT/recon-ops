-- One statement gives a consistent snapshot of work and delivery state.
-- Keep identifiers for reconciliation. Do not write recipients or trade keys.
WITH entries AS (
 SELECT 'report' AS kind, id::text AS object_id, state,
        jsonb_build_array(batch_id,candidate_id,version,scope_id,business_date) AS details
   FROM report
 UNION ALL SELECT 'receipt',id::text,'ACKED',jsonb_build_array(delivery_id,extract(epoch FROM created_at)) FROM receipt
 UNION ALL SELECT 'delivery',id::text,state,jsonb_build_array(report_id,recipient,extract(epoch FROM deadline)) FROM delivery
 UNION ALL SELECT 'outbox',id::text,state,jsonb_build_array(report_id,recipient,event_type,tries) FROM outbox
 UNION ALL SELECT 'current',scope_id||':'||business_date,coalesce(current_report_id::text,'-'),
                  jsonb_build_array(target_revision,frozen,version) FROM day_control
 UNION ALL SELECT 'batch',id::text,state,
                  jsonb_build_array(scope_id,business_date,revision,snapshot_id,fence_token,version,error_code) FROM batch
 UNION ALL SELECT 'attempt',id::text,state,
                  jsonb_build_array(batch_id,attempt_no,fence_token,build,error_code) FROM attempt
 UNION ALL SELECT 'candidate',id::text,'SEALED',summary FROM candidate
)
SELECT kind,object_id,state,encode(sha256(convert_to(details::text,'UTF8')),'hex')
  FROM entries ORDER BY kind COLLATE "C",object_id COLLATE "C",state COLLATE "C";
