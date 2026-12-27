-- The dashboard must not rescan all approved trade rows on each request.
-- A staged identity contributes only when its candidate is published for
-- the first time. An old unsuccessful attempt is not a previous appearance.
ALTER TABLE attempt ADD COLUMN new_cases bigint NOT NULL DEFAULT 0
    CHECK (new_cases>=0 AND new_cases<=progress);
ALTER TABLE day_control
    ADD COLUMN published_cases bigint NOT NULL DEFAULT 0,
    ADD COLUMN closed_cases bigint NOT NULL DEFAULT 0,
    ADD CHECK (closed_cases>=0 AND closed_cases<=published_cases);
-- These views independently derive the counters for upgrade and isolated
-- restore checks. They are never read by the publication or dashboard path.
CREATE VIEW checked_attempt_cases AS
    WITH occurrence AS (
        SELECT o.attempt_id, b.revision,
               min(b.revision) FILTER (WHERE r.id IS NOT NULL) OVER (PARTITION BY o.case_id) AS first_revision
          FROM case_occurrence o JOIN attempt a ON a.id=o.attempt_id
          JOIN batch b ON b.id=a.batch_id
          LEFT JOIN candidate k ON k.attempt_id=o.attempt_id
          LEFT JOIN report r ON r.candidate_id=k.id
    )
    SELECT attempt_id,
           count(*) FILTER (WHERE first_revision IS NULL OR revision<=first_revision) AS new_cases
      FROM occurrence GROUP BY attempt_id;
CREATE VIEW checked_day_cases AS
    WITH identities AS (
        SELECT DISTINCT o.case_id
          FROM report r JOIN candidate k ON k.id=r.candidate_id
          JOIN case_occurrence o ON o.attempt_id=k.attempt_id
    )
    SELECT c.scope_id,c.business_date,count(*) AS published_cases,
           count(*) FILTER (WHERE c.state='CLOSED' AND c.handled_revision>=b.revision) AS closed_cases
      FROM identities i JOIN recon_case c ON c.id=i.case_id
      JOIN day_control d USING(scope_id,business_date)
      LEFT JOIN report r ON r.id=d.current_report_id
      LEFT JOIN batch b ON b.id=r.batch_id
     GROUP BY c.scope_id,c.business_date;
GRANT SELECT ON checked_attempt_cases,checked_day_cases TO recon_app,recon_backup;
UPDATE attempt a SET new_cases=v.new_cases
  FROM checked_attempt_cases v WHERE v.attempt_id=a.id AND v.new_cases>0;
UPDATE day_control d SET published_cases=v.published_cases,closed_cases=v.closed_cases
  FROM checked_day_cases v WHERE v.scope_id=d.scope_id AND v.business_date=d.business_date;
-- Assigned, submitted and closed states cannot be inferred from an older
-- revision. Limit the index to the cases which have had manual work.
CREATE INDEX case_manual_state ON recon_case(scope_id,state,id DESC)
    WHERE state IN ('ASSIGNED','SUBMITTED','CLOSED','REOPENED');
