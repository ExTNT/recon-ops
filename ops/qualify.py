"""End-to-end qualification on an approved, isolated, single-scope host."""
from contextlib import contextmanager
import csv
import datetime as dt
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time

if __package__:
    from .point import verify_refs
    from .release import checksum, require
else:
    from point import verify_refs
    from release import checksum, require

K3S='/usr/local/bin/k3s'
K=[K3S,'kubectl','--kubeconfig=/etc/rancher/k3s/k3s.yaml','-n','recon','--request-timeout=30s']
ROOT=Path('/srv/recon')
PLAN=[(1000000,'skew')]+[(1500000,'all')]*3+[(2000000,'mixed')]


def command(*args, timeout=120):
    return subprocess.check_output(args,text=True,timeout=timeout).strip()


def query(sql, *, verify=False):
    # A post-run full JSONB comparison reads up to 1.5M persisted rows.
    # It starts only after the candidate timestamp and metrics are sealed.
    args=K if not verify else K[:-1]+['--request-timeout=300s']
    return command(*args,'exec','db-0','--','psql','-XAtq','-U','postgres','-d','recon',
                   '-v','ON_ERROR_STOP=1','-c',sql,timeout=330 if verify else 120)



def perf_catalog(sql):
    # Only the explicit single-scope TEST database reaches this function.
    # Keep the extension outside public, where application access is granted.
    existing=sql("select count(*) from pg_extension where extname='pg_stat_statements'")
    if existing=='0':
        sql("""CREATE SCHEMA recon_perf AUTHORIZATION postgres;
               REVOKE ALL ON SCHEMA recon_perf FROM PUBLIC;
               CREATE EXTENSION pg_stat_statements WITH SCHEMA recon_perf""")
    require(sql("""select count(*) from pg_extension e join pg_namespace n on e.extnamespace=n.oid
                   where e.extname='pg_stat_statements' and n.nspname='recon_perf'
                   and e.extowner='postgres'::regrole and n.nspowner='postgres'::regrole
                   and not has_schema_privilege('recon_app',n.oid,'USAGE')
                   and not has_schema_privilege('recon_owner',n.oid,'CREATE')""")=='1',
            'unexpected statistics schema or owner')
    sql('SELECT count(*) FROM recon_perf.pg_stat_statements')


def reset_statements(sql):
    sql("""SELECT recon_perf.pg_stat_statements_reset('recon_app'::regrole::oid,
        (SELECT oid FROM pg_database WHERE datname=current_database()),0)""")


def slowest_statement(sql):
    # Identical normalized SQL can be split between multiple query IDs.
    # Keep both the slowest single ID and all its same-text top-level peers.
    fields=sql("""SELECT queryid,calls,round(max_exec_time::numeric,3),round(total_exec_time::numeric,3),
             substring(ltrim(query) from '^[A-Za-z]+'),count(*) over peers,sum(calls) over peers,
             round((sum(total_exec_time) over peers)::numeric,3)
             FROM recon_perf.pg_stat_statements
             WHERE userid='recon_app'::regrole AND dbid=(SELECT oid FROM pg_database WHERE datname=current_database())
             WINDOW peers AS (PARTITION BY query,toplevel)
             ORDER BY max_exec_time DESC,queryid LIMIT 1""").split('|')
    require(len(fields)==8 and re.fullmatch('[A-Za-z]+',fields[4]), 'statement statistics unavailable')
    stats=dict(query_id=fields[0],calls=int(fields[1]),max_ms=float(fields[2]),
               total_ms=float(fields[3]),operation=fields[4],same_text_ids=int(fields[5]),
               same_text_calls=int(fields[6]),same_text_ms=float(fields[7]))
    require(stats['same_text_ids']>=1 and stats['same_text_calls']>=stats['calls'] and
            stats['same_text_ms']>=stats['total_ms']>=stats['max_ms'], 'inconsistent statement counters')
    return stats


def vm_counters():
    fields=dict(row.split() for row in Path('/proc/vmstat').read_text().splitlines())
    return {key:int(fields[key]) for key in ('oom_kill','pswpin','pswpout')}


