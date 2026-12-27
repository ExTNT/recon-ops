"""End-to-end qualification on an approved, isolated, single-scope host."""
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from point import verify_refs
from release import require

K3S='/usr/local/bin/k3s'
K=[K3S,'kubectl','--kubeconfig=/etc/rancher/k3s/k3s.yaml','-n','recon','--request-timeout=30s']
ROOT=Path('/srv/recon')


def command(*args):
    return subprocess.check_output(args,text=True,timeout=120).strip()


def query(sql):
    return command(*K,'exec','db-0','--','psql','-XAtq','-U','postgres','-d','recon','-v','ON_ERROR_STOP=1','-c',sql)


def disk_counters():
    r=w=0
    for p in Path('/sys/block').glob('*/stat'):
        fields=p.read_text().split()
        r+=int(fields[2])*512
        w+=int(fields[6])*512
    return r,w


def sample():
    memory=0
    for proc in Path('/proc').glob('[0-9]*/cmdline'):
        try:
            if proc.read_bytes().split(b'\0')[:2]==[b'/recon',b'worker']:
                status=(proc.parent/'status').read_text()
                memory=max(memory,int(re.search(r'VmHWM:\s*(\d+)',status)[1])*1024)
        except (PermissionError,FileNotFoundError,ProcessLookupError):
            pass
    temp=int(command('du','-sB1',ROOT/'work').split()[0])
    portal=command('curl','--noproxy','*','-fsS','--max-time','10','--cacert','/etc/recon/ca.crt','-o','/dev/null',
                   '-w','%{time_total}','https://127.0.0.1:8443/ops/readyz')
    return memory,temp,float(portal)


def check_result(result):
    n=result['rows_per_source']
    expected=n if result['mode']=='all' else n//100
    require(result['different']==expected and result['matched']==n-expected and result['conserved'] and result['rss_bytes']>0, 'unexpected results or missing resource sample')
    if n==1500000:
        require(result['worker_seconds']<=600 and result['end_to_end_seconds']<=900 and result['rows_per_second']>=5000,'capacity below target')


def run(scope, day, rows, mode, output, generator):
    where=f"scope_id='{scope}' and business_date='{day}'"
    dest=ROOT/'inbox'/scope/day
    require(not dest.exists() and not dest.is_symlink() and dest.parent.resolve()==dest.parent,'fresh inbox required')
    require(query('select count(*) from input_manifest where '+where)=='0','existing data')
    require(query('select count(*) from expected_delivery where '+where)=='2','missing expected day')
    dest.mkdir(mode=0o755,parents=True)
    os.chmod(dest.parent,0o755)
    os.chmod(dest,0o755)
    with tempfile.TemporaryDirectory(dir=ROOT/'inbox') as tmp:
        data=Path(tmp)/'files'
        subprocess.run([generator,'-input',data,'-scope',scope,'-business-date',day,'-rows',str(rows),
                        '-parts','6','-mode',mode],check=True,timeout=600)
        for side in ['A','B']:
            d=dest/side
            d.mkdir()
            d.chmod(0o755)
            (data/side).chmod(0o750)
            os.chown(data/side,0,10001)
            for p in (data/side).iterdir():
                os.chown(p,0,10001)
                p.chmod(0o440)
            fd=os.open(data/side, os.O_DIRECTORY)
            try: os.fsync(fd)
            finally: os.close(fd)
        (data/'A').rename(dest/'A/1')
        read0,write0=disk_counters()
        lsn=query('select pg_current_wal_lsn()')
        require(re.fullmatch('[A-F0-9]+/[A-F0-9]+',lsn),'unexpected LSN')
        # Host-side timestamp immediately before the atomic final manifest publication.
        start=time.time_ns()
        (data/'B').rename(dest/'B/1')
        fd=os.open(dest/'B', os.O_DIRECTORY)
        try: os.fsync(fd)
        finally: os.close(fd)
    mem=temp=portal=longest=0
    while time.time_ns()-start < 2400*10**9:
        stat=sample()
        mem,temp,portal=[max(a,b) for a,b in zip([mem,temp,portal],stat)]
        row=query(f"""select b.state,extract(epoch from b.created_at),extract(epoch from a.created_at),
              extract(epoch from c.created_at),c.artifact,c.digest,c.summary
              from batch b left join attempt a on a.batch_id=b.id left join candidate c on c.attempt_id=a.id
              where {where} order by a.id desc limit 1""")
        observed=time.time_ns()
        longest=max(longest,float(query("select coalesce(max(extract(epoch from clock_timestamp()-query_start)),0) from pg_stat_activity where state='active' and pid<>pg_backend_pid()")))
        if row:
            state,queued,started,finished,key,digest,summary=row.split('|',6)
            require(state in ('REVIEW_PENDING','RUNNING','QUEUED'),'unexpected batch state '+state)
            if state=='REVIEW_PENDING': break
        time.sleep(2)
    else: raise SystemExit('candidate timeout')
    read,write=disk_counters()
    wal=int(query(f"select pg_wal_lsn_diff(pg_current_wal_lsn(),'{lsn}')::bigint"))
    verify_refs(ROOT,['reports|'+key+'|'+digest])
    stats=json.loads(summary)
    require(stats['count_a']==stats['count_b']==rows,'row count mismatch')
    worker=float(finished)-float(started)
    # now() on the candidate row is the transaction start. Use the time
    # of the first successful read, including polling and commit latency.
    candidate=(observed-start)/1e9
    require(0<worker<=candidate,'invalid clocks')
    record=dict(day=day,mode=mode,rows_per_source=rows,ready_at_epoch_ns=start,worker_seconds=worker,
                end_to_end_seconds=candidate,candidate_observed_epoch_ns=observed,scan_and_validate_seconds=float(queued)-start/1e9,
                queue_seconds=float(started)-float(queued),rows_per_second=2*rows/worker,
                rss_bytes=mem,work_bytes_peak=temp,portal_ready_seconds_max=portal,wal_bytes=wal,
                read_bytes_per_second=(read-read0)/candidate,write_bytes_per_second=(write-write0)/candidate,
                longest_active_query_sample_seconds=longest,**stats)
    (output/(day+'.json')).write_text(json.dumps(record,indent=2)+'\n')
    check_result(record)
    return record


def main(scope, dates, out, generator):
    require(re.fullmatch('[A-Za-z0-9_-]{3,64}',scope),'invalid scope')
    days=dates.split(',')
    require(len(set(days))==len(days)==5 and all(dt.date.fromisoformat(d).isoformat()==d for d in days),'five fresh dates required')
    cases=[(1000000,'skew')]+[(1500000,'all')]*3+[(2000000,'mixed')]
    records=[run(scope,day,rows,mode,out,generator) for day,(rows,mode) in zip(days,cases,strict=True)]
    slow=max(records[1:4],key=lambda r:r['end_to_end_seconds'])
    (out/'slowest.json').write_text(json.dumps(slow,indent=2)+'\n')
    print('peak candidate seconds',slow['end_to_end_seconds'],'evidence',out)


if __name__=='__main__':
    main(sys.argv[1],sys.argv[2],Path(sys.argv[3]),sys.argv[4])
