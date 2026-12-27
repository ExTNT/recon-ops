-- Each new seal must agree with the declarations bound by that snapshot.
-- The same check is available on an isolated restore after bulk import.
REVOKE UPDATE ON input_manifest FROM recon_app;
GRANT UPDATE(state,error_code,part_no,line) ON input_manifest TO recon_app;
CREATE FUNCTION candidate_totals_valid(batch_key bigint,attempt_key bigint,payload jsonb)
RETURNS boolean LANGUAGE plpgsql STABLE SET search_path=pg_catalog,public AS $$
BEGIN
 RETURN (
 WITH origin AS (
   SELECT ma.manifest->'totals' AS ta,mb.manifest->'totals' AS tb,a.progress
   FROM public.batch b JOIN public.attempt a ON a.batch_id=b.id
   JOIN public.input_snapshot s ON s.id=b.snapshot_id
   JOIN public.input_manifest ma ON ma.id=s.a AND ma.source='A'
      AND ma.scope_id=b.scope_id AND ma.business_date=b.business_date
   JOIN public.input_manifest mb ON mb.id=s.b AND mb.source='B'
      AND mb.scope_id=b.scope_id AND mb.business_date=b.business_date
   WHERE b.id=batch_key AND a.id=attempt_key AND a.state='SUCCEEDED'
 ), declared AS (
   SELECT v.currency,
       sum(CASE WHEN s.side='A' THEN v.amount_minor::numeric ELSE 0 END) AS aa,
       sum(CASE WHEN s.side='B' THEN v.amount_minor::numeric ELSE 0 END) AS ab,
       sum(CASE WHEN s.side='A' THEN v.records ELSE 0 END) AS na,
       sum(CASE WHEN s.side='B' THEN v.records ELSE 0 END) AS nb,
       bool_and(coalesce(v.currency~'^[A-Z]{3}$' AND v.records>=0 AND
                v.amount_minor~'^(0|[1-9][0-9]{0,37})$' AND
                (v.records>0 OR v.amount_minor='0'),false)) AND
                count(*)=count(DISTINCT s.side) AS valid
   FROM origin o CROSS JOIN LATERAL (VALUES ('A',o.ta),('B',o.tb)) AS s(side,totals)
   CROSS JOIN LATERAL jsonb_to_recordset(s.totals) AS v(currency text,amount_minor text,records bigint)
   GROUP BY v.currency
 ), controls AS (
   SELECT count(*) AS currencies,sum(u.na) AS count_a,sum(u.nb) AS count_b,
       min(u.aa)::text AS single_a,min(u.ab)::text AS single_b,
       bool_and(coalesce(u.valid AND c.unit IS NOT NULL AND u.currency IS NOT NULL AND
         (u.aa,u.ab,u.aa-u.ab)=(c.amount_a,c.amount_b,c.delta),false)) AS consistent,
       bool_and(c.delta=0) AS equal_amounts
   FROM declared u FULL JOIN
       (SELECT * FROM public.control_total WHERE attempt_id=attempt_key) c ON c.unit=u.currency
 ), totals AS (
   SELECT (payload->>'matched')::bigint m,(payload->>'different')::bigint d,
       (payload->>'only_a')::bigint l,(payload->>'only_b')::bigint r
 )
 SELECT coalesce((SELECT c.consistent AND c.currencies>0
     AND jsonb_array_length(o.ta)>0 AND jsonb_array_length(o.tb)>0
     AND payload->'conserved'='true'::jsonb
     AND t.m>=0 AND t.d>=0 AND t.l>=0 AND t.r>=0
     AND c.count_a=t.m+t.d+t.l AND c.count_b=t.m+t.d+t.r
     AND payload->>'count_a'=c.count_a::text AND payload->>'count_b'=c.count_b::text
     AND o.progress=t.d+t.l+t.r
     AND (CASE WHEN o.progress=0 THEN payload->>'result'='MATCHED' AND c.equal_amounts
               ELSE payload->>'result'='DIFF' END)
     AND (CASE WHEN c.currencies=1 THEN payload->>'total_a_minor'=c.single_a
               AND payload->>'total_b_minor'=c.single_b
               ELSE NOT (payload ?| array['total_a_minor','total_b_minor']) END)
     FROM origin o CROSS JOIN controls c CROSS JOIN totals t),false));
EXCEPTION WHEN data_exception THEN
    -- Invalid JSON shapes and invalid decimal inputs are not evidence.
    RETURN false;
END
$$;
REVOKE EXECUTE ON FUNCTION candidate_totals_valid(bigint,bigint,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION candidate_totals_valid(bigint,bigint,jsonb) TO recon_app;
-- Lock the same attempt in both guards. A writer waiting for a seal to
-- commit must see it before appending another currency. Lock once per set.
CREATE FUNCTION restrict_control_insert() RETURNS trigger LANGUAGE plpgsql
 SET search_path=pg_catalog,public AS $$
BEGIN
    PERFORM FROM public.attempt a WHERE a.id IN (SELECT attempt_id FROM added)
        ORDER BY a.id FOR UPDATE;
    IF EXISTS (SELECT FROM added r JOIN public.attempt a ON a.id=r.attempt_id
          WHERE a.state<>'SUCCEEDED' OR EXISTS
          (SELECT FROM public.candidate c WHERE c.attempt_id=r.attempt_id)) THEN
        RAISE EXCEPTION 'sealed currency set is not writable'
            USING ERRCODE='23514',CONSTRAINT='sealed_currency_set';
    END IF;
    RETURN NULL;
END
$$;
CREATE TRIGGER restrict_control_insert AFTER INSERT ON control_total
    REFERENCING NEW TABLE AS added FOR EACH STATEMENT EXECUTE FUNCTION restrict_control_insert();
REVOKE EXECUTE ON FUNCTION restrict_control_insert() FROM PUBLIC;
CREATE FUNCTION require_candidate_totals() RETURNS trigger LANGUAGE plpgsql
 SET search_path=pg_catalog,public AS $$
BEGIN
    PERFORM FROM public.attempt a WHERE a.id=NEW.attempt_id FOR UPDATE;
    IF NOT public.candidate_totals_valid(NEW.batch_id,NEW.attempt_id,NEW.summary) THEN
        RAISE EXCEPTION 'candidate totals disagree with sealed inputs'
            USING ERRCODE='23514',CONSTRAINT='candidate_controls';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER require_candidate_totals BEFORE INSERT ON candidate
    FOR EACH ROW EXECUTE FUNCTION require_candidate_totals();
REVOKE EXECUTE ON FUNCTION require_candidate_totals() FROM PUBLIC;
