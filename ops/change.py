"""Validate the local change record and window. Organizational approval is external."""
import datetime as dt
import json
import hashlib
import os
from pathlib import Path
import re
import stat
import sys

HOLDS = {'hold-evidence', 'release-evidence'}
ACTIONS = HOLDS | {
    'activate', 'upgrade', 'rollback', 'drill', 'resume', 'restore', 'rotate', 'enroll',
    'qualify', 'prepare-rebuild', 'rebuild', 'freeze', 'review-day', 'review-outbox', 'review-download',
}


def decode(raw):
    def invalid_number(_):
        raise ValueError('non-finite change field')

    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError('duplicate change fields')
        return obj
    if len(raw) > 65536:
        raise ValueError('change too large')
    return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid_number)


def window(x, now):
    """Return planning times in UTC. This does not approve a change."""
    def utc(value):
        if not isinstance(value, str):
            raise ValueError('expected timestamp')
        parsed = dt.datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            raise ValueError('timestamp requires offset')
        return parsed.astimezone(dt.timezone.utc)

    reserve = ('rollback_seconds', 'rerun_seconds', 'review_seconds', 'receipt_seconds', 'margin_seconds')
    if not isinstance(x, dict) or 'starts' not in x or now.tzinfo is None:
        raise ValueError('expected window')
    budget = x.get('cutover_budget')
    if (not isinstance(budget, dict) or set(budget) != set(reserve) | {'business_deadline', 'switch_seconds'}
            or any(type(budget[k]) is not int or budget[k] <= 0 for k in (*reserve, 'switch_seconds'))):
        raise ValueError('expected positive durations in seconds')
    seconds = sum(budget[k] for k in reserve)
    try:
        deadline = utc(budget['business_deadline'])
        abandon = deadline - dt.timedelta(seconds=seconds)
        starts = utc(x['starts'])
        expires = utc(x['expires']) if 'expires' in x else abandon
        # The database writer gate is checked in whole Unix seconds.
        limit = min(expires, abandon).replace(microsecond=0)
        before = limit - dt.timedelta(seconds=budget['switch_seconds'])
    except OverflowError as exc:
        raise ValueError('change timing outside date range') from exc
    slack = before - max(starts, now.astimezone(dt.timezone.utc))
    return dict(business_deadline_utc=deadline.isoformat(), reserve_seconds=seconds,
                abandon_by_utc=abandon.isoformat(), window_end_utc=limit.isoformat(),
                switch_seconds=budget['switch_seconds'], start_before_utc=before.isoformat(),
                slack_seconds=slack // dt.timedelta(seconds=1),
                fits=expires <= abandon and slack >= dt.timedelta(seconds=1))


def plan_command():
    path = Path(os.getenv('RECON_CHANGE_PLAN', ''))
    if (not path.is_absolute() or path.resolve(strict=True) != path or not path.is_file()
            or path.stat().st_size > 65536):
        raise SystemExit('BLOCKED set RECON_CHANGE_PLAN to an absolute path to a planning record')
    result = window(decode(path.read_bytes()), dt.datetime.now(dt.timezone.utc))
    print(json.dumps(result, sort_keys=True, indent=2))
    if not result['fits']:
        raise SystemExit('BLOCKED proposed window exceeds latest exit or insufficient remaining time')


def check_journal(path, raw, *, required=False):
    if (required and not path.exists()) or path.is_symlink() or (path.exists() and
            (path.resolve() != path or not path.is_file() or path.stat().st_size != len(raw)
             or path.read_bytes() != raw)):
        raise ValueError('approval changed after opening journal')


def validate(x, instance, action, target, now, *, begin=False):
    keys = ('instance', 'change', 'operator', 'reviewer', 'reason', 'backup',
            'from_version', 'to_version', 'expires', 'starts')
    if not isinstance(x, dict) or any(not isinstance(x.get(k), str) or not x[k].strip() or
                                      x[k] != x[k].strip() for k in keys):
        raise ValueError('missing change metadata')
    if (x['instance'] != instance or x['operator'].casefold() == x['reviewer'].casefold()
            or x.get('approved') is not True):
        raise ValueError('approval')
    actions = x.get('actions')
    if (not isinstance(actions, list) or action not in actions
            or any(not isinstance(item, str) or item not in ACTIONS for item in actions)
            or len(set(actions)) != len(actions) or target and x['to_version'] != target):
        raise ValueError('action or version')
    starts, expires = (dt.datetime.fromisoformat(x[key]) for key in ('starts', 'expires'))
    if starts.tzinfo is None or expires.tzinfo is None or not starts <= now < expires:
        raise ValueError('change window')
    if action in ('upgrade','activate','drill') and 'cutover_budget' in x:
        if not window(x, now if begin else starts)['fits']:
            raise ValueError('insufficient cutover or recovery time')


