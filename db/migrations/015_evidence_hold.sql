-- An active investigation blocks expiry of already retained scratch.
-- The original files, ledger and audit history are never purged by this control.
CREATE TABLE evidence_hold (
    change_id text PRIMARY KEY CHECK (change_id ~ '^[A-Za-z0-9_-]{3,64}$'),
    scope_id text NOT NULL REFERENCES scope,
    instance_id text NOT NULL,
    releases text UNIQUE,
    operator_id text NOT NULL CHECK (operator_id ~ '^[A-Za-z0-9][A-Za-z0-9_-]{2,63}$'),
    reviewer text NOT NULL CHECK (reviewer ~ '^[A-Za-z0-9][A-Za-z0-9_-]{2,63}$'),
    approval_sha256 text NOT NULL CHECK (approval_sha256 ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (lower(reviewer) <> lower(operator_id)),
    CHECK (releases IS NULL OR releases <> change_id),
    UNIQUE (scope_id, change_id),
    FOREIGN KEY (scope_id, releases) REFERENCES evidence_hold(scope_id, change_id)
);
CREATE TRIGGER append_only BEFORE DELETE OR UPDATE ON evidence_hold
    FOR EACH ROW EXECUTE FUNCTION immutable_history();
CREATE VIEW active_evidence_hold AS
    SELECT h.change_id,h.scope_id,h.created_at FROM evidence_hold h
     WHERE h.releases IS NULL AND NOT EXISTS
           (SELECT FROM evidence_hold r WHERE r.releases=h.change_id);
GRANT SELECT ON active_evidence_hold TO recon_app,recon_read,recon_backup;
GRANT SELECT ON evidence_hold TO recon_read,recon_backup;
CREATE FUNCTION record_evidence_hold(p_instance text, p_scope text, p_change text, p_releases text,
    p_operator text, p_reviewer text, p_digest text)
RETURNS text LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE
    prior evidence_hold%ROWTYPE;
    is_placement boolean := p_releases IS NULL;
BEGIN
    -- Same scope key as the final cleanup eligibility check. A hash collision
    -- only serializes independent scopes, never changes an authorization.
    PERFORM pg_advisory_xact_lock(724116,hashtext(p_scope));
    IF NOT EXISTS (SELECT FROM system_gate WHERE instance_id=p_instance)
       OR NOT EXISTS (SELECT FROM scope WHERE id=p_scope) THEN
        RAISE EXCEPTION 'unknown evidence scope or instance';
    END IF;
    SELECT * INTO prior FROM evidence_hold WHERE change_id=p_change;
    IF FOUND THEN
        IF (prior.scope_id,prior.instance_id,prior.releases,prior.operator_id,prior.reviewer,prior.approval_sha256)
           IS DISTINCT FROM (p_scope,p_instance,p_releases,p_operator,p_reviewer,p_digest) THEN
            RAISE EXCEPTION 'different evidence record with same change id';
        END IF;
        RETURN 'RECORDED';
    END IF;
    IF NOT is_placement AND NOT EXISTS
        (SELECT FROM active_evidence_hold WHERE change_id=p_releases AND scope_id=p_scope) THEN
        RAISE EXCEPTION 'not an active hold for this scope';
    END IF;
    INSERT INTO evidence_hold(change_id,scope_id,instance_id,releases,operator_id,reviewer,approval_sha256)
        VALUES (p_change,p_scope,p_instance,p_releases,p_operator,p_reviewer,p_digest);
    INSERT INTO audit_event(scope_id,actor,request_id,action,detail)
        VALUES (p_scope,p_operator,p_change,
                CASE WHEN is_placement THEN 'EVIDENCE_HELD' ELSE 'EVIDENCE_RELEASED' END,
                jsonb_build_object('reviewer',p_reviewer,'approval_sha256',p_digest,
                    'instance_id',p_instance,'hold_id',coalesce(p_releases,p_change)));
    RETURN CASE WHEN is_placement THEN 'HELD' ELSE 'RELEASED' END;
END$$;
REVOKE ALL ON FUNCTION record_evidence_hold(text,text,text,text,text,text,text) FROM PUBLIC;
