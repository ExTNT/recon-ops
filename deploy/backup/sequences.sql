-- Read-only, including on a paused standby. nextval() is not transactional.
-- A restored allocator may have gaps from rollback or WAL replay. Its next
-- value must be usable and strictly beyond every committed row in its table.
WITH positions(entity, highest, upcoming) AS (
  VALUES
    ('config_version', (SELECT max(id) FROM public.config_version),
     (SELECT last_value::numeric + is_called::int FROM public.config_version_id_seq)),
    ('expected_delivery', (SELECT max(id) FROM public.expected_delivery),
     (SELECT last_value::numeric + is_called::int FROM public.expected_delivery_id_seq)),
    ('input_manifest', (SELECT max(id) FROM public.input_manifest),
     (SELECT last_value::numeric + is_called::int FROM public.input_manifest_id_seq)),
    ('input_snapshot', (SELECT max(id) FROM public.input_snapshot),
     (SELECT last_value::numeric + is_called::int FROM public.input_snapshot_id_seq)),
    ('upload', (SELECT max(id) FROM public.upload),
     (SELECT last_value::numeric + is_called::int FROM public.upload_id_seq)),
    ('batch', (SELECT max(id) FROM public.batch),
     (SELECT last_value::numeric + is_called::int FROM public.batch_id_seq)),
    ('attempt', (SELECT max(id) FROM public.attempt),
     (SELECT last_value::numeric + is_called::int FROM public.attempt_id_seq)),
    ('replay_preview', (SELECT max(id) FROM public.replay_preview),
     (SELECT last_value::numeric + is_called::int FROM public.replay_preview_id_seq)),
    ('replay_request', (SELECT max(id) FROM public.replay_request),
     (SELECT last_value::numeric + is_called::int FROM public.replay_request_id_seq)),
    ('candidate', (SELECT max(id) FROM public.candidate),
     (SELECT last_value::numeric + is_called::int FROM public.candidate_id_seq)),
    ('report', (SELECT max(id) FROM public.report),
     (SELECT last_value::numeric + is_called::int FROM public.report_id_seq)),
    ('report_event', (SELECT max(id) FROM public.report_event),
     (SELECT last_value::numeric + is_called::int FROM public.report_event_id_seq)),
    ('withdrawal', (SELECT max(id) FROM public.withdrawal),
     (SELECT last_value::numeric + is_called::int FROM public.withdrawal_id_seq)),
    ('recon_case', (SELECT max(id) FROM public.recon_case),
     (SELECT last_value::numeric + is_called::int FROM public.recon_case_id_seq)),
    ('case_event', (SELECT max(id) FROM public.case_event),
     (SELECT last_value::numeric + is_called::int FROM public.case_event_id_seq)),
    ('approval', (SELECT max(id) FROM public.approval),
     (SELECT last_value::numeric + is_called::int FROM public.approval_id_seq)),
    ('outbox', (SELECT max(id) FROM public.outbox),
     (SELECT last_value::numeric + is_called::int FROM public.outbox_id_seq)),
    ('delivery', (SELECT max(id) FROM public.delivery),
     (SELECT last_value::numeric + is_called::int FROM public.delivery_id_seq)),
    ('receipt', (SELECT max(id) FROM public.receipt),
     (SELECT last_value::numeric + is_called::int FROM public.receipt_id_seq)),
    ('delivery_event', (SELECT max(id) FROM public.delivery_event),
     (SELECT last_value::numeric + is_called::int FROM public.delivery_event_id_seq)),
    ('audit_event', (SELECT max(id) FROM public.audit_event),
     (SELECT last_value::numeric + is_called::int FROM public.audit_event_id_seq)),
    ('alert', (SELECT max(id) FROM public.alert),
     (SELECT last_value::numeric + is_called::int FROM public.alert_id_seq)),
    ('alert_event', (SELECT max(id) FROM public.alert_event),
     (SELECT last_value::numeric + is_called::int FROM public.alert_event_id_seq)),
    ('pending_input', (SELECT max(id) FROM public.pending_input),
     (SELECT last_value::numeric + is_called::int FROM public.pending_input_id_seq))
), allocators AS (
  SELECT c.relname, s.* FROM pg_catalog.pg_sequence s
  JOIN pg_catalog.pg_class c ON c.oid=s.seqrelid
  WHERE c.relnamespace='public'::regnamespace
)
SELECT (SELECT count(*) FROM allocators)=(SELECT count(*) FROM positions)
   AND NOT EXISTS (
    SELECT FROM positions p
    LEFT JOIN allocators s ON s.relname=p.entity||'_id_seq'
    LEFT JOIN pg_catalog.pg_attribute col
      ON col.attrelid=('public.'||p.entity)::regclass AND col.attname='id'
    LEFT JOIN pg_catalog.pg_attrdef d ON d.adrelid=col.attrelid AND d.adnum=col.attnum
    WHERE s.seqrelid IS NULL
       OR s.seqrelid IS DISTINCT FROM pg_get_serial_sequence('public.'||p.entity,'id')::regclass
       OR pg_get_expr(d.adbin,d.adrelid) IS DISTINCT FROM format('nextval(%L::regclass)',s.seqrelid::regclass::text)
       OR s.seqtypid <> 'bigint'::regtype OR s.seqstart<>1 OR s.seqmin<>1
       OR s.seqmax<>9223372036854775807 OR s.seqincrement<>1 OR s.seqcache<>1 OR s.seqcycle
       OR p.upcoming IS NULL OR p.upcoming NOT BETWEEN s.seqmin AND s.seqmax
       OR p.upcoming<=coalesce(p.highest,0)
   );
