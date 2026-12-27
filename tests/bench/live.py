"""Five real-service load runs on the private test stack. No installed database or Kubernetes access."""
from datetime import date, datetime, timedelta, timezone
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
import re
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import HTTPCookieProcessor, HTTPSHandler, ProxyHandler, Request, build_opener
from uuid import uuid4
from zoneinfo import ZoneInfo

TOP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TOP/'ops'))
from qualify import (PLAN, SwapMonitor, check_measurements, disk_counters, enforce_budget, peak_summary, perf_catalog, reset_statements,
                     slowest_statement, sort_peak, validate_storage, verify_controls, verify_overload, vm_counters)
from point import verify_refs
from release import require

BASE = "https://127.0.0.1:8443/ops/gateway/"
SCOPE = "TEST01"
SCHEDULE = 120


def sql(query):
    return subprocess.check_output(["psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-U", "postgres",
                                    "-d", "recon", "-c", query], text=True, timeout=180).strip()


class Session:
    def __init__(self, config, role):
        who = next(u for u in config['users'] if u['roles'] == [role])
        self.opener = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()),
                                   HTTPSHandler(context=ssl.create_default_context(cafile=config['ca_file'])))
        self.csrf = ""
        self.get("csrf")
        user = self.get("sessions", {"username": who['username'], "password": who['password']})
        require(user['username'] == who['username'] and 'token' not in user, "portal login")

    def get(self, path, data=None):
        request = Request(BASE+path, headers={"X-Request-ID": str(uuid4())})
        if data is not None:
            request.data = json.dumps(data).encode()
            request.add_header('Content-Type','application/json')
            request.add_header('X-CSRF-Token', self.csrf)
            request.add_header('Idempotency-Key', str(uuid4()))
        with self.opener.open(request, timeout=35) as response:
            self.csrf = response.headers.get('X-CSRF-Token', self.csrf)
            raw = response.read()
            return json.loads(raw) if raw else None


def scan():
    subprocess.run([TOP/'bin/recon','scan','--scope',SCOPE], check=True, timeout=300)


def schedule(stop, errors):
    while not stop.wait(SCHEDULE - (time.time() % SCHEDULE)):
        try:
            scan()
        except BaseException as exc:
            errors.append(type(exc).__name__)
            return


