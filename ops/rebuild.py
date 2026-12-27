"""Application-only transfer between two PostgreSQL 16 clusters.

Read table data in binary COPY format. The replacement only executes the
schema of its own freshly migrated node. No SQL or cluster configuration is
loaded from the displaced machine.
"""
import fcntl
import hashlib
import os
import pwd
import sys
import json
from pathlib import Path
import re
import subprocess

if __package__:
    from .point import verify_bindings
    from .rebuild_files import AREAS, NAME, ID, POINT, HEX, read_transfer, export_files, restore_files, inventory
    from .release import checksum, require
else:
    from point import verify_bindings
    from rebuild_files import AREAS, NAME, ID, POINT, HEX, read_transfer, export_files, restore_files, inventory
    from release import checksum, require

ROOT = Path(__file__).resolve().parents[1]
STAGE = 'recon_rebuild'
# Canonical binary COPY for every table. Values including private business
# and identity data stay out of terminal logs and the work inventory.
ORDERED = {
    'principal': 'username', 'role_grant': 'username,scope_id,role',
    'session': 'token_hash', 'approval': 'id', 'receipt': 'id',
    'audit_event': 'id', 'report': 'id', 'delivery': 'id',
    'day_control': 'scope_id,business_date', 'system_gate': 'singleton',
    'config_version': 'id', 'outbox': 'id', 'evidence_hold': 'change_id',
    'recon_case': 'id', 'case_event': 'id', 'case_occurrence': 'case_id,attempt_id',
    'report_event': 'id', 'withdrawal': 'id', 'delivery_event': 'id',
    'download_attempt': 'start_event_id', 'control_total': 'attempt_id,unit',
    'alert':'id', 'alert_event':'id', 'batch_forecast':'batch_id',
    'pending_input':'id',
    'schema_migration':'version','scope':'id','source':'scope_id,source',
    'rule_version':'id','calendar_day':'rule_id,business_date','expected_delivery':'id',
    'upload':'id','ingest_cursor':'scope_id,business_date,source,source_version,channel',
    'input_manifest':'id','input_file':'manifest_id,part_no','input_snapshot':'id',
    'snapshot_file':'snapshot_id,source,part_no','scan_cursor':'scope_id','batch':'id',
    'attempt':'id','replay_preview':'id','replay_request':'id',
    'stage_diff':'attempt_id,key','candidate':'id',
    'api_idempotency':'actor,scope_id,operation,key','recovery_point':'point_key',
}
KUBE = ('/usr/local/bin/k3s','kubectl','--kubeconfig=/etc/rancher/k3s/k3s.yaml',
        '--request-timeout=4h','-n','recon','exec','-i','db-0','--')


def statement(name):
    return (ROOT/'deploy/backup'/(name+'.sql')).read_text()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def literal(value):
    # All accepted values are identifiers, UUIDs, or hexadecimal digests.
    require(re.fullmatch(ID, value), 'unsafe SQL identifier value')
    return "'"+value+"'"


def rebind_detail(meta, digest, boot=None):
    expected = 'g.boot_id' if boot is None else literal(boot)
    return f"""jsonb_build_object('from_instance',{literal(meta['old'])},
        'to_instance',{literal(meta['new'])},'point',{literal(meta['point'])},
        'source_database',{literal(meta['database'])},
        'transfer_sha256',{literal(digest)},'boot',{expected})"""


