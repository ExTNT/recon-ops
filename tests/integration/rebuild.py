"""Transfer actual published reports between two isolated PostgreSQL clusters."""
import contextlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

TOP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TOP))
from ops import rebuild
from ops.release import checksum

OLD, NEW = 'test-local', 'replacement'
POINT = 'recon_20261227T010203Z'


@contextlib.contextmanager
def blocked(message):
    try:
        yield
    except SystemExit as e:
        assert str(e).startswith('BLOCKED ') and message in str(e), str(e)
    else:
        raise AssertionError('accepted ' + message)


@contextlib.contextmanager
def fresh(target):
    data = target/'data'
    env = dict(os.environ, PGHOST=str(target), PGUSER='postgres')
    subprocess.run(['initdb','--no-locale','-U','postgres','-E','UTF8','-A','trust','-D',data],
                   check=True,stdout=subprocess.DEVNULL,env=env)
    subprocess.run(['pg_ctl','-D',data,'-l',target/'postgres.log','-o',
                    f"-h '' -k {target}",'-w','start'],env=env,check=True)
    try:
        db = rebuild.Database(('env', 'PGHOST='+str(target)))
        db.query("CREATE DATABASE recon TEMPLATE template0", 'postgres')
        init_env = dict(env, **{role+'_PASSWORD':secrets.token_hex(24)
                                for role in ('APP','OWNER','READ','BACKUP')})
        subprocess.run([TOP/'deploy/images/init-db.sh'],env=init_env,stdout=subprocess.DEVNULL,check=True)
        sql = ["SET ROLE recon_owner", "CREATE TABLE schema_migration(version int PRIMARY KEY,checksum text NOT NULL,installed_at timestamptz DEFAULT now())"]
        for i,path in enumerate(sorted((TOP/'db/migrations').glob('*.sql')),1):
            sql += [path.read_text(),f"INSERT INTO schema_migration(version,checksum) VALUES ({i},'{checksum(path)}')"]
        sql += [f"INSERT INTO system_gate(instance_id,boot_id,frozen,reason,version) VALUES('{NEW}','test',true,'freeze',2)",
                "INSERT INTO audit_event(actor,request_id,action,detail) VALUES('system','1','GATE_freeze','{}')"]
        db.query(';\n'.join(sql))
        yield db
    finally:
        subprocess.run(['pg_ctl','-D',data,'-m','fast','-w','stop'],env=env,check=True)