class SwapMonitor:
    """Track uninterrupted swap activity between consecutive host samples."""
    def __init__(self, when, counters):
        self.start=self.last=when
        self.previous=counters
        self.longest=0

    def observe(self, when, counters):
        require(when>=self.last and all(counters[k]>=self.previous[k] for k in self.previous),
                'non-monotonic memory samples')
        if any(counters[k]>self.previous[k] for k in ('pswpin','pswpout')):
            self.longest=max(self.longest,when-self.start)
        else:
            self.start=when
        self.last=when
        self.previous=counters


def sync_directory(path):
    fd=os.open(path, os.O_DIRECTORY|os.O_NOFOLLOW)
    try: os.fsync(fd)
    finally: os.close(fd)


def save_result(path, result):
    """Publish the entire result or no result. Never replace old evidence."""
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent) as f:
        json.dump(result, f, allow_nan=False, indent=2)
        f.write('\n')
        f.flush()
        os.fsync(f.fileno())
        os.link(f.name,path)
    sync_directory(path.parent)


@contextmanager
def measurements(output, day, rows, mode):
    """Append observations while running. They cannot substitute for final checks."""
    require(dt.date.fromisoformat(day).isoformat()==day and (rows,mode) in PLAN,'invalid measurement identity')
    path=output/('samples-'+day+'.ndjson')
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_APPEND|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd, 'w') as journal:
        sync_directory(output)
        last_sync=0
        phase='preparing'
        def record(event, **values):
            nonlocal last_sync,phase
            now=time.monotonic_ns()
            row=dict(event=event,epoch_ns=time.time_ns(),monotonic_ns=now,**values)
            journal.write(json.dumps(row,allow_nan=False)+'\n')
            journal.flush()
            if event!='sample' or now-last_sync>=15*10**9:
                os.fsync(journal.fileno())
                last_sync=now
            phase=event

        record('preparing',day=day,rows_per_source=rows,mode=mode)
        try:
            yield record
        except BaseException as exc:
            # Subprocess errors may contain SQL, command arguments or paths.
            record('interrupted',last_event=phase,exception=type(exc).__name__)
            raise


def publish_input(stage,dest):
    require(not dest.is_symlink() and not dest.exists(),'fresh inbox required')
    start=time.time_ns()
    monotonic=time.monotonic_ns()
    stage.rename(dest)
    sync_directory(dest.parent)
    return start,monotonic


def measured(condition, message):
    """A measured failure is different from an unavailable prerequisite."""
    if not condition:
        raise SystemExit('FAIL '+message)


def verify_overload(engine,scope,day,data,work):
    """Use the same generated files for the rejected and recovered run."""
    out=subprocess.run([engine,'check','--scope',scope,'--business-date',day,'--input',data,
                        '--work-dir',work,'--disk-bytes','1'],capture_output=True,timeout=600)
    measured(out.returncode==3 and not out.stdout and out.stderr.strip()==b'RESOURCE_LIMIT',
            'scratch limit must reject this input without partial results')
    return out.returncode


def input_totals(n,mode):
    """Independent closed forms for tests/perf six-part synthetic inputs only."""
    require(n>0 and n%10000==0 and mode in ('all','skew','mixed'),'unsupported benchmark layout')
    # 1,000 consecutive prices range from 10,000 to 10,999. Every hundredth
    # price cycles through the ten remainders 0,100,...,900.
    total=n*20999//2
    changed=n if mode=='all' else n//100
    subtotal=total if mode=='all' else changed*10450
    return total,total+changed,subtotal,subtotal+changed,-changed


def verify_controls(path,n,mode):
    expected=input_totals(n,mode)
    with path.open(encoding='utf-8',newline='') as file:
        rows=csv.reader(file,strict=True)
        measured(next(rows,None)==['kind','key','unit','a','b','diff_a','diff_b','delta'],'control columns')
        measured(next(rows,None)==['AMOUNT','CNY','MINOR',*map(str,expected)],'incorrect monetary control')
        count=0
        for security in range(10000):
            if mode=='skew' and security!=1 and security%1000:
                continue
            count+=1
            trades=n//10000
            changed=trades if mode=='all' or security%100==0 else 0
            if mode=='skew' and security==1:
                trades=n-n//1000
                changed=n//100-n//1000
            quantity,diff=str(trades*100),str(changed*100)
            measured(next(rows,None)==['QUANTITY',f'{security:06d}','UNIT',quantity,quantity,diff,diff,'0'],
                    'wrong or missing security control')
        measured(next(rows,None) is None,'unexpected extra controls')
    return count


