"""Check file references in a WAL-aligned recovery point, with a separate byte inventory."""
from contextlib import closing
import configparser
import io
import hashlib
import sqlite3
import json
import os
from pathlib import Path
import re
import sys
import time

if __package__:
    from .release import checksum, inventory, require
else:
    from release import checksum, inventory, require



def restore_config(root):
    """Keep the dedicated UID out of the database service account's paths."""
    require(re.fullmatch(r'(?:/[a-zA-Z0-9_-]+)+',str(root)), 'invalid restore directory')
    settings = configparser.ConfigParser(interpolation=None)
    settings.read_string((Path(__file__).resolve().parents[1]/'deploy/backup/pgbackrest.conf').read_text())
    settings['global'].update({'lock-path':str(root/'tmp'), 'spool-path':str(root/'spool'),
                               'log-path':str(root/'tmp')})
    settings['recon'].update({'pg1-path':str(root/'data'), 'pg1-socket-path':str(root)})
    out = io.StringIO()
    settings.write(out, space_around_delimiters=False)
    return out.getvalue()


def verify_cluster(db, namespace=None):
    # A complete SQLite backup is one immutable file. Do not create a new WAL
    # or a shared memory file by verifying a sealed recovery point.
    require(db.is_file() and not db.is_symlink() and db.stat().st_size>0,'missing cluster snapshot')
    for suffix in ('-wal','-journal'):
        extra=Path(str(db)+suffix)
        require(not extra.exists() or extra.stat().st_size==0,'cluster snapshot requires journal replay')
    with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro&immutable=1',uri=True)) as check:
        require(check.execute('PRAGMA quick_check').fetchall()==[('ok',)], 'cluster snapshot corrupt')
        require(check.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]>0,
                'empty cluster snapshot')
        if namespace is not None:
            require(re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', namespace),
                    'invalid expected namespace UID')
            # The locked K3s build stores namespaces as Kubernetes protobuf
            # in kine. Do not inspect Secret values or log serialized objects.
            row = check.execute(
                "SELECT deleted, instr(value,?) > 0 FROM kine "
                "WHERE name='/registry/namespaces/recon' ORDER BY id DESC LIMIT 1",
                (namespace.encode('ascii'),)).fetchone()
            require(row == (0,1), 'cluster snapshot does not match the active namespace UID')


def snapshot_cluster(source,dest, namespace=None):
    require(source.is_file() and not source.is_symlink() and source.stat().st_size>0,
            'missing cluster datastore')
    # Refuse to open or replace any previous database, even on a failed retry.
    with dest.open('xb'):
        pass
    deadline=time.monotonic()+180
    def check_time(status,remaining,total):
        if time.monotonic()>deadline:
            raise TimeoutError('cluster backup exceeded 180 seconds')
    with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=ro',uri=True,timeout=15)) as live:
        with closing(sqlite3.connect(dest)) as copy:
            live.backup(copy,pages=1024,progress=check_time,sleep=0.2)
            # Change journal mode only on the new independent copy.
            require(copy.execute("PRAGMA journal_mode=DELETE").fetchone()==('delete',),'cluster journal mode')
    verify_cluster(dest, namespace)


PART_NAME=r'[A-Za-z0-9][A-Za-z0-9._-]{0,119}\.csv'
DAY_DIR=r'[A-Za-z0-9][A-Za-z0-9_-]{2,63}/[0-9]{4}-[0-9]{2}-[0-9]{2}/[AB]/[1-9][0-9]{0,9}/'
HEX=r'[a-f0-9]{64}'


def checked_upload(key,digest):
    require(re.fullmatch(HEX,digest) and
            (key=='conflict-'+digest or re.fullmatch(DAY_DIR+'(manifest[.]json|'+PART_NAME+')',key)),
            'invalid upload reference')
    return key


def upload_list(rows):
    # No rsync option, directory, wildcard, parent traversal, line break or
    # unregistered temporary upload can reach --files-from via this list.
    yield '.recon-instance'
    for row in rows:
        if row.startswith('uploads|'):
            _,key,digest=row.split('|')
            yield checked_upload(key,digest)


