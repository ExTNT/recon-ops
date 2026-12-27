"""Read a signed handover once and emit only validated query parameters."""
from datetime import datetime, timezone
from pathlib import Path
import re
import sys

from release import require, checksum
from signed_record import record, reviewers, verified_bytes


HASHES = ('release_sha256','inventory_sha256','point_sha256')


def bindings(root, points, point, inventory):
    require(isinstance(point,str) and re.fullmatch('recon_[0-9]{8}T[0-9]{6}Z',point),'invalid point')
    require(re.fullmatch('[a-f0-9]{64}',inventory),'invalid inventory')
    manifests=(root/'CHECKSUMS',points/point/'CHECKSUMS')
    require(all(p.resolve()==p and p.is_file() and p.stat().st_size for p in manifests),
            'missing or indirect handover manifest')
    return dict(release_sha256=checksum(manifests[0]),inventory_sha256=inventory,
                point_sha256=checksum(manifests[1]))


def validate(data,instance,release,now):
    require(isinstance(data,dict),'invalid handover')
    require(data.get('instance')==instance and data.get('release')==release,'different release or instance')
    require(all(isinstance(data.get(k),str) and re.fullmatch('[a-f0-9]{64}',data[k])
                for k in HASHES),'missing handover digests')
    reviewers(data.get('operator'),data.get('reviewer'))
    for name in ('boot_review','recovery_test','failure_test','issues_register'):
        ref=data.get(name)
        require(isinstance(ref,str) and ref==ref.strip() and 1<=len(ref)<=256 and ref.isprintable(),
                'missing or invalid evidence reference')
    point=data.get('backup_point')
    require(isinstance(point,str) and re.fullmatch('recon_[0-9]{8}T[0-9]{6}Z',point),'invalid recovery point')
    instant=data.get('completed_at')
    require(isinstance(instant,str) and re.fullmatch(
        r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})',instant),
        'timestamp with offset required')
    try:
        completed=datetime.fromisoformat(instant.replace('Z','+00:00'))
    except ValueError:
        raise SystemExit('BLOCKED invalid handover timestamp') from None
    require(0<completed.timestamp() and completed<=now,'invalid completion time')
    ids=[str(data.get(k)) for k in ('batch_one','batch_two')]
    require(all(re.fullmatch(r'[1-9][0-9]{0,18}',i) and int(i)<2**63 for i in ids)
            and ids[0]!=ids[1],'two distinct batch IDs required')
    return point,*ids,format(completed.timestamp(),'.6f')


def checked(path, public, instance, release, inventory, root, points, now):
    data=record(verified_bytes(path,Path(str(path)+'.sig'),public))
    fields=validate(data,instance,release,now)
    observed=bindings(root,points,fields[0],inventory)
    require(all(data[k]==observed[k] for k in HASHES),'different release, documents or backup inventory')
    return (*fields,observed['release_sha256'],observed['point_sha256'])


def check_point(meta, completed, release):
    require(type(meta.get('epoch')) is int and type(meta.get('created')) is int
            and 0 < meta['epoch'] <= meta['created'] <= completed and meta.get('release')==release,
            'incompatible or unfinished handover point')


if __name__=='__main__':
    root=Path(__file__).resolve().parents[1]
    points=Path('/mnt/recon-backup/points')
    if sys.argv[1]=='--info':
        for k,v in bindings(root,points,sys.argv[2],sys.argv[3]).items():
            print(k+'='+v)
    elif sys.argv[1]=='--check-point':
        check_point(record(Path(sys.argv[2]).read_bytes()),float(sys.argv[3]),sys.argv[4])
    else:
        path=Path(sys.argv[1])
        print(*checked(path,Path('/etc/recon/handover-review.pub'),sys.argv[2],sys.argv[3],
                       sys.argv[4],root,points,datetime.now(timezone.utc)))