def bind(x, action, installed, environment, restore_point=None):
    if x.get('test_only', False) is not False and (x.get('test_only') is not True or environment != 'isolated'):
        raise ValueError('test approval outside isolation')
    if not re.fullmatch(r'recon_[0-9]{8}T[0-9]{6}Z', x['backup']):
        raise ValueError('backup identity')
    if action=='review-download':
        if __package__:
            from .signed_record import reviewers
        else:
            from signed_record import reviewers
        reviewers(x.get('operator'),x.get('reviewer'))
        if (x['actions']!=[action] or x.get('decision') not in ('NO_COMPLETE_COPY','COPY_VERIFIED')
                or x.get('outcome') not in ('UNKNOWN','IN_PROGRESS','LEGACY')
                or any(type(x.get(key)) is not int or not 0<x[key]<=9223372036854775807
                       for key in ('start_event_id','report_id','delivery_id'))
                or any(not isinstance(x.get(key),str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{2,63}',x[key])
                       for key in ('scope_id','recipient','change'))
                or any(not isinstance(x.get(key),str) or not re.fullmatch(r'[a-f0-9]{64}',x[key])
                       for key in ('evidence_sha256','report_digest','_verified_sha256'))):
            raise ValueError('invalid download review')
    if action in HOLDS:
        if __package__:
            from .signed_record import reviewers
        else:
            from signed_record import reviewers
        reviewers(x.get('operator'), x.get('reviewer'))
        if (x.get('actions') != [action] or
                not all(isinstance(x.get(key),str) and re.fullmatch(r'[A-Za-z0-9_-]{3,64}',x[key])
                        for key in ('change','scope_id','hold_id')) or
                (x['change'] == x['hold_id']) != (action == 'hold-evidence')):
            raise ValueError('wrong hold target')
    if action in ('prepare-rebuild', 'rebuild'):
        if (x.get('actions') != [action] or x.get('old_writer_fenced') is not True
                or not re.fullmatch(r'[A-Za-z0-9_-]{3,64}', x.get('source_instance', ''))
                or x['source_instance'] == x['instance']):
            raise ValueError('isolated source required')
        if action == 'rebuild' and (
                x.get('post_point_reconciled') is not True
                or not re.fullmatch(r'recon_[0-9]{8}T[0-9]{6}Z', x.get('source_point', ''))
                or not all(re.fullmatch(r'[a-f0-9]{64}', x.get(field, ''))
                           for field in ('transfer_sha256', 'delivery_review_sha256'))):
            raise ValueError('review and transfer identity')
    if action in ('restore', 'prepare-rebuild'):
        if environment != 'isolated' or x['backup'] != restore_point:
            raise ValueError('restore point or environment')
    if action in ('upgrade', 'rollback'):
        if installed not in (x['from_version'], x['to_version']) or x['from_version'] == x['to_version']:
            raise ValueError('installed version')
    elif installed != x['from_version'] or installed != x['to_version']:
        raise ValueError('operation bound to another version')


def check_point(record, point):
    if (not isinstance(point, dict) or point.get('instance') != record['instance']
            or point.get('name') != record['backup'] or point.get('release') != record['from_version']):
        raise ValueError('wrong backup or release')


def gate_until(approved, action, name, point, now):
    # Jobs can queue after the last shell check. Carry an absolute bound to
    # the gate transaction, rounded down so it can never extend the window.
    expiry = dt.datetime.fromisoformat(approved['expires'])
    if expiry.tzinfo is None:
        raise ValueError('change expiry')
    limit = int(expiry.timestamp())
    if action in ('activate', 'drill'):
        if not re.fullmatch('recon_[0-9]{8}T[0-9]{6}Z', name):
            raise ValueError('verified recovery point required')
        check_point(approved | {'backup': name}, point)
        epoch = point.get('epoch')
        if type(epoch) is not int or epoch <= 0 or epoch > now.timestamp():
            raise ValueError('invalid recovery time')
        limit = min(limit, epoch + 900)
    elif action != 'resume' or name or point is not None:
        raise ValueError('unrecognized gate action')
    if limit <= now.timestamp():
        raise ValueError('gate window expired')
    return limit


def gate_command(path, instance, action, target, name):
    approval = main(path, instance, action, target, opening=True)
    point = None
    if action in ('activate', 'drill'):
        # The caller holds the exclusive maintenance lock from before
        # check-backup.sh through the end of the maintenance Job.
        repo = Path('/mnt/recon-backup')
        if not re.fullmatch('recon_[0-9]{8}T[0-9]{6}Z', name) or (repo/'latest').read_text().strip()!=name:
            raise ValueError('verified point changed')
        metadata = repo/'points'/name/'point.json'
        if metadata.resolve(strict=True) != metadata:
            raise ValueError('invalid point path')
        point = decode(metadata.read_bytes())
    print(gate_until(approval,action,name,point,dt.datetime.now(dt.timezone.utc)))


def reviewed_transfer(path, action, public_key):
    if __package__:
        from .signed_record import verified_bytes, checked_file
    else:
        from signed_record import verified_bytes, checked_file
    raw = verified_bytes(path, Path(str(path)+'.sig'), public_key)
    x = decode(raw)
    if not isinstance(x, dict):
        raise ValueError('invalid approval')
    if action in HOLDS or action=='review-download':
        x['_verified_sha256'] = hashlib.sha256(raw).hexdigest()
    if action=='review-download':
        evidence = checked_file(Path(str(path)+'.review'), 4*1024*1024)
        if hashlib.sha256(evidence).hexdigest()!=x.get('evidence_sha256'):
            raise ValueError('wrong download review evidence')
    if action == 'rebuild':
        review = checked_file(Path(str(path)+'.review'), 4*1024*1024)
        if hashlib.sha256(review).hexdigest() != x.get('delivery_review_sha256'):
            raise ValueError('wrong review record')
    return x


def main(path, instance, action, target, restore_point=None, *, begin=False, opening=False):
    s = path.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_uid != 0 or stat.S_IMODE(s.st_mode) != 0o600 or s.st_size > 65536:
        raise ValueError('approval file permissions or size')
    if action in HOLDS or action in ('prepare-rebuild', 'rebuild', 'review-download'):
        x = reviewed_transfer(path, action, Path('/etc/recon/incident-review.pub'))
    else:
        raw = path.read_bytes()
        if action in ('upgrade','rollback','activate','drill','freeze'):
            check_journal(Path('/var/lib/recon/changes') / path.stem / 'approval', raw,
                          required=begin or opening)
        x = decode(raw)
    validate(x, instance, action, target, dt.datetime.now(dt.timezone.utc), begin=begin)
    if x['change'] != path.stem:
        raise ValueError('change identity')
    site = Path('/etc/recon')
    environment = (site/'environment').read_text().strip() if (site/'environment').is_file() else None
    installed = target if action in ('restore', 'prepare-rebuild') else (site/'installed').read_text().strip()
    bind(x, action, installed, environment, restore_point)
    # A safety freeze must remain possible when the repository is impaired.
    # The full chain and maximum point age are checked by check-backup.sh.
    if action not in ('restore', 'prepare-rebuild', 'freeze', 'hold-evidence', 'review-day', 'review-outbox', 'review-download'):
        metadata = Path('/mnt/recon-backup/points') / x['backup'] / 'point.json'
        if metadata.resolve(strict=True) != metadata:
            raise ValueError('backup path')
        check_point(x, decode(metadata.read_bytes()))
    return x


if __name__ == '__main__':
    try:
        if sys.argv[1:] == ['--window']:
            plan_command()
        elif sys.argv[1] == '--begin':
            main(Path(sys.argv[2]), *sys.argv[3:], begin=True)
        elif sys.argv[1] == '--gate-until':
            gate_command(Path(sys.argv[2]), *sys.argv[3:])
        else:
            main(Path(sys.argv[1]), *sys.argv[2:])
    except (KeyError, ValueError, TypeError, OSError, IndexError, OverflowError, RecursionError) as exc:
        raise SystemExit('BLOCKED invalid change, window or backup binding (' + type(exc).__name__ + ')')
