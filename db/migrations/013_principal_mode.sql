-- Preserve the account boundary even while an account has no active grants.
-- A legacy account whose only evidence is an approved removal keeps that
-- scope's mode. Never guess an ambiguous migration or infer from a draft.
ALTER TABLE principal ADD COLUMN provision_mode text
    CHECK (provision_mode IN ('TEST','SHADOW','PRODUCTION'));
UPDATE principal p SET provision_mode=(
    SELECT DISTINCT s.mode FROM role_grant g JOIN scope s ON s.id=g.scope_id
    WHERE g.username=p.username
);
UPDATE principal p SET provision_mode=(
    SELECT DISTINCT s.mode FROM config_version c JOIN scope s ON s.id=c.scope_id
    WHERE c.state='APPROVED' AND c.grant_change->>'username'=p.username
) WHERE p.provision_mode IS NULL;
ALTER TABLE principal ALTER COLUMN provision_mode SET NOT NULL;
REVOKE UPDATE ON scope FROM recon_app;
GRANT UPDATE(rule_id,enabled,version) ON scope TO recon_app;
CREATE OR REPLACE FUNCTION isolate_grant() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    account_mode text;
    target_mode text;
BEGIN
    SELECT provision_mode INTO account_mode FROM principal WHERE username=NEW.username FOR UPDATE;
    SELECT mode INTO target_mode FROM scope WHERE id=NEW.scope_id;
    IF account_mode IS DISTINCT FROM target_mode OR account_mode IS NULL
       OR (target_mode='SHADOW' AND NEW.role='RECIPIENT') THEN
        RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='incompatible scope mode';
    END IF;
    RETURN NEW;
END$$;