class Database:
    def __init__(self, prefix, user='postgres', name='recon'):
        self.prefix, self.user, self.name = prefix,user,name

    def run(self, args, *, src=None, out=None, data=None):
        return subprocess.run([*self.prefix,*args],stdin=src if data is None and src else
                              (subprocess.DEVNULL if data is None else None),
                              stdout=out if out else subprocess.PIPE,
                              input=data,stderr=subprocess.PIPE,check=True).stdout

    def sql(self, sql, db=None):
        return ['psql','-XAtq','-v','ON_ERROR_STOP=1','-U',self.user,'-d',db or self.name,'-c',sql]

    def query(self, sql, db=None):
        return self.run(self.sql(sql,db)).decode().rstrip('\n')

    def catalog(self, db=None):
        types = self.query("""SELECT c.relname,c.relkind,
          coalesce(string_agg(a.attname||':'||format_type(a.atttypid,a.atttypmod)||':'||
            a.attnotnull::text,',' order by a.attnum),'')
          FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
          LEFT JOIN pg_attribute a ON c.oid=a.attrelid AND a.attnum>0 AND NOT a.attisdropped
          WHERE n.nspname='public' AND c.relkind IN ('r','S','p','f','m')
          GROUP BY c.relname,c.relkind ORDER BY c.relname COLLATE "C" """,db)
        tables, seq = [], []
        for row in types.splitlines():
            name,kind,_ = row.split('|')
            require(re.fullmatch(NAME,name) and kind in ('r','S'), 'unsupported relation')
            (tables if kind == 'r' else seq).append(name)
        require(set(tables)==set(ORDERED), 'missing or unordered relations')
        return tables, seq, sha(types.encode())

    def counts(self, tables, db=None):
        results = self.query(' UNION ALL '.join(
            f"""SELECT '{t}',count(*) FROM public."{t}" """ for t in tables),db)
        return {k:int(v) for k,v in (row.split('|') for row in results.splitlines())}

    def sequences(self, seq, db=None):
        results = self.query(' UNION ALL '.join(
            f"""SELECT '{k}',last_value,is_called FROM public."{k}" """ for k in seq),db)
        return dict(row.split('|',1) for row in results.splitlines())

    def migrations(self, db=None):
        expected = [checksum(m) for m in sorted((ROOT/'db/migrations').glob('*.sql'))]
        observed = self.query('select version,checksum from schema_migration order by version',db)
        require(expected and observed.splitlines() == [f'{i}|{d}' for i,d in enumerate(expected,1)],
                'migration mismatch')

    def book(self, db=None):
        return sha(self.run(self.sql(statement('book'),db)))

    def validate(self, db=None):
        self.migrations(db)
        require(self.query(statement('sequences'),db) == 't', 'invalid sequence or next identifier')
        require(self.query(statement('assert'),db).splitlines() == ['0']*6 and
                self.query(statement('relationships'),db) == 't', 'invalid publication or delivery state')

    def binary(self, name, db=None):
        relation = f'(SELECT * FROM public."{name}" ORDER BY {ORDERED[name]})'
        return self.sql(f'COPY {relation} TO STDOUT (FORMAT binary)', db)

    def verify_reports(self, root, db=None):
        sql=(ROOT/'db/report-bindings.sql').read_text()
        args=self.sql('SELECT binding FROM ('+sql+') AS expected',db)
        with subprocess.Popen([*self.prefix,*args],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as proc:
            checked=verify_bindings(root,proc.stdout)
            require(proc.wait()==0, 'report binding query failed')
        require(self.query('SELECT count(*) FROM candidate',db)==str(checked),
                'report binding count')

    def copy_digest(self, command):
        with subprocess.Popen([*self.prefix,*command],stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as p:
            observed = hashlib.file_digest(p.stdout,'sha256').hexdigest()
            require(p.wait()==0, 'identity check failed')
            return observed

    def check_identity(self, meta, db, rebuild_event=None):
        for name in ORDERED:
            cmd=self.binary(name,db)
            expected=meta['files']['data/'+name+'.bin']
            if rebuild_event is not None:
                # Only one new audit event, one gate mutation and the
                # revocations are permitted. Check all historical rows.
                if name=='system_gate':
                    continue  # All columns checked by rebound_event.
                if name=='session':
                    expected=meta['revoked_sessions_sha256']
                if name=='audit_event':
                    cmd=self.sql(f'COPY (SELECT * FROM public.audit_event WHERE id<>{int(rebuild_event)} '
                                 'ORDER BY id) TO STDOUT (FORMAT binary)',db)
            require(self.copy_digest(cmd)==expected,'identity or evidence mismatch')

    def rebound_event(self,meta,digest,change,db):
        # A resume must not substitute a different source, point or boot
        # for the original rebind. Bind the event to the whole gate row.
        event=self.query(f"""
            SELECT e.id FROM public.audit_event e CROSS JOIN public.system_gate g
            WHERE g.singleton AND g.frozen AND g.reason='REBUILT'
              AND g.instance_id={literal(meta['new'])} AND g.version={int(meta['gate_version'])+1}
              AND g.boot_id<>'' AND e.scope_id IS NULL AND e.actor='system'
              AND e.action='REBUILT' AND e.request_id={literal(change)}
              AND e.detail={rebind_detail(meta,digest)}
            """,db)
        require(re.fullmatch('[1-9][0-9]*',event),'rebuild audit or gate mismatch')
        before,called=meta['sequences']['audit_event_id_seq'].split('|')
        require(int(event)==int(before)+(called=='t'), 'rebuild audit identity mismatch')
        return int(event)

    def export(self, dest, files, old, new, point, version, change, build=None):
        require(new != old and all(re.fullmatch(ID,i) for i in (new,old,change))
                and re.fullmatch(POINT,point), 'invalid handoff')
        require(self.query('select instance_id from system_gate') == old, 'source identity')
        self.validate()
        self.verify_reports(files)
        dest.mkdir(mode=0o700)
        (dest/'data').mkdir(mode=0o700)
        refs = self.run(self.sql(statement('references')))
        (dest/'references').write_bytes(refs)
        export_files(files,dest,refs.decode().splitlines())
        tables,seq,layout = self.catalog()
        for name in tables:
            with (dest/'data'/(name+'.bin')).open('xb') as f:
                self.run(self.binary(name),out=f)
        revoked=self.copy_digest(self.sql('COPY (SELECT token_hash,username,expires_at,true AS revoked '
            'FROM public.session ORDER BY token_hash) TO STDOUT (FORMAT binary)'))
        meta = dict(format=2,build=build,old=old,new=new,point=point,version=version,prepared_by=change,
                    gate_version=int(self.query('SELECT version FROM system_gate')),
                    revoked_sessions_sha256=revoked,
                    database=self.query('select system_identifier from pg_control_system()'),
                    layout=layout,counts=self.counts(tables),sequences=self.sequences(seq),
                    book=self.book(),files=inventory(dest))
        raw = json.dumps(meta,sort_keys=True,separators=(',',':')).encode()+b'\n'
        (dest/'manifest.json').write_bytes(raw)
        return sha(raw)

    def vacant(self, new):
        self.migrations()
        tables,_,_ = self.catalog()
        other = set(tables)-{'schema_migration','system_gate','recovery_point','audit_event'}
        require(self.query('select instance_id,frozen,version,reason from system_gate')
                == new+'|t|2|freeze' and
                self.query("select actor,action from audit_event") == 'system|GATE_freeze' and
                not any(self.counts(other).values()), 'target database is not vacant')

    def prepare(self, transfer, meta, digest, change, boot, test_only):
        self.vacant(meta['new'])
        tables, seq, layout = self.catalog()
        require(layout == meta['layout'] and set(tables) == set(meta['counts']) and
                set(seq) == set(meta['sequences']), 'binary layout mismatch')
        require(self.query('select system_identifier from pg_control_system()') != meta['database'],
                'source cluster reused')
        require(not self.query("select datname from pg_database where datname in ('recon_vacant','recon_rebuild')"),
                'previous database exists')
        schema = self.run(['pg_dump','-U',self.user,'-d',self.name,'--schema-only',
                           '--schema=public','--format=custom','--no-owner'])
        self.query(f'CREATE DATABASE {STAGE} OWNER recon_owner TEMPLATE template0','postgres')
        # PG 16 emits CREATE SCHEMA when the owner differs from the
        # template default. Only the new, empty template0 schema is expendable.
        self.query(f'REVOKE ALL ON DATABASE {STAGE} FROM PUBLIC; DROP SCHEMA public RESTRICT', STAGE)

        def structure(section):
            self.run(['pg_restore','-U',self.user,'--role=recon_owner','--no-owner',
                      '--exit-on-error','--single-transaction','--section='+section,'-d',STAGE],data=schema)

        structure('pre-data')
        for name in tables:
            with (transfer/'data'/(name+'.bin')).open('rb') as src:
                # psql must receive COPY as a separate command for the binary stream.
                self.run(self.sql('SET ROLE recon_owner',STAGE)+
                         ['-c',f'COPY public."{name}" FROM STDIN (FORMAT binary)'],src=src)
        setters = []
        for name in seq:
            value,called = meta['sequences'][name].split('|')
            require(value.isdecimal() and called in ('t','f'),'bad sequence state')
            setters.append(f"select setval('public.{name}',{int(value)},'{called}')")
        self.query(';'.join(setters),STAGE)
        structure('post-data')
        require(self.counts(tables,STAGE) == meta['counts'] and
                self.sequences(seq,STAGE) == meta['sequences'], 'row or sequence counts')
        require(self.query('select instance_id from system_gate',STAGE) == meta['old'] and
                self.query('select count(*) from pg_constraint where not convalidated',STAGE) == '0',
                'foreign key or identity mismatch')
        if test_only:
            require(self.query("select count(*) from scope where mode<>'TEST'",STAGE) == '0',
                    'test change with non-test records')
        self.validate(STAGE)
        self.verify_reports(transfer,STAGE)
        self.check_identity(meta,STAGE)
        require(self.book(STAGE) == meta['book'] and
                self.run(self.sql(statement('references'), STAGE)) == (transfer/'references').read_bytes(),
                'book or references mismatch')
        self.query(f"""BEGIN;
          SET LOCAL ROLE recon_owner;
          UPDATE session SET revoked=true WHERE NOT revoked;
          UPDATE system_gate SET instance_id={literal(meta['new'])},boot_id={literal(boot)},
            reason='REBUILT',frozen=true,version=version+1;
          INSERT INTO audit_event(actor,request_id,action,detail)
            VALUES('system',{literal(change)},'REBUILT',{rebind_detail(meta,digest,boot)});
          COMMIT""",STAGE)
        self.query('ANALYZE',STAGE)
        self.confirm(meta,digest,change,STAGE)

    def confirm(self, meta, digest, change, db):
        self.validate(db)
        event=self.rebound_event(meta,digest,change,db)
        # Preserve the high water mark even when earlier records were
        # removed. Recovery may move a sequence forward past reserved IDs.
        positions=self.sequences(meta['sequences'],db)
        for name, previous in meta['sequences'].items():
            old,old_called=previous.split('|')
            new,called=positions[name].split('|')
            floor=int(old)+(old_called=='t')+(name=='audit_event_id_seq')
            require(int(new)+(called=='t')>=floor,'restored sequence moved backwards')
        self.check_identity(meta,db,rebuild_event=event)
        require(self.book(db) == meta['book'] and
                sha(self.run(self.sql(statement('references'),db))) == meta['files']['references'],
                'unmatched book or files')
        require(self.query('select count(*) from session where not revoked',db) == '0',
                'non-revoked session after rebuild')

    def switch(self, new):
        self.vacant(new)
        require(self.query('select instance_id,frozen,reason from system_gate',STAGE)
                == new+'|t|REBUILT','unverified replacement')
        self.query(f"""BEGIN;
            ALTER DATABASE recon ALLOW_CONNECTIONS false;
            ALTER DATABASE recon RENAME TO recon_vacant;
            ALTER DATABASE {STAGE} RENAME TO recon;
            GRANT CONNECT ON DATABASE recon TO recon_owner,recon_app,recon_read,recon_backup;
            COMMIT""",'postgres')


SITE = Path('/etc/recon')
MEDIA = Path('/srv/recon-drill')
VOLUMES = Path('/srv/recon')


def verified_change(change, new, action, version, point=None):
    if __package__:
        from .change import main as approve
    else:
        from change import main as approve
    require(re.fullmatch(ID,change) and re.fullmatch(ID,new), 'expected instance and approval')
    return approve(SITE/'changes'/(change+'.json'),new,action,version,point)


def handoff(old, new, point, change, version):
    x = verified_change(change,new,'prepare-rebuild',version,point)
    require(x['source_instance'] == old and not (SITE/'installed').exists(), 'unexpected source')
    root = MEDIA/new
    socket = root/'isolated'
    require(socket.resolve(strict=True) == socket and socket.stat().st_uid == 999 and
            (socket/'.s.PGSQL.5432').is_socket(), 'standby socket')
    build = checksum(ROOT/'CHECKSUMS')
    require(checksum(root/'releases'/version/'CHECKSUMS') == build, 'original release differs')
    user = pwd.getpwuid(999)
    source = Database(('setpriv','--reuid','999','--regid',str(user.pw_gid),'--clear-groups',
                       '--no-new-privs','env','-i','HOME='+str(socket),'USER='+user.pw_name,
                       'PATH=/usr/bin:/usr/sbin:/bin','LC_ALL=C','PGHOST='+str(socket)))
    paused = """select pg_is_in_recovery() and pg_get_wal_replay_pause_state()='paused'
                and current_setting('transaction_read_only')='on' and current_setting('listen_addresses')=''
                and current_setting('recovery_target_name')="""+literal(point)
    require(source.query(paused) == 't', 'standby is not at approved recovery target')
    src = Path('/mnt/recon-backup/points')/point
    if __package__:
        from .point import database_id, verify
    else:
        from point import database_id, verify
    details = verify(src,old)
    require(source.query('select system_identifier from pg_control_system()')
            == database_id(json.loads((src/'pg-info.json').read_bytes()),details['base']),
            'wrong PostgreSQL system')
    if x.get('test_only'):
        require(source.query("select count(*) from scope where mode<>'TEST'") == '0',
                'test approval cannot export non-test records')
    source.export(root/'transfer',root,old,new,point,version,change,build)
    require(source.query(paused) == 't', 'standby left paused state')


def bind_transfer(meta, x, build):
    require(meta['old'] == x['source_instance'] and meta['point'] == x['source_point']
            and meta['build'] == build and x['change'] != meta['prepared_by'], 'wrong approved source')


def prepare_node(new, change, version, check_only):
    x = verified_change(change,new,'rebuild',version)
    digest = x['transfer_sha256']
    transfer = MEDIA/new/'transfer'
    meta = read_transfer(transfer,new,version,digest)
    bind_transfer(meta,x,checksum(ROOT/'CHECKSUMS'))
    db = Database(KUBE)
    require((SITE/'instance').read_text().strip() == new and not (SITE/'output-owner').exists(),
            'target or owner mismatch')
    marker = SITE/'rebuilding'
    if check_only:
        require(not marker.exists() and not db.query(
            "select datname from pg_database where datname in ('recon_vacant','recon_rebuild')"),
            'previous replacement')
        for name in (*AREAS,'inbox','work'):
            volume = VOLUMES/name
            require(all(p.name == '.recon-instance' or
                        (p.name == 'lost+found' and p.is_dir() and not p.is_symlink()
                         and not any(p.iterdir())) for p in volume.iterdir()), 'nonempty volume')
        db.vacant(new)
        require(db.query('select system_identifier from pg_control_system()') != meta['database'],
                'same database system')
        print('Verified transfer',meta['point'],'of',len(meta['counts']),'tables for a vacant target')
        return
    require(marker.read_text().strip() == change and not marker.is_symlink(), 'replacement journal')
    require(db.query('select frozen from system_gate') == 't', 'not frozen')
    if db.query("select datname from pg_database where datname='recon_vacant' and not datallowconn"):
        db.confirm(meta,digest,change,'recon')
        restore_files(transfer,VOLUMES,meta)
        print('Confirmed prior switch. Keeping replacement frozen.')
        return
    db.vacant(new)
    restore_files(transfer,VOLUMES,meta)
    for area in AREAS:
        subprocess.run(['sync','-f',VOLUMES/area],check=True)
    if not db.query("select datname from pg_database where datname='recon_rebuild'"):
        boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        db.prepare(transfer,meta,digest,change,boot,x.get('test_only',False))
    else:
        # No automatic dropping, reloading or overwriting a partial stage.
        db.confirm(meta,digest,change,STAGE)
    require(x == verified_change(change,new,'rebuild',version) and
            not (SITE/'output-owner').exists() and checksum(transfer/'manifest.json') == digest,
            'approval or ownership changed')
    db.switch(new)
    db.confirm(meta,digest,change,'recon')
    print('Verified schema, accounts, approvals, deliveries, audit, references, book and session revocation')
    print('work inventory sha256:',meta['book'])


def main(argv):
    require(os.geteuid() == 0 and os.path.samestat(os.fstat(9),os.stat('/run/recon-ops.lock')),
            'run from restore-isolated.sh or rebuild.sh under exclusive lock')
    fcntl.flock(9,fcntl.LOCK_EX | fcntl.LOCK_NB)
    version = (ROOT/'version').read_text().strip()
    if len(argv) == 5 and argv[0] == 'export':
        handoff(*argv[1:],version)
    elif len(argv) == 3 and argv[0] in ('check','stage'):
        prepare_node(*argv[1:],version,argv[0] == 'check')
    else:
        require(False, 'invalid replacement command')


if __name__ == '__main__':
    os.umask(0o077)
    try:
        main(sys.argv[1:])
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        raise SystemExit('BLOCKED replacement verification failed ('+type(exc).__name__+')')