def sort_peak(sql, attempt, *, allow_legacy=False):
    """Fetch the worker's sealed logical high-water mark, independent of sampling."""
    require(re.fullmatch('[1-9][0-9]*', attempt),'invalid attempt')
    value=sql(f"""select coalesce(e.detail->>'sort_peak_bytes','LEGACY') from candidate c
               join audit_event e on e.action='SEALED' and e.actor='worker'
                 and e.detail->>'attempt_id'=c.attempt_id::text and e.detail->>'digest'=c.digest
               where c.attempt_id={attempt}""")
    if allow_legacy and value=='LEGACY':
        return None
    measured(re.fullmatch('[1-9][0-9]*',value),'missing or ambiguous sealed sort high water')
    return int(value)


def validate_storage(sql,where,attempt,stats,n,mode):
    measured(attempt.isdigit(), 'attempt id')
    expected=n if mode=='all' else n//100
    total_a,total_b,_,_,delta=input_totals(n,mode)
    measured(stats['total_a_minor']==str(total_a) and stats['total_b_minor']==str(total_b) and
            sql(f"select unit,amount_a,amount_b,delta from control_total where attempt_id={attempt}")==
            f"CNY|{total_a}|{total_b}|{delta}",'incorrect persisted monetary control')
    measured(stats['count_a']==stats['count_b']==n and stats['result']=='DIFF' and
            stats['only_a']==stats['only_b']==0 and
            int(stats['total_b_minor'])-int(stats['total_a_minor'])==expected, 'control totals')
    actual=sql(f"""SELECT count(*),count(*) filter (where kind='D'
        AND reasons=array['AMOUNT_MINOR']::text[]
        AND (b->>'amount_minor')::numeric-(a->>'amount_minor')::numeric=1)
        FROM stage_diff where attempt_id={attempt}""")
    measured(actual==f"{expected}|{expected}", "stored differences")
    measured(sql(f"""SELECT count(*) FROM snapshot_file f join batch b on f.snapshot_id=b.snapshot_id
                 WHERE {where}""")=='12', "snapshot files")
    plan=json.loads(sql(f"""EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT key,kind,reasons,a,b
          FROM stage_diff WHERE attempt_id={attempt} AND key>'' ORDER BY key LIMIT 51"""))[0]
    measured(plan['Plan']['Actual Rows']==min(expected,51),'candidate page')
    return plan


def disk_counters():
    r=w=0
    for p in Path('/sys/block').glob('*/stat'):
        fields=p.read_text().split()
        r+=int(fields[2])*512
        w+=int(fields[6])*512
    return r,w


def work_bytes(directory, parent=None):
    # Sort runs disappear during merge. Ignore only vanished entries and
    # never follow a link while sampling as the host administrator.
    size=0
    fd=os.open(directory,os.O_DIRECTORY|os.O_RDONLY|os.O_NOFOLLOW,dir_fd=parent)
    try:
        with os.scandir(fd) as files:
            for entry in files:
                try:
                    info=entry.stat(follow_symlinks=False)
                    if stat.S_ISREG(info.st_mode):
                        size+=info.st_blocks*512
                    elif stat.S_ISDIR(info.st_mode):
                        size+=work_bytes(entry.name,fd)
                except FileNotFoundError:
                    continue
    finally:
        os.close(fd)
    return size


def percentile95(samples):
    require(samples and all(math.isfinite(x) and x>0 for x in samples),'invalid portal time')
    return sorted(samples)[math.ceil(len(samples)*0.95)-1]


def portal_time(path, certificate="/etc/recon/ca.crt"):
    status,seconds=command('curl','--noproxy','*','-fsS','--max-time','10',
                           '--cacert',certificate,'-o','/dev/null',
                           '-w','%{http_code} %{time_total}','https://127.0.0.1:8443/ops/'+path).split()
    require(status=='200','unexpected portal response')
    return float(seconds)


