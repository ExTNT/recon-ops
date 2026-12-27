SELECT count(*) FROM day_control d LEFT JOIN report r ON d.current_report_id=r.id
 WHERE d.current_report_id IS NOT NULL AND (r.id IS NULL OR r.state<>'CURRENT' OR r.scope_id<>d.scope_id OR r.business_date<>d.business_date);
SELECT count(*) FROM report r WHERE r.state='CURRENT' AND NOT EXISTS (SELECT 1 FROM day_control d WHERE d.current_report_id=r.id);
SELECT count(*) FROM receipt r JOIN delivery d ON d.id=r.delivery_id WHERE d.state<>'ACKED';
SELECT count(*) FROM delivery d WHERE d.state='ACKED' AND NOT EXISTS(SELECT 1 FROM receipt r WHERE r.delivery_id=d.id);
SELECT count(*) FROM report r LEFT JOIN candidate c ON c.id=r.candidate_id WHERE c.id IS NULL OR NOT (c.summary->>'conserved')::boolean;
SELECT count(*) FROM outbox WHERE state='UNKNOWN';
