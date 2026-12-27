"""Bind checked load telemetry to A20 without copying SQL or granting approval."""
from datetime import date
import hashlib
import json
import math
import os
from pathlib import Path
import re

if __package__:
    from . import qualify, qualification_review as review, lab_record
else:
    import qualify
    import qualification_review as review
    import lab_record

FIELDS = ('day', 'mode', 'rows_per_source', 'worker_seconds', 'end_to_end_seconds',
          'rows_per_second', 'different', 'matched', 'conserved', 'rss_bytes', 'sort_peak_bytes',
          'work_bytes_peak', 'wal_bytes', 'max_swap_streak_seconds', 'rejected_disk_budget_exit',
          'security_controls_verified')
ENV = {'rootless-podman-native-loopback': 'make test-release-load',
       'rootless-k3s-native-loopback': 'make test-k3s-load', 'isolated-k3s': 'make qualify'}
check = review.check


def project(record):
    out = {k:record[k] for k in FIELDS}
    out['system_vm_deltas'] = {'oom_kill': record['system_vm_deltas']['oom_kill']}
    out['slowest_app_statement'] = {k:record['slowest_app_statement'][k] for k in ('calls','max_ms')}
    return out


def replay(rounds):
    try:
        check(isinstance(rounds,list) and len(rounds)==len(qualify.PLAN), 'expected five rounds')
        for r in rounds:
            check(r==project(r) and date.fromisoformat(r['day']).isoformat()==r['day'], 'unexpected field')
            for key in ('rows_per_source','security_controls_verified','sort_peak_bytes','rss_bytes',
                        'work_bytes_peak','wal_bytes'):
                check(type(r[key]) is int and r[key]>0, 'resource missing')
            for value in (r['max_swap_streak_seconds'],r['worker_seconds'],r['end_to_end_seconds'],
                          r['rows_per_second'],r['slowest_app_statement']['max_ms']):
                check(type(value) in (int,float) and math.isfinite(value),'invalid measurement')
            check(type(r['system_vm_deltas']['oom_kill']) is int and
                  type(r['slowest_app_statement']['calls']) is int and
                  r['conserved'] is True and type(r['different']) is int and type(r['matched']) is int,
                  'invalid sample or counts')
            check(r['security_controls_verified']==(11 if r['mode']=='skew' else 10000)
                  and r['rejected_disk_budget_exit']==(3 if r['rows_per_source']==2000000 else None),
                  'missing controls or overload protection')
        return qualify.peak_summary(rounds)
    except (SystemExit,KeyError,TypeError,OverflowError,AttributeError) as exc:
        raise ValueError('incomplete or inconsistent measurements') from exc


def inventory(root, meta, days):
    names = ['release.json','slowest.json','peaks.json']
    if meta['environment']=='isolated-k3s':
        names.append('host')
    elif (root/'verified.json').exists():
        names.append('verified.json')
    for day in days:
        names.extend([day+'.json','samples-'+day+'.ndjson'])
    return {name:hashlib.sha256(review.read(root/name,8*1024**2)).hexdigest() for name in names}


def validate(data):
    try:
        expected={'schema','environment','status','command','version','case','release_sha256',
                  'files','observed','rounds'}
        check(set(data)==expected and data['schema']=='load-2' and data['case']=='A20' and
              data['command']==ENV[data['environment']] and re.fullmatch(lab_record.VERSION,data['version']),
              'unknown load environment, package or case')
        summary=replay(data['rounds'])
        check(json.dumps(summary,sort_keys=True)==json.dumps(data['observed'],sort_keys=True) and
              data['status']==('FAIL' if summary['failed_days'] else 'PASS'),'peak mismatch')
        names={'release.json','slowest.json','peaks.json'}
        if data['environment']=='isolated-k3s':
            names.add('host')
        elif not summary['failed_days'] or 'verified.json' in data['files']:
            names.add('verified.json')
        for item in data['rounds']:
            names.update((item['day']+'.json','samples-'+item['day']+'.ndjson'))
        check(set(data['files'])==names and all(re.fullmatch(lab_record.HEX,s)
              for s in (data['release_sha256'],*data['files'].values())), 'load file digests missing')
    except (TypeError,KeyError,AttributeError) as exc:
        raise ValueError('malformed load record') from exc


def proof_for(directory):
    try:
        root = Path(directory).absolute()
        check(root.resolve()==root and root.is_dir(),'regular measurement directory required')
        meta = review.read_json(root/'release.json')
        version = meta['version']
        check(meta.get('journal_version')==2 and re.fullmatch(lab_record.VERSION,version),
              'second-generation load counters and a valid version required')
        package = Path(os.getenv('RELEASE_DIR') or
                       lab_record.ROOT/'dist'/('recon-ops-'+version+'-linux-amd64')).resolve()
        sha = meta['release_checksums_sha256']
        lab_record.verify_package(package,version,sha)
        days = sorted(p.stem for p in root.glob('????-??-??.json'))
        check(len(days)==5 and all(date.fromisoformat(d).isoformat()==d for d in days),'five days required')
        before = inventory(root,meta,days)
        summary,rounds = review.review(root,package,include_records=True)
        check(before==inventory(root,meta,days) and meta==review.read_json(root/'release.json'),
              'evidence changed during qualification review')
        data = dict(schema='load-2',case='A20',environment=meta['environment'],version=version,
                    status='FAIL' if summary['failed_days'] else 'PASS',command=ENV[meta['environment']],
                    observed=summary,rounds=[project(r) for r in rounds],files=before,release_sha256=sha)
        validate(data)
        return data
    except (SystemExit,KeyError,TypeError,ArithmeticError,RecursionError,AttributeError) as exc:
        raise ValueError('load measurements failed verification') from exc
