-- Current delivery observations are advisory. They never satisfy an expected
-- delivery, authorize a snapshot or stand in for archive registration.
CREATE FUNCTION valid_missing_parts(numbers integer[],maximum integer) RETURNS boolean
    LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $$
    SELECT numbers=ARRAY(SELECT DISTINCT n FROM unnest(numbers) n WHERE n BETWEEN 1 AND maximum ORDER BY n)
$$;
CREATE TABLE pending_input(
    id bigserial PRIMARY KEY,
    scope_id text NOT NULL,
    business_date date NOT NULL,
    source text NOT NULL,
    source_version int NOT NULL CHECK(source_version>0),
    channel text NOT NULL CHECK(channel IN ('inbox','uploads')),
    state text NOT NULL CHECK(state IN ('WAITING_MANIFEST','PENDING_SCAN','WAITING_PARTS','WAITING_PREDECESSOR')),
    observed_parts int NOT NULL CHECK(observed_parts>=0),
    manifest_present boolean NOT NULL,
    part_count int CHECK(part_count BETWEEN 1 AND 1000),
    missing_parts int[] NOT NULL DEFAULT '{}',
    observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(scope_id,business_date,source,source_version,channel),
    FOREIGN KEY(scope_id,source) REFERENCES source,
    CHECK(manifest_present=(state<>'WAITING_MANIFEST')),
    CHECK((part_count IS NULL AND state IN ('WAITING_MANIFEST','PENDING_SCAN') AND cardinality(missing_parts)=0)
       OR (part_count IS NOT NULL AND state IN ('WAITING_PARTS','WAITING_PREDECESSOR')
           AND observed_parts+cardinality(missing_parts)=part_count
           AND valid_missing_parts(missing_parts,part_count)
           AND (state='WAITING_PARTS')=(cardinality(missing_parts)>0)))
);
CREATE INDEX pending_input_scope ON pending_input(scope_id,id DESC);
-- Backfill only durable portal receipts which have no corresponding scan
-- marker. Do not infer a manifest's contents from a file name.
INSERT INTO pending_input(scope_id,business_date,source,source_version,channel,state,
                          observed_parts,manifest_present,observed_at)
SELECT u.scope_id,u.business_date,u.source,u.source_version,'uploads',
    CASE WHEN bool_or(u.name='manifest.json') THEN 'PENDING_SCAN' ELSE 'WAITING_MANIFEST' END,
    count(*) FILTER(WHERE u.name<>'manifest.json'),bool_or(u.name='manifest.json'),max(u.created_at)
FROM upload u WHERE NOT EXISTS(
    SELECT FROM ingest_cursor i WHERE i.scope_id=u.scope_id AND i.business_date=u.business_date
        AND i.source=u.source AND i.source_version=u.source_version AND i.channel='uploads')
GROUP BY u.scope_id,u.business_date,u.source,u.source_version;
-- An orphan may be recovered when the input directory is already gone.
-- Do not synthesize a source-file fingerprint. Authorize retirement only
-- for an actual sealed registration of that exact input, not arbitrary ids.
CREATE FUNCTION retire_pending_input(registered_key text,origin text) RETURNS void
    LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
    DELETE FROM public.pending_input p USING public.input_manifest m
        WHERE m.archive_key=registered_key AND m.state IN ('VALIDATED','QUARANTINED')
        AND p.scope_id=m.scope_id AND p.business_date=m.business_date
        AND p.source=m.source AND p.source_version=m.source_version AND p.channel=origin
$$;
REVOKE EXECUTE ON FUNCTION retire_pending_input(text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION retire_pending_input(text,text) TO recon_app;
-- A complete, quarantined or repeated archive registration retires only
-- the pending observation for that exact version and intake channel.
CREATE FUNCTION finish_input_observation() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
    SET search_path=pg_catalog,public AS $$
BEGIN
    PERFORM public.retire_pending_input(NEW.archive_key,NEW.channel);
    RETURN NULL;
END
$$;
CREATE TRIGGER finish_observation AFTER INSERT OR UPDATE ON ingest_cursor
    FOR EACH ROW EXECUTE FUNCTION finish_input_observation();
REVOKE EXECUTE ON FUNCTION finish_input_observation() FROM PUBLIC;
GRANT SELECT ON pending_input TO recon_backup;
GRANT SELECT,INSERT,UPDATE ON pending_input TO recon_app;
GRANT USAGE,SELECT ON SEQUENCE pending_input_id_seq TO recon_app;