def sample(root=ROOT, certificate="/etc/recon/ca.crt", worker=None):
    memory=0
    paths=Path('/proc').glob('[0-9]*/cmdline') if worker is None else [worker/'cmdline']
    for proc in paths:
        try:
            if proc.read_bytes().split(b'\0')[:2]==[b'/recon',b'worker']:
                status=(proc.parent/'status').read_text()
                memory=max(memory,int(re.search(r'VmHWM:\s*(\d+)',status)[1])*1024)
        except (PermissionError,FileNotFoundError,ProcessLookupError):
            pass
    return memory,work_bytes(root/'work'),portal_time('readyz',certificate),portal_time('',certificate)



def check_measurements(result):
    n=result['rows_per_source']
    seconds=result['worker_seconds']
    measured((n,result['mode']) in PLAN and 0<seconds<=result['end_to_end_seconds']
            and math.isfinite(result['end_to_end_seconds'])
            and math.isclose(result['rows_per_second'],2*n/seconds), 'invalid sample timing or rate')
    expected=n if result['mode']=='all' else n//100
    measured(result['different']==expected and result['matched']==n-expected and result['conserved'] and result['rss_bytes']>0, 'unexpected results or missing resource sample')
    measured(result['work_bytes_peak']>0 and result['wal_bytes']>0 and result['system_vm_deltas']['oom_kill']==0,
            'missing measurements or OOM')
    measured(0<=result['max_swap_streak_seconds']<30, 'sustained swapping')
    measured(result['slowest_app_statement']['calls']>0 and result['slowest_app_statement']['max_ms']>0, 'missing statistics')
    if n==2000000:
        measured(result.get('rejected_disk_budget_exit')==3,'missing overload protection')


def peak_ok(result):
    return (result['worker_seconds']<=600 and result['end_to_end_seconds']<=900
            and result['rows_per_second']>=5000)


def check_result(result):
    check_measurements(result)
    if result['rows_per_source']==1500000 and not peak_ok(result):
        raise SystemExit('FAIL capacity below target')


def enforce_budget(summary):
    if summary['failed_days']:
        raise SystemExit('FAIL capacity below target on '+','.join(summary['failed_days']))


def peak_summary(records):
    measured([(row['rows_per_source'],row['mode']) for row in records]==PLAN
            and len({row['day'] for row in records})==len(PLAN),'missing, repeated or reordered round')
    for row in records:
        check_measurements(row)
    peaks=records[1:4]
    candidate=max(peaks,key=lambda row:row['end_to_end_seconds'])
    worker=max(peaks,key=lambda row:row['worker_seconds'])
    return dict(peak_runs=len(peaks),slowest_candidate_day=candidate['day'],
                slowest_candidate_seconds=candidate['end_to_end_seconds'],slowest_worker_day=worker['day'],
                slowest_worker_seconds=worker['worker_seconds'],minimum_rate=worker['rows_per_second'],
                failed_days=[row['day'] for row in peaks if not peak_ok(row)])


def run(scope, day, rows, mode, output, generator, *, root=ROOT, sql=query, resources=sample):
    with measurements(output,day,rows,mode) as record:
        return measure_day(scope,day,rows,mode,output,generator,record,root,sql,resources)