def verify_quarantine(directory,digest):
    # The intake archive key hashes the concatenated lowercase digests of
    # actual bytes. A malformed manifest is archived alone. Never require
    # damaged input to agree with the sender's declared hash or byte count.
    require(re.fullmatch(HEX,directory.name),'invalid quarantine archive')
    combined=hashlib.sha256(digest.encode('ascii'))
    names={'manifest.json'}
    if combined.hexdigest()!=directory.name:
        manifest=json.loads((directory/'manifest.json').read_bytes())
        parts=manifest['parts']
        require(0<len(parts)==manifest['part_count']<=1000,'invalid quarantine parts')
        for index,part in enumerate(parts,1):
            name=part['name']
            require(part['part_no']==index and re.fullmatch(PART_NAME,name) and name not in names,
                    'invalid quarantine part')
            file=directory/name
            require(file.is_file() and not file.is_symlink(),'quarantine part unavailable')
            combined.update(checksum(file).encode('ascii'))
            names.add(name)
    require(combined.hexdigest()==directory.name,'changed quarantined bytes')
    marker=directory/'.uploaded'
    if marker.exists():
        require(marker.is_file() and not marker.is_symlink(),'invalid channel marker')
        names.add(marker.name)
    require({p.name for p in directory.iterdir()}==names,'unexpected quarantine contents')


def verify_refs(root, refs):
    for row in refs:
        kind,key,digest=row.split('|')
        require(kind in ('reports','archive','quarantine','uploads') and re.fullmatch(HEX,digest),
                'reference format')
        if kind=='uploads':
            file=root/'uploads'/checked_upload(key,digest)
            require(file.resolve()==file and file.is_file() and checksum(file)==digest,
                    'missing or damaged committed upload')
            continue
        area='archive' if kind=='quarantine' else kind
        directory=root/area/key
        require(key and not Path(key).is_absolute() and '..' not in Path(key).parts
                and directory.resolve()==directory,'unsafe key')
        m=directory/'manifest.json'
        require(m.is_file() and not m.is_symlink() and m.stat().st_size<=1048576,'manifest unavailable')
        require(checksum(m)==digest,'manifest digest')
        if kind=='quarantine':
            require(re.fullmatch(DAY_DIR+HEX,key),'quarantine reference format')
            verify_quarantine(directory,digest)
            continue
        data=json.loads(m.read_bytes())
        if kind=='reports':
            items=data['files']
            require(len(items)==3 and {i['name'] for i in items}==
                    {'summary.json','differences.csv','control-totals.csv'},'report contents')
        else:
            items=data['parts']
            require(0<len(items)==data['part_count']<=1000,'source contents')
        for i in items:
            f=directory/i['name']
            require(f.is_file() and f.parent==directory and not f.is_symlink() and
                    f.stat().st_size==i['bytes'] and checksum(f)==i['sha256'],'file digest')


def verify_bindings(root, rows):
    """Compare the frozen, per-attempt DB metadata with the checked report.

    Consume one JSON record at a time. A matching byte inventory alone
    cannot establish which revision, snapshot or build produced the files.
    """
    def canonical(value):
        return json.dumps(value, sort_keys=True, allow_nan=False, separators=(',', ':'))

    def read(file):
        require(file.resolve(strict=True)==file and file.is_file() and
                file.stat().st_size <= 1048576, 'report binding path')
        return file.read_bytes()

    checked=0
    try:
        for line in rows:
            expected=json.loads(line)
            key=expected.pop('artifact')
            digest=expected.pop('digest')
            require(expected.pop('controls_valid') is True and re.fullmatch(HEX,digest)
                    and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{2,63}/[0-9]{4}-[0-9]{2}-[0-9]{2}/[1-9][0-9]{0,9}/[1-9][0-9]{0,18}',key)
                    and key=='{scope_id}/{business_date}/{revision}/{attempt_id}'.format(**expected),
                    'report binding identity')
            require(set(expected)=={'scope_id','business_date','revision','attempt_id','snapshot_id',
                    'rule_version','build','digest_a','digest_b','content_digest','summary'},
                    'report binding columns')
            folder=root/'reports'/key
            index=read(folder/'manifest.json')
            require(hashlib.sha256(index).hexdigest()==digest,'report binding digest')
            manifest=json.loads(index)
            require(canonical({k:manifest[k] for k in expected})==canonical(expected)
                    and canonical(json.loads(read(folder/'summary.json')))==canonical(expected['summary']),
                    'report binding metadata or summary')
            checked+=1
    except (KeyError, TypeError, AttributeError, OSError, RuntimeError, ValueError):
        raise SystemExit('BLOCKED report binding unreadable') from None
    return checked


