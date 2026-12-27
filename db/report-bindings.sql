-- One identity projection for approval, delivery, boot and recovery.
-- Use the build recorded on the attempt, including after an upgrade.
SELECT c.id AS candidate_id,b.scope_id,
       jsonb_build_object(
           'scope_id',b.scope_id,'business_date',to_char(b.business_date,'YYYY-MM-DD'),
           'revision',b.revision,'attempt_id',a.id::text,'build',a.build,
           'snapshot_id',s.id::text,'rule_version',s.rule_id::text,
           'digest_a',ma.digest,'digest_b',mb.digest,'artifact',c.artifact,
           'digest',c.digest,'content_digest',c.content_digest,'summary',c.summary,
           'controls_valid',candidate_totals_valid(c.batch_id,c.attempt_id,c.summary)
       ) AS binding
FROM candidate c
JOIN batch b ON c.batch_id=b.id
JOIN attempt a ON a.id=c.attempt_id AND a.batch_id=b.id
JOIN input_snapshot s ON s.id=b.snapshot_id
JOIN input_manifest ma ON ma.id=s.a
JOIN input_manifest mb ON mb.id=s.b
