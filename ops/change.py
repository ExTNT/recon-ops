"""Validate the local change record and window. Organizational approval is external."""
import datetime as dt
import json
from pathlib import Path
import stat
import sys


def validate(x, instance, action, target, now):
    if not all(x.get(key) for key in ('change','operator','reviewer','reason','backup','from_version','to_version','expires','starts','approved','actions')):
        raise ValueError('missing change metadata')
    if x.get('instance')!=instance or x['operator']==x['reviewer'] or x['approved'] is not True:
        raise ValueError('approval')
    if action not in x['actions'] or not isinstance(x['actions'],list) or target and x['to_version']!=target:
        raise ValueError('action or version')
    if not dt.datetime.fromisoformat(x['starts']) <= now < dt.datetime.fromisoformat(x['expires']):
        raise ValueError('change window')


if __name__=='__main__':
    p=Path(sys.argv[1])
    s=p.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_uid!=0 or s.st_mode & 0o077:
        raise SystemExit('BLOCKED approval file permissions')
    x=json.loads(p.read_text())
    if x['change']!=p.stem:
        raise SystemExit('BLOCKED change identity')
    validate(x,*sys.argv[2:],dt.datetime.now(dt.timezone.utc))
