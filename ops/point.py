"""Check file references in a WAL-aligned recovery point, with a separate byte inventory."""
import json
import os
from pathlib import Path
import re
import sys
import time

from release import checksum, inventory, require


def verify_refs(root, refs):
    for row in refs:
        kind,key,digest=row.split('|')
        require(kind in ('reports','archive') and re.fullmatch('[0-9a-f]{64}', digest), 'reference format')
        directory=root/kind/key
        require(not Path(key).is_absolute() and '..' not in Path(key).parts and directory.resolve()==directory, 'unsafe key')
        m=directory/'manifest.json'
        require(m.is_file() and not m.is_symlink() and m.stat().st_size<=1048576, 'manifest unavailable')
        data=json.loads(m.read_text())
        require(checksum(m)==digest,'manifest digest')
        if kind=='reports':
            require(checksum(m)==digest,'report digest')
            items=data['files']
            require({i['name'] for i in items}=={'summary.json','differences.csv','control-totals.csv'},'report contents')
        else:
            items=data['parts']
            require(len(items)==data['part_count']>0,'source contents')
        for i in items:
            f=directory/i['name']
            require(f.is_file() and f.parent==directory and not f.is_symlink() and f.stat().st_size==i['bytes'] and checksum(f)==i['sha256'],'file digest')


def latest(info, label=None):
    require(len(info)==1 and info[0]['name']=='recon' and info[0]['status']['code']==0,'repository unhealthy')
    backups=[b for b in info[0]['backup'] if not b['error']]
    selected=next(b for b in reversed(backups) if not label or b['label']==label)
    require(selected['archive']['start'] and selected['archive']['stop'],'incomplete WAL')
    for dep in selected.get('reference') or []:
        require(any(b['label']==dep for b in backups),'missing parent backup')
    return selected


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
    require(meta['instance']==instance and root.name==meta['name'],'point identity')
    rows=(root/'refs').read_text().splitlines()
    verify_refs(root,rows[:-1])
    require(rows[-1]==f"point|{meta['epoch']}|{meta['through_wal']}",'point mismatch')
    latest(json.loads((root/'pg-info.json').read_text()),meta['base'])
    return meta


if __name__=='__main__':
    if sys.argv[1]=='chain':
        latest(json.load(sys.stdin),sys.argv[2])
    elif sys.argv[1]=='seal':
        seal(Path(sys.argv[2]))
    elif sys.argv[1]=='refs':
        verify_refs(Path(sys.argv[2]),sys.stdin.read().splitlines())
    elif sys.argv[1]=='verify':
        print(verify(Path(sys.argv[2]),sys.argv[3])['base'])
    else:
        raise SystemExit(2)
