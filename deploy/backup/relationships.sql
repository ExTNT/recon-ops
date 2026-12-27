-- Full read-only check for the isolated copy. A killed worker may have
-- partial, non-visible chunks. Only sealed attempts count toward a summary.
WITH differences AS (
  SELECT c.id,
    count(*) FILTER (WHERE f.kind='D') AS different,
    count(*) FILTER (WHERE f.kind='L') AS only_a,
    count(*) FILTER (WHERE f.kind='R') AS only_b,
    count(*) FILTER (WHERE f.key IS NOT NULL AND
      (i.id IS NULL OR (i.scope_id,i.business_date,i.key,i.kind,i.reasons)
       IS DISTINCT FROM (b.scope_id,b.business_date,f.key,f.kind,f.reasons))) AS broken
  FROM candidate c JOIN batch b ON b.id=c.batch_id
  LEFT JOIN stage_diff f ON f.attempt_id=c.attempt_id
  LEFT JOIN case_occurrence o ON o.attempt_id=f.attempt_id AND o.key=f.key
  LEFT JOIN recon_case i ON i.id=o.case_id
  GROUP BY c.id
), history AS (
  -- The first version is created with the identity. Every human action
  -- increments that version exactly once, even across report revisions.
  SELECT e.*, 1+row_number() OVER (PARTITION BY case_id ORDER BY id) AS applied
    FROM case_event e
)
SELECT NOT EXISTS (
  SELECT FROM candidate c JOIN differences d USING(id)
    JOIN attempt a ON a.id=c.attempt_id
   WHERE a.state<>'SUCCEEDED' OR d.broken<>0 OR a.progress<>d.different+d.only_a+d.only_b
      OR NOT candidate_totals_valid(c.batch_id,c.attempt_id,c.summary)
      OR (c.summary->>'different')::bigint IS DISTINCT FROM d.different
      OR (c.summary->>'only_a')::bigint IS DISTINCT FROM d.only_a
      OR (c.summary->>'only_b')::bigint IS DISTINCT FROM d.only_b
      OR (c.summary->>'matched') IS NULL OR (c.summary->>'matched')::bigint<0
      OR (c.summary->>'count_a')::bigint IS DISTINCT FROM (c.summary->>'matched')::bigint+d.different+d.only_a
      OR (c.summary->>'count_b')::bigint IS DISTINCT FROM (c.summary->>'matched')::bigint+d.different+d.only_b
) AND NOT EXISTS (
  SELECT FROM report r JOIN candidate c ON c.id=r.candidate_id
   WHERE (SELECT count(*) FROM approval p WHERE p.object_type='candidate' AND p.object_id=c.id
           AND p.action='PUBLISHED' AND p.scope_id=r.scope_id AND p.digest=c.digest AND p.version=c.version)<>1
) AND NOT EXISTS (
  SELECT FROM delivery d
   WHERE NOT EXISTS (SELECT FROM outbox o WHERE o.report_id=d.report_id AND o.recipient=d.recipient
                      AND o.event_type='REPORT' AND o.state='SENT')
      OR (d.state='ACKED') IS DISTINCT FROM EXISTS (SELECT FROM receipt x WHERE x.delivery_id=d.id)
      OR (d.state='ACKED' AND (
        NOT EXISTS (SELECT FROM delivery_event e WHERE e.delivery_id=d.id AND e.action='DOWNLOAD' AND e.actor=d.recipient)
        OR NOT EXISTS (SELECT FROM delivery_event e WHERE e.delivery_id=d.id AND e.action='ACKED' AND e.actor=d.recipient)))
) AND NOT EXISTS (
  -- A pending transfer may be restored for review. Its event chain must
  -- still be attributable to the same report and recipient.
  SELECT FROM download_attempt a JOIN delivery d ON d.id=a.delivery_id
   JOIN report r ON r.id=d.report_id JOIN candidate c ON c.id=r.candidate_id
   LEFT JOIN delivery_event s ON s.id=a.start_event_id
   LEFT JOIN delivery_event t ON t.id=a.terminal_event_id
   LEFT JOIN delivery_event x ON x.id=a.confirmation_id
   LEFT JOIN delivery_event v ON v.id=a.review_event_id
   WHERE s.delivery_id IS DISTINCT FROM d.id
      OR (a.outcome<>'LEGACY' AND (s.actor,s.action) IS DISTINCT FROM (d.recipient,'DOWNLOAD_STARTED'::text))
      OR (a.terminal_event_id IS NOT NULL AND (t.id<=s.id OR
          (t.delivery_id,t.actor,t.action) IS DISTINCT FROM
          (d.id,d.recipient,CASE a.outcome WHEN 'COMPLETE' THEN 'DOWNLOAD' ELSE 'DOWNLOAD_UNKNOWN' END)))
      OR (a.confirmation_id IS NOT NULL AND (x.id<=t.id OR d.state<>'ACKED' OR
          (x.delivery_id,x.actor,x.action) IS DISTINCT FROM (d.id,d.recipient,'ACKED'::text)))
      OR (a.review_event_id IS NOT NULL AND
          (v.id<=coalesce(t.id,s.id) OR (v.delivery_id,v.action) IS DISTINCT FROM (d.id,'DOWNLOAD_REVIEWED'::text)
           OR NOT EXISTS (SELECT FROM audit_event e WHERE e.action='DOWNLOAD_REVIEWED'
             AND e.scope_id=r.scope_id AND e.actor=v.actor AND e.detail @> jsonb_build_object(
             'start_event_id',s.id,'review_event_id',v.id,'delivery_id',d.id,'report_id',d.report_id,
             'outcome',a.outcome,'recipient',d.recipient,'digest',c.digest))))
) AND NOT EXISTS (
  SELECT FROM outbox o JOIN report r ON r.id=o.report_id JOIN scope s ON s.id=r.scope_id
   WHERE s.mode='SHADOW'
      OR (o.state='SENT' AND o.event_type='REPORT'
          AND NOT EXISTS (SELECT FROM delivery d WHERE d.report_id=o.report_id AND d.recipient=o.recipient))
) AND NOT EXISTS (
  -- Detect loss of entire histories, including the last event of a case.
  SELECT FROM (SELECT id,version FROM recon_case WHERE version>1) c
    FULL JOIN (SELECT case_id,max(applied) AS last_version FROM history GROUP BY case_id) h
    ON h.case_id=c.id
    WHERE c.version IS DISTINCT FROM h.last_version
) AND NOT EXISTS (
  -- COPY into an empty replacement runs before triggers are installed.
  -- Check the original chain independently before any writer can open.
  SELECT FROM history e JOIN recon_case c ON c.id=e.case_id
    LEFT JOIN report r ON r.id=e.report_id
    LEFT JOIN batch b ON b.id=r.batch_id
    LEFT JOIN case_event p ON p.case_id=e.case_id AND p.row_version=e.row_version-1
    WHERE (e.row_version IS NULL AND num_nonnulls(e.report_id,e.revision,e.previous_state,e.result_state,
              e.previous_assignee,e.assignee,e.previous_submitter,e.submitter)>0)
       OR (e.row_version IS NOT NULL AND (
           e.row_version<>e.applied OR e.result_state IS NULL OR e.previous_state IS NULL
           OR (c.scope_id,c.business_date,e.revision) IS DISTINCT FROM (r.scope_id,r.business_date,b.revision)
           OR (e.row_version=c.version AND (e.result_state,e.assignee,e.submitter,e.revision)
               IS DISTINCT FROM (c.state,c.assignee,c.submitter,c.handled_revision))
           OR (p.id IS NOT NULL AND (
              p.id>=e.id OR p.revision>e.revision OR p.version>=e.version
              OR (p.assignee,p.submitter) IS DISTINCT FROM (e.previous_assignee,e.previous_submitter)
              OR (p.report_id=e.report_id AND p.result_state IS DISTINCT FROM e.previous_state)))))
) AND NOT EXISTS (
  -- Legacy acknowledgment times and unobserved recovery times remain null.
  -- Each new reminder has a unique, gap-free sequence number per incident.
  SELECT FROM alert a
    LEFT JOIN alert_event first_seen ON first_seen.alert_id=a.id AND first_seen.event_type='OPEN'
    LEFT JOIN alert_event claim ON claim.alert_id=a.id AND claim.event_type='ACKNOWLEDGED'
    LEFT JOIN alert_event recovery ON recovery.alert_id=a.id AND recovery.event_type='RECOVERED'
    LEFT JOIN alert_event closed ON closed.alert_id=a.id AND closed.event_type='CLOSED'
    LEFT JOIN alert_event last_note ON last_note.alert_id=a.id AND last_note.event_type='REMINDER'
         AND last_note.reminder_no=a.reminder_count
    LEFT JOIN (SELECT alert_id,count(*) AS reminders,max(reminder_no) AS highest FROM alert_event
               WHERE event_type='REMINDER' GROUP BY alert_id) n ON n.alert_id=a.id
  WHERE first_seen.id IS NULL OR first_seen.occurred_at IS DISTINCT FROM a.created_at
     OR (claim.id IS NOT NULL)<>(a.actor IS NOT NULL)
     OR (claim.actor,claim.occurred_at) IS DISTINCT FROM (a.actor,a.acknowledged_at)
     OR (closed.id IS NOT NULL)<>(a.closed_at IS NOT NULL)
     OR (closed.actor,closed.occurred_at) IS DISTINCT FROM (a.resolved_by,a.closed_at)
     OR (recovery.id IS NOT NULL)<>(a.closed_at IS NOT NULL AND NOT coalesce(closed.legacy,false))
     OR (recovery.actor,recovery.occurred_at) IS DISTINCT FROM (a.resolved_by,a.recovered_at)
     OR coalesce(n.reminders,0)<>a.reminder_count OR coalesce(n.highest,0)<>a.reminder_count
     OR last_note.occurred_at IS DISTINCT FROM a.last_reminded_at
     OR (a.resolved_by IS NOT NULL AND NOT EXISTS (SELECT FROM approval p
          WHERE p.object_type='alert' AND p.object_id=a.id AND p.scope_id=a.scope_id
            AND p.action='RESOLVED' AND p.reviewer=a.resolved_by AND p.version=a.version-1))
) AND NOT EXISTS (
  SELECT FROM attempt a LEFT JOIN checked_attempt_cases v ON v.attempt_id=a.id
   WHERE a.new_cases<>coalesce(v.new_cases,0)
) AND NOT EXISTS (
  SELECT FROM day_control d LEFT JOIN checked_day_cases v USING(scope_id,business_date)
   WHERE d.published_cases<>coalesce(v.published_cases,0)
      OR d.closed_cases<>coalesce(v.closed_cases,0)
);
