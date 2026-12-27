-- A database principal cannot bridge production and a test/shadow scope.
CREATE FUNCTION isolate_grant() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 PERFORM 1 FROM principal WHERE username=NEW.username FOR UPDATE;
 IF EXISTS (SELECT FROM role_grant g JOIN scope old_scope ON g.scope_id=old_scope.id
             JOIN scope new_scope ON new_scope.id=NEW.scope_id
             WHERE g.username=NEW.username AND old_scope.mode<>new_scope.mode)
    OR (NEW.role='RECIPIENT' AND EXISTS(SELECT FROM scope WHERE id=NEW.scope_id AND mode='SHADOW')) THEN
    RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='incompatible scope mode';
 END IF;
 RETURN NEW;
END$$;
CREATE TRIGGER isolate_scope BEFORE INSERT ON role_grant FOR EACH ROW EXECUTE FUNCTION isolate_grant();
CREATE INDEX case_reason ON recon_case USING gin(reasons);