def measure_day(scope, day, rows, mode, output, generator, observe, root, query, sample):
    where=f"scope_id='{scope}' and business_date='{day}'"
    dest=root/'inbox'/scope/day
    require(not dest.exists() and not dest.is_symlink() and dest.parent.resolve()==dest.parent,'fresh inbox required')
    require(query('select count(*) from input_manifest where '+where)=='0','existing data')
    require(query('select count(*) from expected_delivery where '+where)=='2','missing expected day')
    if not dest.parent.exists():
        dest.parent.mkdir(mode=0o755)
        dest.parent.chmod(0o755)
    parent=dest.parent.lstat()
    require(dest.parent.is_dir() and parent.st_uid==0 and not parent.st_mode&0o022,
            'insecure qualification root')
    with tempfile.TemporaryDirectory(dir=root/'inbox') as tmp:
        data=Path(tmp)/'files'
        subprocess.run([generator,'-input',data,'-scope',scope,'-business-date',day,'-rows',str(rows),
                        '-parts','6','-mode',mode],check=True,timeout=600)
        rejected=None
        if rows==2000000:
            rejected=verify_overload(root/'current/recon',scope,day,data,root/'work')
            require(query("select count(*) from batch where "+where)=='0','rejection produced batch')
        stage=Path(tmp)/'prepared'
        stage.mkdir()
        stage.chmod(0o755)
        for side in ['A','B']:
            d=stage/side
            d.mkdir()
            d.chmod(0o755)
            (data/side).chmod(0o750)
            os.chown(data/side,0,10001)
            for p in (data/side).iterdir():
                os.chown(p,0,10001)
                p.chmod(0o440)
            sync_directory(data/side)
            (data/side).rename(d/'1')
            sync_directory(d)
        # Files created by host root do not inherit the scanner's MCS level.
        if subprocess.run(['selinuxenabled']).returncode==0:
            for directory in (dest.parent,stage):
                command('chcon',*(['-R'] if directory==stage else []),
                        '--reference='+str(root/'inbox'),directory)
        sync_directory(stage)
        reset_statements(query)
        initial=vm_counters()
        swapping=SwapMonitor(time.monotonic(),initial)
        read0,write0=disk_counters()
        lsn=query('select pg_current_wal_lsn()')
        require(re.fullmatch('[A-F0-9]+/[A-F0-9]+',lsn),'unexpected LSN')
        # Host-side timestamp immediately before the atomic final manifest publication.
        start,mono=publish_input(stage,dest)
        observe('published',ready_at_epoch_ns=start,start_monotonic_ns=mono,
                wal_start_lsn=lsn,vm_start=initial,vm_time=swapping.start,read_start=read0,write_start=write0)
    mem=temp=longest=0
    readiness=[]
    pages=[]
    while time.monotonic_ns()-mono < 2400*10**9:
        rss,scratch,ready,page=sample()
        readiness.append(ready)
        pages.append(page)
        vm=vm_counters()
        swapping.observe(time.monotonic(),vm)
        mem,temp=max(mem,rss),max(temp,scratch)
        row=query(f"""select b.state,extract(epoch from b.created_at),extract(epoch from a.created_at),
              extract(epoch from a.finished_at),c.artifact,c.digest,a.id,a.progress,c.summary
              from batch b left join attempt a on a.batch_id=b.id left join candidate c on c.attempt_id=a.id
              where {where} order by a.id desc limit 1""")
        observed=time.time_ns()
        elapsed=time.monotonic_ns()-mono
        state='WAITING_FOR_SCAN'
        progress=''
        if row:
            state,queued,started,finished,key,digest,attempt,progress,summary=row.split('|',8)
            measured(state in ('REVIEW_PENDING','RUNNING','QUEUED'),'unexpected batch state '+state)
        observe('sample',elapsed_ns=elapsed,state=state,staged=int(progress or '0'),
                rss_bytes=rss,work_bytes=scratch,vm=vm,vm_time=swapping.last,portal_ready_seconds=ready,portal_page_seconds=page)
        longest=max(longest,float(query("select coalesce(max(extract(epoch from clock_timestamp()-query_start)),0) from pg_stat_activity where state='active' and pid<>pg_backend_pid()")))
        if state=='REVIEW_PENDING':
            observe('candidate',observed_epoch_ns=observed,elapsed_ns=elapsed,attempt=int(attempt),
                    queued=float(queued),started=float(started),finished=float(finished))
            break
        time.sleep(2)
    else: raise SystemExit('FAIL candidate timeout')
    final=vm_counters()
    swapping.observe(time.monotonic(),final)
    counters={key:value-initial[key] for key,value in final.items()}
    read,write=disk_counters()
    longest_completed=slowest_statement(query)
    last_lsn,difference=query(f"""with marker as materialized(select pg_current_wal_lsn() as final)
                                   select final,pg_wal_lsn_diff(final,'{lsn}')::bigint from marker""").split('|')
    wal=int(difference)
    verify_refs(root,['reports|'+key+'|'+digest])
    instruments=verify_controls(root/"reports"/key/"control-totals.csv",rows,mode)
    stats=json.loads(summary)
    plan=validate_storage(lambda sql: query(sql,verify=True),where,attempt,stats,rows,mode)
    # Engineering runners may compare an older image without this audit field.
    logical_peak=sort_peak(query,attempt,allow_legacy=root!=ROOT)
    worker=float(finished)-float(started)
    # Use the attempt's recorded finish for worker time. The time of the
    # first successful read includes the candidate commit and polling.
    candidate=elapsed/1e9
    require(0<worker<=candidate,'invalid clocks')
    record=dict(day=day,mode=mode,rows_per_source=rows,ready_at_epoch_ns=start,worker_seconds=worker,
                end_to_end_seconds=candidate,candidate_observed_epoch_ns=observed,scan_and_validate_seconds=float(queued)-start/1e9,
                queue_seconds=float(started)-float(queued),rows_per_second=2*rows/worker,
                rss_bytes=mem,work_bytes_peak=temp,sort_peak_bytes=logical_peak,
                portal_ready_seconds_max=max(readiness),wal_bytes=wal,
                portal_ready_ms_p95=1000*percentile95(readiness),portal_page_ms_p95=1000*percentile95(pages),
                portal_samples=len(pages),portal_page_seconds_max=max(pages),
                read_bytes_per_second=(read-read0)/candidate,write_bytes_per_second=(write-write0)/candidate,
                longest_active_query_sample_seconds=longest,slowest_app_statement=longest_completed,
                system_vm_deltas=counters,max_swap_streak_seconds=swapping.longest,
                candidate_page_plan=plan,security_controls_verified=instruments,rejected_disk_budget_exit=rejected,**stats)
    # Stop immediately on integrity, memory, or sampling failures. A slow
    # peak is recorded as a failure after all five measurements are saved.
    check_measurements(record)
    save_result(output/(day+'.json'),record)
    observe('verified',vm_end=final,vm_time=swapping.last,read_end=read,write_end=write,wal_end_lsn=last_lsn,
            sort_peak_bytes=logical_peak,peak_budget_met=peak_ok(record) if rows==1500000 else None)
    print(day, mode, 'files to candidate', candidate, 'worker', worker, flush=True)
    return record


