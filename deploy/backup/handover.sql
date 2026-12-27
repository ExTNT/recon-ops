-- Only return the number of independently traceable, completed batches.
-- Never log names, account data, transaction records or report content.
WITH observed AS (
 SELECT b.id
 FROM batch b
 JOIN scope s ON s.id=b.scope_id
 JOIN report r ON r.batch_id=b.id
 JOIN candidate c ON c.id=r.candidate_id AND c.batch_id=b.id
 JOIN attempt a ON a.id=c.attempt_id AND a.batch_id=b.id
 WHERE b.id IN (:'batch_one'::bigint,:'batch_two'::bigint)
   AND b.state='PUBLISHED' AND s.mode=:'mode'
   AND a.build=:'release' AND a.state='SUCCEEDED'
   AND r.state IN ('CURRENT','SUPERSEDED') AND c.summary->>'conserved'='true'
   AND r.created_at<=to_timestamp(:'completed'::double precision)
   AND EXISTS (SELECT FROM outbox WHERE report_id=r.id)
   AND NOT EXISTS (SELECT FROM pending_download WHERE report_id=r.id)
   AND NOT EXISTS (
       SELECT FROM outbox o
       LEFT JOIN delivery d ON d.report_id=o.report_id AND d.recipient=o.recipient
       LEFT JOIN receipt x ON x.delivery_id=d.id
       WHERE o.report_id=r.id AND (o.state<>'SENT' OR d.state IS DISTINCT FROM 'ACKED'
          OR x.id IS NULL OR x.created_at IS NULL OR x.created_at>to_timestamp(:'completed'::double precision)))
)
SELECT count(DISTINCT id) FROM observed;