def sync(path):
    fd = os.open(path, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def take_sample(worker, root):
    text = (worker/'status').read_text()
    memory = int(re.search(r'VmRSS:\s*([0-9]+)',text)[1])*1024
    high = int(re.search(r'VmHWM:\s*([0-9]+)',text)[1])*1024
    size = 0
    for folder, _, files in os.walk(root/'work'):
        for name in files:
            try:
                size += (Path(folder)/name).stat().st_size
            except FileNotFoundError:
                continue
    return memory,high,size


def one(root, worker, browser, day, n, mode, errors):
    where = f"scope_id='{SCOPE}' AND business_date='{day}'"
    require(sql(f"select count(*) from expected_delivery where {where}") == "2", "missing expected day")
    require(sql(f"select count(*) from input_manifest where {where}") == "0", "existing inputs")
    folder = root/'inbox'/SCOPE/day
    folder.mkdir(parents=True)
    for side in ['A','B']:
        (folder/side).mkdir()
    rejected = None
    print("generating",day,n,mode,flush=True)
    with tempfile.TemporaryDirectory(dir=root/'inbox') as tmp:
        data = Path(tmp)/'source'
        subprocess.run([TOP/'bin/recon-load', '-input', data, '-scope', SCOPE, '-business-date', day,
                        '-mode',mode,'-rows',str(n),'-parts','6'], check=True, timeout=300)
        if n == 2000000:
            # Check that the exact overload input fails closed under an insufficient
            # scratch budget. Then let the service process it at its normal limit.
            rejected = verify_overload(TOP/'bin/recon', SCOPE, day, data, root/'work')
            require(sql(f"select count(*) from batch where {where}") == '0', "overload produced a batch")
        (data/'A').rename(folder/'A/1')
        sync(folder/'A')
        reset_statements(sql)
        lsn = sql("SELECT pg_current_wal_insert_lsn()")
        require(re.fullmatch(r'[0-9A-F]+/[0-9A-F]+',lsn), "WAL position")
        initial = vm_counters()
        swapping = SwapMonitor(time.monotonic(), initial)
        read0, write0 = disk_counters()
        start = time.time_ns()
        mono = time.monotonic_ns()
        (data/'B').rename(folder/'B/1')
        sync(folder/'B')
    peak = hwm = scratch = samples = 0
    portal_ms = []
    print("files complete", datetime.fromtimestamp(start/1e9, timezone.utc).isoformat(), flush=True)
    while (time.monotonic_ns()-mono) < 1800*10**9:
        require(not errors, "scheduled scanner failed")
        memory, high, size = take_sample(worker,root)
        peak, hwm, scratch = max(peak,memory), max(hwm,high), max(scratch,size)
        swapping.observe(time.monotonic(), vm_counters())
        samples += 1
        t = time.monotonic_ns()
        matches = browser.get(f"batches?scope_id={SCOPE}&business_date={day}")['items']
        portal_ms.append((time.monotonic_ns()-t)/1e6)
        require(len(matches) <= 1, "duplicate business batch")
        if matches:
            batch = matches[0]
            require(batch['state'] in ('QUEUED','RUNNING','REVIEW_PENDING'), "unexpected batch "+batch['state'])
            if batch['state'] == 'REVIEW_PENDING':
                candidate = browser.get(f"candidates/{batch['candidate_id']}?scope_id={SCOPE}")
                elapsed = (time.monotonic_ns()-mono)/1e9
                observed = time.time_ns()
                break
        time.sleep(0.35)
    else:
        raise RuntimeError("no candidate after 1800 seconds")
    read, write = disk_counters()
    final = vm_counters()
    swapping.observe(time.monotonic(), final)
    counters = {key: value-initial[key] for key,value in final.items()}
    worst = slowest_statement(sql)
    fields = sql(f"""SELECT extract(epoch from b.created_at),extract(epoch from a.created_at),
                 extract(epoch from a.finished_at),c.artifact,c.digest,c.attempt_id,
                 pg_wal_lsn_diff(pg_current_wal_insert_lsn(),'{lsn}')::bigint,
                 pg_database_size(current_database())
                 FROM batch b join candidate c ON c.batch_id=b.id join attempt a ON c.attempt_id=a.id
                 WHERE {where}""").split('|')
    queued,started,finished,artifact,digest,attempt,wal,db_bytes = fields
    require(attempt.isdigit() and digest == candidate["digest"],"candidate digest")
    verify_refs(root,['reports|'+artifact+'|'+digest])
    instruments = verify_controls(root/'reports'/artifact/'control-totals.csv', n, mode)
    stats = candidate['summary']
    plan = validate_storage(sql, where, attempt, stats, n, mode)
    seconds = float(finished)-float(started)
    require(0 < seconds <= elapsed and int(wal)>0 and hwm>0 and scratch>0 and counters['oom_kill']==0, 'invalid measurements')
    result = dict(environment='linux-private-services',scope_id=SCOPE,day=day,mode=mode,rows_per_source=n,
                  ready_at_epoch_ns=start,candidate_observed_epoch_ns=observed,worker_seconds=seconds,
                  end_to_end_seconds=elapsed,scan_and_validate_seconds=float(queued)-start/1e9,
                  queue_seconds=float(started)-float(queued),rows_per_second=2*n/seconds,
                  rss_bytes=peak,worker_hwm_bytes=hwm,work_bytes_peak=scratch,wal_bytes=int(wal),
                  sort_peak_bytes=sort_peak(sql,attempt),
                  database_bytes=int(db_bytes),polls=samples,portal_ms_max=max(portal_ms),
                  portal_ms_p95=sorted(portal_ms)[int(len(portal_ms)*0.95)],
                  read_bytes_per_second=(read-read0)/elapsed, write_bytes_per_second=(write-write0)/elapsed,
                  rejected_disk_budget_exit=rejected,system_vm_deltas=counters,
                  max_swap_streak_seconds=swapping.longest,
                  slowest_app_statement=worst,
                  candidate_page_plan=plan,security_controls_verified=instruments,**stats)
    return result


def setup(pid, day_count):
    require(os.geteuid() != 0 and pid.isdigit(), "non-root disposable stack only")
    work = Path(os.environ['PGHOST'])
    root = Path(os.environ['RECON_ROOT'])
    require(work.parent==Path('/tmp') and work.name.startswith('recon-stack.') and work.resolve()==work and
            work.stat().st_uid == os.getuid() and work.stat().st_mode & 0o077 == 0 and
            root.resolve()==root and root.parent.parent==TOP/'.local' and root.parent.name.startswith('stack-load.'),
            "isolated benchmark directories required")
    keys = json.loads((work/'seed/e2e.json').read_text())
    identity = os.environ['RECON_INSTANCE']
    require(identity.startswith('stack_') and keys['instance']==identity and keys['mode']=='TEST' and
            keys['environment']=='isolated' and keys['scope_id']==SCOPE and
            sql('SHOW data_directory')==str(root.parent/'data') and
            sql('select instance_id from system_gate')==identity and
            sql("select id,mode from scope")==SCOPE+'|TEST' and
            sql("select count(*) from role_grant where role='RECIPIENT'")=='0', 'isolated database only')
    worker = Path('/proc')/pid
    require((worker/'cmdline').read_bytes().split(b'\0')[:2]==[b'bin/recon',b'worker'], 'test worker')
    perf_catalog(sql)
    days,reviewer=approve_calendar(keys,identity,day_count)
    scan()
    return root,worker,keys,days,reviewer


def approve_calendar(keys,identity,day_count):
    today = datetime.now(ZoneInfo('Asia/Shanghai')).date()
    days = [(today-timedelta(days=i)).isoformat() for i in range(day_count,0,-1)]
    calendar = {day:'OPEN' for day in days}
    calendar.update({(today+timedelta(days=i)).isoformat():'CLOSED' for i in range(10)})
    admin = Session(keys, 'ADMIN')
    require(admin.get('dashboard?scope_id='+SCOPE)['instance_id']==identity, 'portal instance')
    draft = admin.get('config-versions',dict(scope_id=SCOPE,reason='isolated performance workload',
        config=dict(timezone='Asia/Shanghai',start=days[0],arrival='18:00',deadline='22:00',
                    mapping='trade-csv/v1',owner='e2e_ops',calendar=calendar,retention_days=30,confirmed=False)))
    reviewer = Session(keys, 'REVIEWER')
    response = reviewer.get(f'config-versions/{draft["id"]}/approve',
                            dict(scope_id=SCOPE,version=draft['version'],reason='isolated test only'))
    require(response['state']=='APPROVED', 'configuration was not approved')
    return days,reviewer


def main(pid):
    root,worker,_,days,reviewer=setup(pid,len(PLAN))
    stop, errors = threading.Event(), []
    timer = threading.Thread(target=schedule,args=(stop,errors),daemon=True)
    timer.start()
    out = TOP/'tests/bench'/datetime.now(timezone.utc).strftime('service-%Y%m%dT%H%M%SZ.ndjson')
    print('PostgreSQL',sql('show server_version'),'evidence',out.name,flush=True)
    records = []
    try:
        with out.open('x') as log:
            for day,(n,mode) in zip(days,PLAN,strict=True):
                row = one(root,worker,reviewer,day,n,mode,errors)
                records.append(row)
                log.write(json.dumps(row,ensure_ascii=False)+'\n')
                log.flush()
                os.fsync(log.fileno())
                check_measurements(row)
                print(day,mode,"files to candidate",row["end_to_end_seconds"],"worker",row['worker_seconds'],flush=True)
    finally:
        stop.set()
        timer.join(timeout=300)
    require(not timer.is_alive() and not errors, 'scanner completion')
    require(sql("select count(*),count(distinct business_date),count(*) filter(where state='REVIEW_PENDING') from batch")=='5|5|5'
            and sql('select count(*) from report')=='0' and sql('select count(*) from outbox')=='0',
            "unintended output or missing batch")
    summary=peak_summary(records)
    print("peak summary",json.dumps(summary))
    enforce_budget(summary)


if __name__=='__main__':
    main(sys.argv[1])