def main(scope, dates, out, generator, *, root=ROOT, sql=query, resources=sample):
    require(re.fullmatch('[A-Za-z0-9_-]{3,64}',scope),'invalid scope')
    days=dates.split(',')
    require(len(set(days))==len(days)==5 and all(dt.date.fromisoformat(d).isoformat()==d for d in days),'five fresh dates required')
    perf_catalog(sql)
    records=[run(scope,day,rows,mode,out,generator,root=root,sql=sql,resources=resources)
             for day,(rows,mode) in zip(days,PLAN,strict=True)]
    days_sql=','.join("'"+d+"'" for d in days)
    measured(sql(f"""select count(*),count(distinct business_date),count(*) filter(where state='REVIEW_PENDING')
        from batch where scope_id='{scope}' and business_date in ({days_sql})""")=='5|5|5','missing or duplicate batch')
    measured(sql(f"""select count(*) from report r join batch b on r.batch_id=b.id
        where b.scope_id='{scope}' and b.business_date in ({days_sql})""")=='0','unintended output')
    slow=max(records[1:4],key=lambda r:r['end_to_end_seconds'])
    save_result(out/'slowest.json',slow)
    summary=peak_summary(records)
    save_result(out/'peaks.json',summary)
    print('peak candidate seconds',slow['end_to_end_seconds'],'evidence',out)
    enforce_budget(summary)


if __name__=='__main__':
    package=Path(__file__).resolve().parents[1]
    output=Path(sys.argv[3])
    save_result(output/'release.json',dict(environment='isolated-k3s',journal_version=2,
        version=(package/'version').read_text().strip(),profile=Path('/etc/recon/profile').read_text().strip(),
        images=json.loads((package/'images.lock.json').read_bytes()),
        release_checksums_sha256=checksum(package/'CHECKSUMS'),pg_version=query('show server_version')))
    main(sys.argv[1],sys.argv[2],output,sys.argv[4])
