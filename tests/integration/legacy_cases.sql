INSERT INTO system_gate(instance_id,boot_id) VALUES ('history','prior');
INSERT INTO scope(id,mode,enabled) VALUES ('TEST01','TEST',true);
INSERT INTO source VALUES ('TEST01','A'),('TEST01','B');
INSERT INTO config_version(scope_id,config,actor,reason,version) VALUES('TEST01','{}','admin','initial',1);
INSERT INTO rule_version(id,scope_id,config) VALUES(1,'TEST01','{}');
INSERT INTO input_manifest(scope_id,business_date,source,source_version,digest,archive_key,actor,state)
 VALUES('TEST01',current_date,'A',1,'a','a','sender','VALIDATED'),
       ('TEST01',current_date,'B',1,'b','b','sender','VALIDATED');
INSERT INTO input_snapshot(scope_id,business_date,rule_id,a,b) VALUES('TEST01',current_date,1,1,2);
INSERT INTO day_control(scope_id,business_date,target_revision) VALUES('TEST01',current_date,3);
INSERT INTO batch(scope_id,business_date,revision,snapshot_id,deadline,actor,reason,state,fence_token)
 SELECT 'TEST01',current_date,i,1,now(),'sender','test history',
   CASE WHEN i=3 THEN 'REVIEW_PENDING' ELSE 'PUBLISHED' END,CASE WHEN i=1 THEN 2 ELSE 1 END FROM generate_series(1,3) i;
INSERT INTO attempt(batch_id,attempt_no,fence_token,state,lease_until,build,progress)
 VALUES(1,1,1,'LEASE_LOST',now(),'prior',2),(1,2,2,'SUCCEEDED',now(),'prior',NROWS),
       (2,1,1,'SUCCEEDED',now(),'prior',2),(3,1,1,'SUCCEEDED',now(),'prior',2);
INSERT INTO candidate(batch_id,attempt_id,artifact,digest,content_digest,summary,version,expected_current_report_id)
 SELECT i,i+1,'artifact-'||i,'digest-'||i,'content-'||i,'{"conserved":true}',i,i-1 FROM generate_series(1,3) i;
INSERT INTO report(scope_id,business_date,batch_id,candidate_id,state)
 VALUES('TEST01',current_date,1,1,'SUPERSEDED'),('TEST01',current_date,2,2,'CURRENT');
UPDATE day_control SET current_report_id=2;
-- Before 017, neither request IDs nor boot IDs were recorded per stream.
INSERT INTO delivery(report_id,recipient,state,deadline) VALUES
 (2,'legacy_ok','AVAILABLE',now()),(2,'legacy_open','AVAILABLE',now()),
 (2,'legacy_unknown','AVAILABLE',now()),(2,'legacy_acked','ACKED',now()),
 (2,'legacy_later','ACKED',now());
INSERT INTO delivery_event(delivery_id,action,actor)
 SELECT d.id,ev.action,d.recipient FROM delivery d JOIN (VALUES
 (1,ARRAY['DOWNLOAD_STARTED','DOWNLOAD']),
 (2,ARRAY['DOWNLOAD_STARTED','DOWNLOAD_STARTED','DOWNLOAD']),
 (3,ARRAY['DOWNLOAD_STARTED','DOWNLOAD_UNKNOWN']),
 (4,ARRAY['DOWNLOAD_STARTED','DOWNLOAD_UNKNOWN','DOWNLOAD_STARTED','DOWNLOAD','ACKED']),
 (5,ARRAY['DOWNLOAD_STARTED','DOWNLOAD','ACKED','DOWNLOAD_STARTED','DOWNLOAD_UNKNOWN'])
 ) AS h(id,actions) ON h.id=d.id
 CROSS JOIN LATERAL unnest(h.actions) WITH ORDINALITY AS ev(action,seq) ORDER BY d.id,ev.seq;
INSERT INTO receipt(delivery_id) VALUES (4),(5);
INSERT INTO audit_event(actor,request_id,action,detail) VALUES ('test-operator','history','TEST','{}');
-- The first two cases were reviewed on different revisions. The next
-- identity appears on a lost lease and again on r2. The
-- last one is only present on the r3 candidate.
INSERT INTO recon_case(scope_id,business_date,key,kind,reasons,due,state,handled_revision)
 SELECT 'TEST01',current_date,'K'||i,'D','{AMOUNT_MINOR}',now(),
   CASE WHEN i IN (1,2) THEN 'CLOSED' ELSE 'OPEN' END,
   CASE WHEN i=1 THEN 2 WHEN i=2 THEN 1 ELSE 0 END
   FROM generate_series(1,NROWS+2) i;
INSERT INTO stage_diff(attempt_id,key,kind,reasons,a,b)
 SELECT attempt_id,'K'||i,'D','{AMOUNT_MINOR}','{"amount_minor":"10"}','{"amount_minor":"11"}'
   FROM (SELECT 2 AS attempt_id, i FROM generate_series(1,NROWS) i
     UNION ALL VALUES(1,1),(1,NROWS+1),(3,1),(3,NROWS+1),(4,2),(4,NROWS+2)) q;
INSERT INTO case_occurrence(case_id,attempt_id,key)
 SELECT c.id,d.attempt_id,d.key FROM stage_diff d JOIN recon_case c USING(key);
-- A reviewer could dispatch to another handler. No historical target column
-- existed, and current ownership is not a substitute for that missing data.
INSERT INTO case_event(case_id,actor,action,reason,version)
 VALUES(2,'old_reviewer','ASSIGN','old decision',1);
UPDATE recon_case SET version=2 WHERE id=2;
INSERT INTO alert(scope_id,business_date,code,object_key,state,actor,closed_at)
VALUES ('TEST01',current_date,'MISSING','A','OPEN',NULL,NULL),
       ('TEST01',current_date,'MISSING','B','ACKNOWLEDGED','old_operator',NULL),
       ('TEST01',current_date,'MISSING_PART','A2','CLOSED','old_operator',clock_timestamp());
ANALYZE;
