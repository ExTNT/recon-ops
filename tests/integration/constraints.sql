INSERT INTO system_gate(instance_id,boot_id) VALUES('local','boot');
INSERT INTO scope(id,mode) VALUES ('alpha','TEST'),('beta','SHADOW');
INSERT INTO principal(username,person,hash,provision_mode) VALUES ('staff','person','disabled','TEST');
INSERT INTO source VALUES ('alpha','A');
SET ROLE recon_app;
INSERT INTO audit_event(actor,action,request_id,detail) VALUES('operator','CREATE','one','{}');
DO $$BEGIN
 INSERT INTO role_grant VALUES ('staff','alpha','OPS');
 BEGIN INSERT INTO role_grant VALUES('staff','beta','OPS'); RAISE EXCEPTION 'mixed grants'; EXCEPTION WHEN check_violation THEN NULL; END;
 DELETE FROM role_grant WHERE username='staff';
 BEGIN INSERT INTO role_grant VALUES('staff','beta','OPS'); RAISE EXCEPTION 'grant lost original mode after revocation'; EXCEPTION WHEN check_violation THEN NULL; END;
 BEGIN UPDATE principal SET provision_mode='PRODUCTION' WHERE username='staff'; RAISE EXCEPTION 'runtime changed principal mode'; EXCEPTION WHEN insufficient_privilege THEN NULL; END;
 BEGIN UPDATE scope SET mode='PRODUCTION' WHERE id='alpha'; RAISE EXCEPTION 'runtime changed scope mode'; EXCEPTION WHEN insufficient_privilege THEN NULL; END;
 INSERT INTO role_grant VALUES('staff','alpha','OPS');
 BEGIN UPDATE audit_event SET actor='other'; RAISE EXCEPTION 'audit editable'; EXCEPTION WHEN insufficient_privilege THEN NULL; END;
 BEGIN INSERT INTO input_manifest(scope_id,business_date,source,source_version,digest,archive_key,actor,state) VALUES('alpha',current_date,'B',1,'a','a','sender','VALIDATED'); RAISE EXCEPTION 'foreign key'; EXCEPTION WHEN foreign_key_violation THEN NULL; END;
 BEGIN INSERT INTO day_control(scope_id,business_date,current_report_id) VALUES('alpha',current_date,9); RAISE EXCEPTION 'invalid pointer'; EXCEPTION WHEN foreign_key_violation THEN NULL; END;
END$$;
RESET ROLE;