def boot_check(source, files):
    sql=(TOP/'db/report-bindings.sql').read_text()
    rows=source.query('SELECT binding FROM ('+sql+') AS expected').splitlines()
    assert len(rows)==2
    def verify(payload):
        return subprocess.run([sys.executable,'-B',TOP/'ops/point.py','bindings',files],
                              text=True,input=payload,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    ok=verify('\n'.join(rows))
    assert ok.returncode==0 and ok.stdout.strip()=='Verified report bindings 2' and not ok.stderr
    original=json.loads(rows[0])
    for key,value in [('artifact','other/../'+original['artifact']),('scope_id','OTHER'),
                      ('build','different'),('attempt_id','999'),('snapshot_id','900'),
                      ('digest_a',original['digest_b']),('rule_version','903'),('controls_valid',False),
                      ('summary',dict(original['summary'],matched=999999))]:
        bad=verify(rows[1]+'\n'+json.dumps(dict(original,**{key:value})))
        assert bad.returncode and bad.stderr.startswith('BLOCKED report binding') and not bad.stdout
    bad=verify('not a JSON record')
    assert bad.returncode and bad.stderr.strip()=='BLOCKED report binding unreadable'
    print('Boot and isolated recovery accepted both actual reports and refused mismatched bindings and malformed data')


def exercise(source, files, target, transfer, volumes):
    boot_check(source, files)
    request = "select record_evidence_hold('{}','TEST01','{}',{},'operatorA','reviewerB',repeat('{}',64))"
    assert source.query(request.format(OLD,'DR_HOLD','null','a')) == 'HELD'
    # Keep all bytes and the complete index digest intact, changing just
    # one business digest in a disposable copy of the source database.
    original_digest = source.query("SELECT content_digest FROM candidate WHERE id=1")
    def change_digest(db, value, name):
        db.query("BEGIN; SET LOCAL session_replication_role=replica; "
                 "UPDATE candidate SET content_digest="+rebuild.literal(value)+" WHERE id=1; COMMIT",name)
    damaged = transfer.parent/'damaged'
    try:
        change_digest(source, '0'*64, 'postgres')
        with blocked('report binding'):
            source.export(damaged, files, OLD, NEW, POINT, '1.0.0-test', 'PREP_TEST')
        assert not damaged.exists(), 'inconsistent candidate exported before identity check'
    finally:
        change_digest(source, original_digest, 'postgres')
    print("Source export checked manifest against candidate content digest, not just file digests")
    original_position = source.query("SELECT last_value FROM report_id_seq WHERE is_called")
    assert original_position.isdecimal() and int(original_position)>1
    try:
        source.query("SELECT setval('report_id_seq',1,false)")
        with blocked('sequence'):
            source.export(damaged, files, OLD, NEW, POINT, '1.0.0-test', 'PREP_TEST')
        assert not damaged.exists(), "would export a reused report ID"
        # The next committed ID need not follow max(id). Maintain a gap
        # such as one left by a transaction rollback on this disposable DB.
        source.query("SELECT setval('report_id_seq',1000,true)")
        source.export(transfer, files, OLD, NEW, POINT, '1.0.0-test', 'PREP_TEST')
        assert source.query("SELECT last_value FROM report_id_seq WHERE is_called") == '1000'
    finally:
        source.query(f"SELECT setval('report_id_seq',{original_position},true)")
    print("Rejected source ID collision before export and preserved the report sequence gap without consuming it")
    seal = checksum(transfer/'manifest.json')
    manifest=transfer/'manifest.json'
    original_manifest=manifest.read_bytes()
    original=json.loads(original_manifest)
    assert original['format']==2
    try:
        for value in (dict(original,format=1),dict(original,gate_version=True),
                      dict(original,revoked_sessions_sha256='short')):
            manifest.write_text(json.dumps(value))
            with blocked('transfer format'):
                rebuild.read_transfer(transfer, NEW, '1.0.0-test', checksum(manifest))
        manifest.write_bytes(b'{"gate_version":1,'+original_manifest[1:])
        with blocked('duplicate'):
            rebuild.read_transfer(transfer, NEW, '1.0.0-test', checksum(manifest))
    finally:
        manifest.write_bytes(original_manifest)
    print("Rejected mismatched transfer format, missing session evidence, nonnumeric gate and duplicate fields")
    with blocked('digest'):
        rebuild.read_transfer(transfer, NEW, '1.0.0-test', '0'*64)
    with blocked('target'):
        rebuild.read_transfer(transfer, OLD, '1.0.0-test', seal)
    with blocked('version'):
        rebuild.read_transfer(transfer, NEW, '1.0.0-other', seal)
    data = transfer/'data'/'audit_event.bin'
    raw = data.read_bytes()
    data.write_bytes(raw[:-1])
    with blocked('inventory'):
        rebuild.read_transfer(transfer, NEW, '1.0.0-test', seal)
    data.write_bytes(raw)
    meta = rebuild.read_transfer(transfer, NEW, '1.0.0-test', seal)
    consent = dict(source_instance=OLD,source_point=POINT,change='TEST_REBUILD')
    rebuild.bind_transfer(meta,consent,None)
    for update in (dict(source_point='recon_20261226T010203Z'),dict(change='PREP_TEST'),
                   dict(source_instance=NEW)):
        with blocked('source'):
            rebuild.bind_transfer(meta,consent|update,None)
    with blocked('source'):
        rebuild.bind_transfer(meta,consent,'unrelated release')
    assert meta['counts']['receipt'] == 2
    for area in rebuild.AREAS:
        d = volumes/area
        d.mkdir(parents=True)
        (d/'.recon-instance').write_text(NEW)
    fake = volumes/'reports'/'unexpected'
    fake.touch()
    with blocked('occupied'):
        rebuild.restore_files(transfer,volumes,meta,os.getuid(),os.getgid())
    fake.unlink()
    rebuild.restore_files(transfer,volumes,meta,os.getuid(),os.getgid())
    rebuild.restore_files(transfer,volumes,meta,os.getuid(),os.getgid())
    assert not (volumes/'archive'/'.later').exists()
    target.vacant(NEW)
    target.query("INSERT INTO scope(id,mode) VALUES('UNEXPECTED','TEST')")
    with blocked('vacant'):
        target.vacant(NEW)
    target.query("DELETE FROM scope WHERE id='UNEXPECTED'")
    target.prepare(transfer,meta,seal,'TEST_REBUILD','test-boot2',True)
    assert target.query('select count(*) from report') == '0'
    assert target.query('select count(*) from receipt','recon_rebuild') == '2'
    target.confirm(meta,seal,'TEST_REBUILD','recon_rebuild')
    change_digest(target, '0'*64, 'recon_rebuild')
    with blocked('identity'):
        target.confirm(meta,seal,'TEST_REBUILD','recon_rebuild')
    change_digest(target, original_digest, 'recon_rebuild')
    target.confirm(meta,seal,'TEST_REBUILD','recon_rebuild')
    assert target.query("SELECT count(*) FROM stage_diff WHERE a IS NOT NULL AND NOT a?'altered'",
                        'recon_rebuild')!='0'
    def change_rows(expression):
        target.query("BEGIN; SET LOCAL session_replication_role=replica; "
                     "UPDATE stage_diff SET a="+expression+" WHERE a IS NOT NULL; COMMIT",'recon_rebuild')
    change_rows("a||jsonb_build_object('altered',true)")
    with blocked('identity'):
        target.confirm(meta,seal,'TEST_REBUILD','recon_rebuild')
    change_rows("a-'altered'")
    target.confirm(meta,seal,'TEST_REBUILD','recon_rebuild')
    print('Full binary comparison of',len(meta['counts']),'tables blocked altered candidate digest and difference payloads')
    # Simulate interruption after rebinding but before final switch. The
    # approved mutations do not authorize unrelated changes in these tables.
    assert target.query("SELECT count(*) FROM session WHERE revoked",'recon_rebuild')!='0'
    def alter(statement):
        target.query("BEGIN; SET LOCAL session_replication_role=replica; "+statement+"; COMMIT",'recon_rebuild')
    # A sequence is outside the binary row stream. A rewound sequence
    # must not reach a live writer even when every restored row matches.
    def state(sequence):
        value, called = target.query(f"SELECT last_value,is_called FROM public.{sequence}",
                                     'recon_rebuild').split('|')
        return f"SELECT setval('{sequence}',{int(value)},{'true' if called=='t' else 'false'})"
    report_state = state("report_id_seq")
    receipt_state = state("receipt_id_seq")
    audit_state = state("audit_event_id_seq")
    event_id = int(target.query("SELECT id FROM audit_event WHERE action='REBUILT'",'recon_rebuild'))
    missed=[]
    for name, change, revert in (
        ('report sequence', "SELECT setval('report_id_seq',1,false)", report_state),
        ('gap lost', "SELECT setval('report_id_seq',999,true)", report_state),
        ('exhausted sequence', "SELECT setval('report_id_seq',9223372036854775807,true)", report_state),
        ('wrong default', "ALTER TABLE report ALTER COLUMN id SET DEFAULT 1",
         "ALTER TABLE report ALTER COLUMN id SET DEFAULT nextval('report_id_seq'::regclass)"),
        ('wrong sequence owner', "ALTER SEQUENCE report_id_seq OWNED BY NONE",
         "ALTER SEQUENCE report_id_seq OWNED BY report.id"),
        ('unmapped sequence', "CREATE SEQUENCE extra_id_seq", "DROP SEQUENCE extra_id_seq"),
        ('receipt is_called', "SELECT setval('receipt_id_seq',(SELECT max(id) FROM receipt),false)", receipt_state),
        ('audit sequence', "SELECT setval('audit_event_id_seq',1,false)", audit_state),
        ('sequence direction', "ALTER SEQUENCE receipt_id_seq INCREMENT BY -1",
         "ALTER SEQUENCE receipt_id_seq INCREMENT BY 1"),
        ('audit identity', f"UPDATE audit_event SET id={event_id+1} WHERE action='REBUILT'; "
         f"SELECT setval('audit_event_id_seq',{event_id+1},true)",
         f"UPDATE audit_event SET id={event_id} WHERE action='REBUILT'; "+audit_state),
        ('prior audit', "UPDATE audit_event SET detail=detail||jsonb_build_object('tampered',true) WHERE action<>'REBUILT'",
         "UPDATE audit_event SET detail=detail-'tampered' WHERE action<>'REBUILT'"),
        ('rebuild audit', "UPDATE audit_event SET detail=detail||jsonb_build_object('tampered',true) WHERE action='REBUILT'",
         "UPDATE audit_event SET detail=detail-'tampered' WHERE action='REBUILT'"),
        ('expiry of revoked session', "UPDATE session SET expires_at=expires_at+interval '1 minute'",
         "UPDATE session SET expires_at=expires_at-interval '1 minute'"),
        ('gate version', "UPDATE system_gate SET version=version+1", "UPDATE system_gate SET version=version-1"),
        ('boot identity', "UPDATE system_gate SET boot_id='other-boot'", "UPDATE system_gate SET boot_id='test-boot2'"),
    ):
        alter(change)
        try:
            target.confirm(meta,seal,'TEST_REBUILD','recon_rebuild')
            missed.append(name)
        except SystemExit as e:
            assert str(e).startswith('BLOCKED ') and any(s in str(e) for s in ('identity','rebuild audit','session','gate','sequence')),str(e)
        finally:
            alter(revert)
    assert not missed, 'Rebound target accepted changed '+', '.join(missed)
    target.confirm(meta,seal,'TEST_REBUILD','recon_rebuild')
    assert (report_state, receipt_state, audit_state) == tuple(
        state(name+"_id_seq") for name in ("report","receipt","audit_event"))
    try:
        alter(f"SELECT setval('audit_event_id_seq',{event_id+32},true)")
        target.confirm(meta,seal,'TEST_REBUILD','recon_rebuild')
    finally:
        alter(audit_state)
    print("Rejected gap loss, exhausted, detached, untracked and misdirected allocators. Forward gaps permitted.")
    print("Rebound target rejected sequence reuse, is_called loss, wrong increment and a substituted audit number")
    print("Rebound target rejected altered prior audit, new audit, revoked session expiry, gate version and boot identity")
    # Binary COPY precedes trigger installation. Validate damage to a staged
    # history independently, never altering any committed business records.
    relationships = rebuild.statement('relationships')
    for damage in (
        "UPDATE control_total SET amount_a=amount_a+1, amount_b=amount_b+1 WHERE attempt_id=(SELECT min(attempt_id) FROM control_total)",
        "DELETE FROM control_total WHERE attempt_id=(SELECT min(attempt_id) FROM control_total)",
        "UPDATE candidate SET summary=jsonb_set(summary,'{total_a_minor}','\"999999\"') WHERE id=1",
        "UPDATE case_event SET report_id=2 WHERE row_version=2",
        "UPDATE case_event SET previous_assignee='unrelated' WHERE row_version=4",
        "UPDATE case_event SET result_state='OPEN' WHERE row_version=9",
        "DELETE FROM case_event WHERE row_version=3",
        "UPDATE recon_case SET assignee='unrelated' WHERE version>1",
        "DELETE FROM alert_event WHERE event_type='OPEN'",
        "UPDATE alert SET reminder_count=1,last_reminded_at=clock_timestamp() WHERE id=(SELECT min(id) FROM alert)",
    ):
        result=target.query("BEGIN; SET LOCAL session_replication_role=replica; "+damage+
                            "; SET LOCAL session_replication_role=origin; "+relationships+"; ROLLBACK",
                            'recon_rebuild')
        assert result == 'f', 'damaged business history survived read-only verification: '+damage
    assert target.query(relationships,'recon_rebuild')=='t'
    print("Staged currency shifts and omissions, case event report, continuity, result, omission, owner and alert opens and reminders checked before switch")
    # A changed free-text note leaves all counts and links intact. Compare
    # its original binary digest as well, independently of the SQL check.
    original=target.query("SELECT reason FROM case_event WHERE row_version=2",'recon_rebuild')
    def note(value):
        target.query("BEGIN; SET LOCAL session_replication_role=replica; "
                     "UPDATE case_event SET reason="+rebuild.literal(value)+" WHERE row_version=2; COMMIT",
                     'recon_rebuild')
    note('modified')
    with blocked('identity'):
        target.confirm(meta,seal,'TEST_REBUILD','recon_rebuild')
    note(original)
    target.confirm(meta,seal,'TEST_REBUILD','recon_rebuild')
    print("Rebuild transfer refused a changed note despite identical row counts and valid relationships")
    target.query("UPDATE principal SET enabled=not enabled",'recon_rebuild')
    with blocked('identity'):
        target.confirm(meta,seal,'TEST_REBUILD','recon_rebuild')
    target.query("UPDATE principal SET enabled=not enabled",'recon_rebuild')
    target.confirm(meta,seal,'TEST_REBUILD','recon_rebuild')
    target.switch(NEW)
    target.confirm(meta,seal,'TEST_REBUILD','recon')
    assert target.query("select datallowconn from pg_database where datname='recon_vacant'") == 'f'
    assert target.query("select count(*) from session where not revoked") == '0'
    assert target.query("select count(*) from session") == str(meta['counts']['session'])
    assert target.query("set role recon_read; select count(*) from receipt") == '2'
    assert target.query("set role recon_app; select count(*) from report") == '2'
    assert target.query("select count(*) from pg_constraint where not convalidated") == '0'
    assert target.query("select count(*) from audit_event where action='REBUILT'") == '1'
    assert target.query("select bool_and(frozen and instance_id='replacement' and boot_id='test-boot2') from system_gate") == 't'
    assert target.query("select has_database_privilege('recon_read','recon','CONNECT') and not has_database_privilege('public','recon','CONNECT')") == 't'
    assert target.query("set role recon_app; select nextval('audit_event_id_seq')>(select max(id) from audit_event)") == 't'
    with blocked('vacant'):
        target.vacant(NEW)
    assert target.query("set role recon_app; select change_id from active_evidence_hold") == 'DR_HOLD'
    assert target.query(request.format(NEW,'DR_RELEASE',"'DR_HOLD'",'b')) == 'RELEASED'
    assert target.query("select count(*) from active_evidence_hold") == '0'
    assert source.query("select change_id from active_evidence_hold") == 'DR_HOLD'
    assert source.query(request.format(OLD,'DR_LIFT',"'DR_HOLD'",'c')) == 'RELEASED'
    print('PASS active hold retained, independent releases on original and new instance')
    print('PASS two clusters,', len(meta['counts']), 'tables,',len(meta['sequences']),
          'sequences, ACL, session revocation, exact refs, two reports, two receipts, FK and audit continuity')


if __name__ == '__main__':
    sock = Path(os.environ['RECON_TEST_SOCKET'])
    assert sock.parent == Path('/tmp') and sock.name.startswith('recon-pg.') and sock == sock.resolve()
    assert not os.geteuid() == 0 and (sock/'.s.PGSQL.5432').is_socket()
    files = Path(sys.argv[1])
    assert (files/'archive'/'.recon-instance').read_text() == OLD
    (files/'archive'/'.later').write_bytes(b'not in DB')
    source = rebuild.Database(('env','PGHOST='+str(sock)),user='recon_owner',name='postgres')
    with tempfile.TemporaryDirectory(dir=sock) as tmp:
        root = Path(tmp)
        with fresh(root) as db:
            exercise(source, files, db, root/'transfer', root/'volumes')
