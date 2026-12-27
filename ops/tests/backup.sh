#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
if ops/backup.sh; then exit 1; fi
if ops/check-volumes.sh missing 2>/dev/null; then exit 1; fi
PYTHONPATH=ops python3 -B - <<'PY'
from point import seal,verify
from release import checksum
from pathlib import Path
from tempfile import TemporaryDirectory
import json
with TemporaryDirectory() as tmp:
    root=Path(tmp)/'recon_20261218T010203Z'
    d=root/'reports/01'
    d.mkdir(parents=True)
    parts=[]
    for name in ['summary.json','differences.csv','control-totals.csv']:
        (d/name).write_text(name)
        parts.append(dict(name=name,bytes=len(name),sha256=checksum(d/name)))
    m=d/'manifest.json'
    m.write_text(json.dumps({'files':parts}))
    (root/'refs').write_text('reports|01|'+checksum(m)+'\npoint|100|C\n')
    (root/'config').mkdir()
    (root/'config/instance').write_text('TEST')
    (root/'config/installed').write_text('1.0.0')
    b={'name':'recon','status':{'code':0},'backup':[dict(error=False,label='L1',timestamp={'stop':50},archive={'start':'A','stop':'B'})]}
    (root/'pg-info.json').write_text(json.dumps([b]))
    seal(root)
    assert verify(root,'TEST')['base']=='L1'
    # A complete byte inventory may still bind inconsistent point metadata.
    info=root/'point.json'
    sums=root/'CHECKSUMS'
    original=info.read_bytes()
    inventory=sums.read_text()
    digest=checksum(info)
    for modification in (dict(release='wrong'),dict(files=2),dict(from_wal='A2'),dict(created=80)):
        info.write_text(json.dumps(json.loads(original)|modification))
        sums.write_text(inventory.replace(digest,checksum(info)))
        try: verify(root,'TEST')
        except SystemExit as e: assert 'point' in str(e)
        else: raise AssertionError('inconsistent metadata accepted')
    sums.write_text(inventory)
    info.write_bytes(original)
    (d/'summary.json').write_text('bad')
    try: verify(root,'TEST')
    except SystemExit as e: assert 'expected' in str(e)
    else: raise AssertionError('corruption accepted')
print('mount refusal, file inventory, recovery point and damage checks OK')
PY
python3 -B - <<'PYTEST'
from ops.point import snapshot_cluster,verify_cluster
from ops.release import checksum
from tempfile import TemporaryDirectory
from pathlib import Path
from contextlib import closing
import sqlite3
with TemporaryDirectory() as tmp:
    live_file=Path(tmp)/'live.db'
    dest=Path(tmp)/'k3s.db'
    with closing(sqlite3.connect(live_file)) as live:
        assert live.execute('PRAGMA journal_mode=WAL').fetchone()[0]=='wal'
        live.execute('create table t(x integer)')
        live.execute('create table kine(id int,name text,deleted int,value blob)')
        uid=b'3934ae7d-b02e-4d48-844f-5237c632aa18'
        live.execute('insert into kine values(1,?,0,?)',('/registry/namespaces/recon',b'protobuf'+uid+b'body'))
        live.execute('insert into t values(1)')
        live.commit()
        snapshot_cluster(live_file,dest)
        assert live.execute('PRAGMA journal_mode').fetchone()[0]=='wal'
        live.execute('insert into t values(2)')
        live.commit()
        try: snapshot_cluster(live_file,dest)
        except FileExistsError: pass
        else: raise AssertionError('overwrote cluster snapshot')
    before=checksum(dest)
    for _ in range(2):
        verify_cluster(dest,uid.decode())
    try: verify_cluster(dest,'9934ae7d-b02e-4d48-844f-5237c632aa18')
    except SystemExit: pass
    else: raise AssertionError('accepted a foreign cluster namespace')
    with closing(sqlite3.connect(dest.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        assert db.execute('select * from t').fetchall()==[(1,)]
    assert before==checksum(dest) and list(Path(tmp).glob('k3s.db*'))==[dest]
    Path(str(dest)+'-wal').write_bytes(b'pending')
    try: verify_cluster(dest)
    except SystemExit: pass
    else: raise AssertionError('accepted unsealed WAL')
print('online SQLite WAL copy, namespace UID, read-only checks, snapshot immutability and overwrite guard OK')
PYTEST
if [[ $EUID == 0 || $(postgres --version) != *' 16.'* ]] || ! command -v initdb >/dev/null; then
    echo 'BLOCKED require non-root and PostgreSQL 16 for WAL marker test'
    exit 3
fi
python3 -B - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
import re,subprocess
with TemporaryDirectory(prefix='recon-wal-') as db:
    subprocess.run(['initdb','--no-locale','-E','UTF8','-D',db,'-A','trust','-U','postgres'],
                   check=True,capture_output=True)
    sql='create role recon_app; create role recon_backup; create role recon_read; create table schema_migration(version int,checksum text);\n'
    sql+='\n'.join(f.read_text() for f in sorted(Path('db/migrations').glob('*.sql')))
    name='recon_20261218T000000Z'
    sql+='\n'+Path('deploy/backup/point.sql').read_text().replace(":'point'", f"'{name}'").replace(':file_references',Path('deploy/backup/references.sql').read_text())
    sql+='\nselect pg_switch_wal();\nset role recon_read;\n'
    sql+=Path('deploy/backup/book.sql').read_text()+'\n\n'
    result=subprocess.run(['postgres','--single','-j','-D',db,'-c','logging_collector=off','postgres'],
                          input=sql,capture_output=True,text=True,check=True)
    assert not re.search(r'ERROR:|FATAL:',result.stderr),result.stderr[:900]
    assert re.search(r'pg_walfile_name = "[A-F0-9]{24}"',result.stdout)
    assert 'pg_switch_wal = "' in result.stdout
print('PostgreSQL 16 standalone restore point, WAL switch and read-role work inventory OK. No repository restore performed.')
PY