def latest(info, label=None):
    require(len(info)==1 and info[0]['name']=='recon' and info[0]['status']['code']==0,'repository unhealthy')
    backups=[b for b in info[0]['backup'] if not b['error']]
    selected=next(b for b in reversed(backups) if not label or b['label']==label)
    require(selected['archive']['start'] and selected['archive']['stop'],'incomplete WAL')
    for dep in selected.get('reference') or []:
        require(any(b['label']==dep for b in backups),'missing parent backup')
    return selected


def database_id(info, label):
    backup=latest(info,label)
    ref=backup['database']
    cluster,=(row for row in info[0]['db'] if row['id']==ref['id'] and row['repo-key']==ref['repo-key'])
    require(str(cluster['version'])=='16' and re.fullmatch('[1-9][0-9]{0,19}',str(cluster['system-id'])),
            'database identity or major version')
    return str(cluster['system-id'])


def seal(root):
    rows=(root/'refs').read_text().splitlines()
    _,timestamp,target=rows.pop().split('|')
    verify_refs(root,rows)
    b=latest(json.loads((root/'pg-info.json').read_text()))
    require(int(timestamp)>=b['timestamp']['stop'],'base newer than target')
    meta={'instance':(root/'config/instance').read_text().strip(),'name':root.name.removesuffix('.partial'),
          'epoch':int(timestamp),'base':b['label'],'from_wal':b['archive']['start'],'through_wal':target,
          'release':(root/'config/installed').read_text().strip(),'device':os.stat(root).st_dev,
          'files':len(rows),'created':int(time.time())}
    (root/'point.json').write_text(json.dumps(meta,indent=2)+'\n')
    with (root/'CHECKSUMS').open('x') as out:
        for f in sorted(root.rglob('*')):
            require(not f.is_symlink() and (f.is_dir() or f.is_file()), 'unexpected file')
            if f.is_file() and f!=root/'CHECKSUMS':
                print(checksum(f), f.relative_to(root).as_posix(), sep='  ',file=out)


def verify(root, instance):
    inventory(root,'CHECKSUMS')
    meta=json.loads((root/'point.json').read_text())
    require(meta['instance']==instance==(root/'config/instance').read_text().strip()
            and root.name==meta['name'] and meta['release']==(root/'config/installed').read_text().strip(),
            'point identity or version')
    rows=(root/'refs').read_text().splitlines()
    verify_refs(root,rows[:-1])
    require(rows[-1]==f"point|{meta['epoch']}|{meta['through_wal']}",'point mismatch')
    base=latest(json.loads((root/'pg-info.json').read_text()),meta['base'])
    require(meta['files']==len(rows)-1 and meta['from_wal']==base['archive']['start']
            and base['timestamp']['stop']<=meta['epoch']<=meta['created'],
            'point references, base or time')
    return meta


if __name__=='__main__':
    if sys.argv[1]=='restore-config':
        print(restore_config(Path(sys.argv[2])),end='')
    elif sys.argv[1]=='snapshot-cluster':
        dest = Path(sys.argv[3])
        snapshot_cluster(Path(sys.argv[2]),dest,(dest.parent/'config/namespace-uid').read_text().strip())
    elif sys.argv[1]=='verify-cluster':
        db = Path(sys.argv[2])
        verify_cluster(db,(db.parent/'config/namespace-uid').read_text().strip())
    elif sys.argv[1]=='chain':
        latest(json.load(sys.stdin),sys.argv[2])
    elif sys.argv[1]=='database-id':
        print(database_id(json.load(sys.stdin),sys.argv[2]))
    elif sys.argv[1]=='seal':
        seal(Path(sys.argv[2]))
    elif sys.argv[1]=='upload-list':
        with Path(sys.argv[2]).open() as f:
            for path in upload_list(line.rstrip('\n') for line in f):
                print(path)
    elif sys.argv[1]=='refs':
        verify_refs(Path(sys.argv[2]),sys.stdin.read().splitlines())
    elif sys.argv[1]=='bindings':
        print('Verified report bindings',verify_bindings(Path(sys.argv[2]),sys.stdin))
    elif sys.argv[1]=='verify':
        print(verify(Path(sys.argv[2]),sys.argv[3])['base'])
    else:
        raise SystemExit(2)
