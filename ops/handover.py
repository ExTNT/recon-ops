"""Read a signed handover once and emit only validated query parameters."""
from datetime import datetime, timezone
from pathlib import Path
import re
import sys

from release import require
from signed_record import record, reviewers, verified_bytes


def validate(data,instance,release,now):
    require(data.get('instance')==instance and data.get('release')==release,'different release or instance')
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


if __name__=='__main__':
    path=Path(sys.argv[1])
    data=record(verified_bytes(path,Path(str(path)+'.sig'),Path('/etc/recon/handover-review.pub')))
    print(*validate(data,sys.argv[2],sys.argv[3],datetime.now(timezone.utc)))
