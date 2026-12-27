ALTER TABLE recon_case ADD COLUMN handled_revision int NOT NULL DEFAULT 0;
-- A case can have many staged occurrences, but only an approved report counts.
CREATE VIEW case_work AS
 SELECT c.id,c.scope_id,c.business_date,c.key,c.kind,c.reasons,c.assignee,c.submitter,c.created_at,c.due,
 c.version+d.version AS version,c.version AS row_version,x.revision,x.report_id,f.a,f.b,
 CASE WHEN x.revision < curr.revision AND c.handled_revision < curr.revision THEN 'DISAPPEARED'
 WHEN x.revision=curr.revision AND x.revision>c.handled_revision AND
 (c.state IN ('DISAPPEARED','CLOSED') OR (x.previous IS NOT NULL AND x.previous<>curr.previous)) THEN 'REOPENED'
 ELSE c.state END AS state,curr.revision AS current_revision
 FROM recon_case c JOIN day_control d USING(scope_id,business_date)
 JOIN LATERAL (SELECT b.revision,(SELECT max(b0.revision) FROM batch b0 JOIN report r0 ON r0.batch_id=b0.id WHERE b0.scope_id=b.scope_id AND b0.business_date=b.business_date AND b0.revision<b.revision) AS previous FROM report r JOIN batch b ON b.id=r.batch_id WHERE r.id=d.current_report_id) curr ON true
 JOIN LATERAL (SELECT b.revision,r.id AS report_id,o.attempt_id,lead(b.revision) OVER(ORDER BY b.revision DESC) AS previous FROM case_occurrence o JOIN candidate k ON k.attempt_id=o.attempt_id JOIN report r ON r.candidate_id=k.id JOIN batch b ON b.id=k.batch_id WHERE o.case_id=c.id ORDER BY b.revision DESC LIMIT 1) x ON true
 JOIN stage_diff f ON f.attempt_id=x.attempt_id AND f.key=c.key;
GRANT SELECT ON case_work TO recon_app;
