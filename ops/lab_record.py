"""Retain only checked, bounded observations from offline TEST guest executions."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

if __package__:
    from .release import checksum
    from .signed_record import record
else:
    from release import checksum
    from signed_record import record


ROOT=Path(__file__).resolve().parents[1]
ACTIONS={'test-lab':('A18',), 'test-lab-reboot':('A18','A21','A22'),
         'test-lab-rebuild':('A18','A23'), 'test-lab-upgrade':('A19','A25'),
         'test-lab-migrate':()}
TWO_PACKAGES={'test-lab-upgrade','test-lab-migrate'}
HEX=r'[0-9a-f]{64}'
ID=r'lab_check_[0-9a-f]{12}'
VERSION=r'[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?'
DATE=r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:Z|[+]00:00)'
STAMP=re.compile('^'+DATE+' ')
FINAL='PASS isolated TEST only. Cold install, browser, privacy, network policy and reinstall.'
LEDGER='Database identity, gate, users, credentials, watermark, tasks, reports, receipts, PVC, Secret and CronJob unchanged'
MONITOR='PASS standard K3s scrape, ApiDown, alert resolution and original reports'
PRESSURE='A21 isolated guest. Automatic retry, conservation, report digests and receipt IDs verified.'
DRAIN='same migrations, credentials, ledger and pending request, drain and resume'
PHASES=['Only loopback, no external route','Guest SSH host key matched, clock synchronized',
        'Verified absent /etc/rancher/k3s','Verified absent /var/lib/rancher/k3s',
        'Verified absent /usr/local/bin/k3s','Verified absent /etc/recon/instance',
        'Verified absent /srv/recon','portal healthz OK','portal readyz OK',
        'Installed frozen. Bootstrap identities and complete change approval before activation.']
CONNECTION='portal reached API and direct PostgreSQL connection was denied'
HOME=r'portal JSP, six tabs and 5 WAR assets verified\. Home ([0-9]{1,8}\.[0-9]) ms, total ([0-9]{1,8}\.[0-9]) ms'
ROTATED=r'Guest entry rotation verified\. Enforcing, httpd_log_t, mode 0600, ([0-9]{1,2}) TLS probes accounted for'
GATEWAY=(r'portal anonymous session and identity denial verified\. '
         r'Init ([0-9]{1,8}\.[0-9]) ms, denial ([0-9]{1,8}\.[0-9]) ms')
LOGINS=r'Browser logins ([0-9]{1,4}), first ([0-9]{1,8}) ms, slowest ([0-9]{1,8}) ms'
SUBMISSIONS=LOGINS.replace('Browser logins','Browser submissions')
CHECKPOINT=(r'Guest approved backup (QA_(?:ACTIVATE|RESUME|REPLACEMENT|MIGRATED|OPEN_NEXT|BACK|RETURN|CUTOVER)) '
            rf'({VERSION}) WAL epoch ([1-9][0-9]{{9}}) registered ([1-9][0-9]{{9}})')
ENTRY_TRACE=(r'Guest method, entry and upstream status, elapsed and upstream seconds '
             r'(GET|POST|PUT|DELETE) [1-5][0-9]{2} (?:[1-5][0-9]{2}|-) (?:\d{1,5}\.\d{3}|-) (?:\d{1,5}\.\d{3}|-)')
LOGIN_TRACE=(r'FAIL: Browser login [0-9]{1,4} failed at (?:navigation|form|submit|workspace|identity), '
             r'(?:TimeoutError|AssertionError|Error) after [0-9]{1,8} ms\. Response timings '
             r'(?:(?:csrf|me|sessions) [1-5][0-9]{2} at [0-9]{1,8} ms(?:, |$)){0,8}')
COUNTS=r'Guest login, denial, configuration, reports, receipts(?:\|[0-9]{1,7}){5}'
POD=r'Guest (?:api|db|portal|dispatch|worker|scan|prometheus|alertmanager) '
FAILURE_DETAILS=[ENTRY_TRACE,LOGIN_TRACE,COUNTS,
    (r'FAIL: Browser query (?:alerts|assignments|batches|cases|case-events|config-versions|files|'
     r'pending-inputs|receipts|reports|unknown) status (?:[1-5][0-9]{2}|unavailable) after [0-9]{1,8} ms'),
    (r'Guest API event (?:request_failed|sql_failure|audit_failed|database_connect_pending|'
     r'request_slow|transaction_retry) classification (?:dependencies|timeout|cancelled|connection|'
     r'lock|sql|storage|other) sqlstate (?:57014|55P03|40001|40P01|53300|57P0[123]|0800[0136]|other) '
     r'count [1-9][0-9]{0,5}'),
    POD+r'containers [0-9]{1,6} ready [0-9]{1,6} restarts [0-9]{1,8} last OOM [0-9]{1,6}',
    (POD+r'warning (?:Unhealthy|BackOff|Failed|FailedScheduling|FailedMount|FailedAttachVolume|'
     r'FailedCreatePodSandBox|Evicted|Killing|NetworkNotReady|FailedCreate|FailedKillPod|SandboxChanged|other) '
     r'probe (?:other|startup|readiness|liveness) count [1-9][0-9]{0,5}'),
    POD+r'sandbox (?:deadline|permission|storage|network|image|other) count [1-9][0-9]{0,5}',
    POD+r'pending (?:startup|readiness|waiting|terminated) count [1-9][0-9]{0,5}',
    r'Guest DB connections, blocked, idle transaction, rollbacks, deadlocks(?:\|[0-9]{1,19}){5}',
    (r'Guest (?:API no classified events|no classified pod warnings|diagnostics exceeded limit|'
     r'(?:API|pod|diagnostic|rollout) sample unavailable)'),
]
LOGS=r'isolated log privacy checks passed for ([0-9]+) files, ([0-9]+) lines'
RUNTIME=rf'runtime ({VERSION}) (frozen|prepared|active|observe) verified ([0-9]+) controllers, image IDs, volumes, policies, settings and local routing'
REPORT=rf'([0-9-]{{10}}) per source ([0-9]+) different ([0-9]+) conserved ({HEX})'
ROLLBACK=rf'PASS (QA_[A-Z_]+) ({VERSION}) to ({VERSION})\. Ledger, delivery, identities and credentials unchanged\. ({HEX})'
REPLAY=rf'HTTPS independent REVIEWER and RECIPIENT read one PENDING replay and two receipts ({HEX})'
PREFIX=r'Verified migration prefix ([0-9]+) through ([0-9]+) and backfilled history'
UNCHANGED=r'Verified unchanged migration ledger ([1-9][0-9]{0,4})'
MAIN_STAGES=('install','activate','browser','verification','reinstall')
CHANGE_STAGES={'test-lab-reboot':('reboot','pressure'),
               'test-lab-rebuild':('replacement',),
               'test-lab-migrate':('QA_FORWARD','QA_MIGRATED'),
               'test-lab-upgrade':('QA_UPGRADE','QA_OPEN_NEXT','QA_ROLLBACK','QA_BACK',
                                   'QA_REAPPLY','QA_RETURN','QA_CUTOVER')}
TIMED_NAMES=MAIN_STAGES+('monitor',)+sum(CHANGE_STAGES.values(),())
TIMING=r'Guest stage ('+'|'.join(TIMED_NAMES)+r') completed in ([1-9][0-9]{0,7}) ms'
FORWARD=(rf'PASS forward-only TEST migration ({VERSION}) ({VERSION}) '
         'published cases, roles, encrypted enrollment, password rotation, revocation and receipts verified')
REVOKED='Two account audit actions, no temporary secrets, live sessions or grants, two receipts'
ACCOUNT='HTTPS denial before grant, independent approval, rotation, old session and final grant revocation verified'
CYCLE=rf'PASS TEST release cycle ({VERSION}) ({VERSION}) ({VERSION}) ({VERSION}) '+DRAIN
TRANSFER=(r'PASS three TEST guests, frozen replacement, independent new backup, two batches, two historical receipts\. '
          r'Source point age ([0-9]+) s, elapsed through final shutdown ([0-9.]+) s\. Guest storage shares one host\.')
RESERVATION=r'(initial|reserved|released) epoch ([0-9]+) work bytes ([0-9]+) available ([0-9]+) pct ([0-9.]+)'
TIMES=['SSH and synchronized clock','Business read/write reactivated','Catch-up and historical receipts verified']
HOLD='Source TEST preservation recorded exactly once'
LIFT='Replacement TEST preservation verified and independently released while frozen'
FIXED=PHASES+[FINAL,LEDGER,MONITOR,CONNECTION,PRESSURE,HOLD,LIFT,ACCOUNT,REVOKED,
             'Sending reboot request to isolated guest','abrupt stop limited to the one TEST worker inside QEMU',
             '1|FAILED|||','2|SUCCEEDED|MATCHED|1200|true',
             'first attempt, candidates, alerts, validated manifests QUEUED|FAILED|RESOURCE_LIMIT|0|1|2',
             'Verified schema, accounts, approvals, deliveries, audit, references, book and session revocation',
             'Replacement verified and frozen. Separate output ownership, review and activation required.']
HANDOVER=rf'Guest handover checked 27 files ({VERSION}) ({HEX})'
GUEST_RESOURCES=r'Guest TCG (4|8) vCPU (8448|16384) MiB host memory (anonymous|file)'
PATTERNS=[*FAILURE_DETAILS,GUEST_RESOURCES,TIMING,HANDOVER,HOME,ROTATED,GATEWAY,LOGINS,SUBMISSIONS,CHECKPOINT,
          FORWARD,PREFIX,UNCHANGED,RUNTIME,LOGS,REPORT,ROLLBACK,REPLAY,CYCLE,TRANSFER,RESERVATION,
          rf'ACTIVE {ID}',r'(?:k3s|containerd) [0-9]+ log lines, no external registry requests detected',
          r'[0-9-]{10}[|](?:LEASE_LOST|SUCCEEDED)[|][0-9]+[|][0-9]+[|][01]',
          rf'WITNESS recon_[0-9]{{8}}T[0-9]{{6}}Z {HEX} [0-9]+ [0-9]+ {HEX} {HEX}',
          rf'WITNESS {HEX} {HEX}',rf'WITNESS recon_[0-9]{{8}}T[0-9]{{6}}Z [0-9]+ {HEX}',
          rf'WITNESS {HEX} [0-9]+ {HEX} {HEX}', rf'FULL_BACKUP recon_[0-9]{{8}}T[0-9]{{6}}Z',
          *[phrase+r' [0-9.]+ s' for phrase in TIMES]]


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def browser(raw):
    try:
        data=record(raw.encode())
        expected={'revisions':2,'receipts':2,'first':'DIFF','second':'MATCHED',
                  'audited_views':12,'stale_approval_guarded':True,'resumed':False}
        if not (all(type(data[k]) is type(v) and data[k]==v for k,v in expected.items())
                and re.fullmatch(r'[0-9]+(?:[.][0-9]+){1,3}',data['browser'])
                ):
            return None
        if 'privacy' not in data:
            # Older browser runners did not emit response counters. This
            # format can only seed a forward migration and never A17/A18.
            if set(data)!=set(expected)|{'browser'}:
                return None
            return json.dumps(dict(expected,browser=data['browser']),separators=(',',':'))
        counts={k:data['privacy'][k] for k in ('gateway_json','cookie_checks','report_parts')}
        if "receipt_reloads" in data['privacy']:
            reloads=data['privacy']['receipt_reloads']
            if type(reloads) is not int or reloads!=2:
                return None
            counts['receipt_reloads']=reloads
        if not (all(type(v) is int and 0<v<10000000 for v in counts.values())
                and counts['cookie_checks']>=8 and counts['report_parts']==8):
            return None
        return json.dumps(dict(expected,privacy=counts,browser=data['browser']),separators=(',',':'))
    except (KeyError,TypeError,SystemExit,ValueError,RecursionError):
        return None


def safe_line(line):
    if not isinstance(line,str) or len(line)>2048:
        return None
    if line.startswith('{"revisions":'):
        return browser(line)
    line=STAMP.sub('',line,count=1)
    if line in FIXED or any(re.fullmatch(pattern,line) for pattern in PATTERNS):
        return line
    return None


def phases(lines, expected):
    where=0
    for item in expected:
        try:
            where=lines.index(item,where)+1
        except ValueError:
            raise ValueError('missing or out-of-order evidence '+item[:65]) from None


def found(lines,pattern):
    return [m.groups() for line in lines if (m:=re.fullmatch(pattern,line))]


def one(lines,pattern):
    values=found(lines,pattern)
    check(len(values)==1,'missing or duplicate observation '+pattern[:50])
    return values[0]


def measured(lines, action, profile, version, previous):
    check(action in ACTIONS and profile in ('compact','standard') and re.fullmatch(VERSION,version),
          'unsupported guest identity')
    check(0<len(lines)<=512 and all(line and safe_line(line)==line for line in lines),'unsafe or missing observations')
    check(not any(re.fullmatch(p,line) for p in FAILURE_DETAILS for line in lines),
          'failed browser run')
    check(action in TWO_PACKAGES or previous is None,'unexpected previous version')
    if action in TWO_PACKAGES:
        check(previous and re.fullmatch(VERSION,previous) and previous!=version,'two versions required')
    phases(lines,PHASES)
    source=previous if action in TWO_PACKAGES else version
    controller_count='6' if profile=='compact' else '8'
    snapshots=found(lines,RUNTIME)
    check(all((source,phase,controller_count) in snapshots for phase in ('frozen','active','observe')),
          'runtime not checked')
    raw=[x for x in lines if x.startswith('{"revisions":')]
    check(len(raw)==1,'browser result missing')
    check('privacy' in json.loads(raw[0]) or action=='test-lab-migrate','browser privacy counts required')
    files,count=map(int,one(lines,LOGS))
    check(files>0 and count>0,'missing log sample')
    for service in ('k3s','containerd'):
        samples=found(lines,service+r' ([0-9]+) log lines, no external registry requests detected')
        check(samples and all(int(x[0])>0 for x in samples),'missing registry verification')
    first_activation=found(lines,rf'(ACTIVE {ID})')
    check(first_activation,'initial writer activation missing')
    phases(lines,[first_activation[0][0],raw[0],CONNECTION,LEDGER,FINAL])
    out=dict(browser=json.loads(raw[0]),controllers=int(controller_count),log_files=files,log_lines=count)
    resources=found(lines,GUEST_RESOURCES)
    if resources:
        cpu,memory,backend=one(lines,GUEST_RESOURCES)
        valid=(cpu,memory)==('8','16384') if profile=='standard' else (cpu,memory,backend)==('4','8448','anonymous')
        check(valid,'guest profile does not match recorded resources')
        phases(lines,[PHASES[0],f'Guest TCG {cpu} vCPU {memory} MiB host memory {backend}',PHASES[1]])
        out['guest_resources']=dict(vcpus=int(cpu),memory_mib=int(memory),host_backend=backend)
    durations=found(lines,TIMING)
    if durations:
        expected=MAIN_STAGES+(('monitor',) if profile=='standard' else ())+CHANGE_STAGES.get(action,())
        check(tuple(label for label,_ in durations)==expected,'guest stages missing, repeated or out of order')
        marks={label:f'Guest stage {label} completed in {ms} ms' for label,ms in durations}
        order=[PHASES[-1],marks['install'],first_activation[0][0],marks['activate'],raw[0],
               marks['browser'],CONNECTION,marks['verification'],LEDGER,marks['reinstall']]
        if profile=='standard':
            order.extend([MONITOR,marks['monitor']])
        if action=='test-lab-reboot':
            order.extend([marks['reboot'],PRESSURE,marks['pressure']])
        if action in TWO_PACKAGES:
            switches=[line for line in lines if re.fullmatch(ROLLBACK,line)]
            check(len(switches)==len(CHANGE_STAGES[action]),'expected timed change steps')
            for name,step in zip(CHANGE_STAGES[action],switches,strict=True):
                order.extend([step,marks[name]])
        order.append(FINAL)
        if action=='test-lab-rebuild':
            order.append(marks['replacement'])
        phases(lines,order)
        out['stage_ms']={label:int(ms) for label,ms in durations}
    points=found(lines,CHECKPOINT)
    if points:
        expected=[("QA_ACTIVATE",source)]
        if action=="test-lab-reboot":
            expected.append(("QA_RESUME",version))
        elif action=="test-lab-rebuild":
            expected.append(("QA_REPLACEMENT",version))
        elif action=="test-lab-migrate":
            if points[0][0]=="QA_MIGRATED":
                expected=[]  # Earlier packages did not bind backup provenance.
            expected.append(("QA_MIGRATED",version))
        elif action=="test-lab-upgrade":
            expected.extend([("QA_OPEN_NEXT",version),("QA_BACK",previous),
                             ("QA_RETURN",version),("QA_CUTOVER",version)])
        check([pair[:2] for pair in points]==expected and all(int(p[3])>=int(p[2]) for p in points),
              "missing or inconsistent approved recovery point")
        marks=[line for line in lines if re.fullmatch(CHECKPOINT,line)]
        if points[0][0]=="QA_ACTIVATE":
            phases(lines,[first_activation[0][0],marks[0],raw[0]])
            marks=marks[1:]
        if marks:
            phases(lines,[LEDGER,*marks])
        out["backup_markers"]=[dict(change=tag,version=v,wal_epoch=int(t),
                                    registration_lag_seconds=int(r)-int(t)) for tag,v,t,r in points]
    sessions=found(lines,LOGINS)
    if sessions:
        count,first,slowest=map(int,one(lines,LOGINS))
        check(0<first<=slowest and count==out['browser'].get('privacy',{}).get('cookie_checks'),
              'missing or inconsistent browser login timing')
        out['authentication']=dict(sessions=count,first_ms=first,slowest_ms=slowest)
    if found(lines,SUBMISSIONS):
        submissions,initial,worst=map(int,one(lines,SUBMISSIONS))
        timing=out.get('authentication',{})
        check(submissions==timing.get('sessions') and 0<initial<=worst<=timing['slowest_ms']
              and initial<=timing['first_ms'],'inconsistent login submission times')
        timing.update(first_submit_ms=initial,slowest_submit_ms=worst)
    handshakes=[(float(init),float(denied)) for init,denied in found(lines,GATEWAY)]
    if handshakes:
        check(all(min(x)>0 for x in handshakes),'invalid anonymous session timings')
        out['gateway']=dict(samples=len(handshakes),max_init_ms=max(x[0] for x in handshakes),
                            max_identity_denial_ms=max(x[1] for x in handshakes))
    if found(lines,HANDOVER):
        target,checksum=one(lines,HANDOVER)
        check(target==version,'unexpected handover release')
        phases(lines,[LEDGER,next(line for line in lines if re.fullmatch(HANDOVER,line)),FINAL])
        out['handover_inventory']=dict(files=27,release_sha256=checksum)
    rotations=found(lines,ROTATED)
    if rotations:
        check(len(rotations)==1 and 2<=int(rotations[0][0])<=25,'missing or duplicated HTTPS probe')
        phases(lines,[LEDGER,next(line for line in lines if re.fullmatch(ROTATED,line)),FINAL])
        out['entry_rotation']=dict(enforcing=True,log_type='httpd_log_t',mode='0600',probes=int(rotations[0][0]))
    probes=[(float(home),float(total)) for home,total in found(lines,HOME)]
    if probes:
        check(len(probes)>=2 and all(0<home<=total for home,total in probes),'incomplete JSP and asset checks')
        out.update(portal_probes=len(probes),max_home_ms=max(x[0] for x in probes),
                   max_portal_assets_ms=max(x[1] for x in probes))
    if profile=='standard':
        phases(lines,[LEDGER,MONITOR,FINAL])
        out['alert']='ApiDown'
    if action in ('test-lab-reboot','test-lab-rebuild'):
        batches=found(lines,REPORT)
        check([b[:3] for b in batches]==[('2026-12-19','30000','30000'),('2026-12-20','1200','0')]
              and batches[0][3]!=batches[1][3], 'candidate checks')
        out['candidate_digests']=[b[3] for b in batches]
    if action=='test-lab-reboot':
        times=[float(one(lines,phrase+r' ([0-9.]+) s')[0]) for phrase in TIMES]
        check(0<times[0]<=times[1]<=times[2]<=900,'reboot budget')
        lost=one(lines,r'2026-12-19[|]LEASE_LOST[|]1[|]([0-9]+)[|]0')
        check(0<int(lost[0])<30000,'not a partially written attempt')
        space=found(lines,RESERVATION)
        check([s[0] for s in space]==['initial','reserved','released'] and len({s[2] for s in space})==1
              and 0<int(space[0][1])<=int(space[1][1])<=int(space[2][1]),'space phases')
        marks=[line for line in lines if re.fullmatch(RESERVATION,line)]
        phases(lines,[LEDGER,'abrupt stop limited to the one TEST worker inside QEMU',
                      'Sending reboot request to isolated guest',
                      *[next(line for line in lines if line.startswith(s+' ')) for s in TIMES],
                      '2026-12-18|SUCCEEDED|1|2|1','2026-12-18|SUCCEEDED|1|0|1',
                      '2026-12-19|LEASE_LOST|1|'+lost[0]+'|0','2026-12-19|SUCCEEDED|2|30000|1',
                      '2026-12-20|SUCCEEDED|1|0|1',marks[0],marks[1],
                      'first attempt, candidates, alerts, validated manifests QUEUED|FAILED|RESOURCE_LIMIT|0|1|2',
                      marks[2],'1|FAILED|||','2|SUCCEEDED|MATCHED|1200|true',PRESSURE,FINAL])
        pct=[100*int(s[3])/int(s[2]) for s in space if int(s[2])>0]
        check(len(pct)==3 and pct[0]>15 and 10<pct[1]<15 and 15<pct[2]<=100 and pct[0]<=100
              and all(abs(float(s[4])-pct[i])<=0.001 for i,s in enumerate(space)), 'watermark')
        out.update(host_seconds=times[0],write_seconds=times[1],catchup_seconds=times[2],
                   interrupted_rows=int(lost[0]),work_available_percent=[round(p,3) for p in pct])
    if action=='test-lab-migrate':
        first,last=map(int,one(lines,PREFIX))
        check(0<first<last and last>=15 and one(lines,FORWARD)==(previous,version),'invalid forward migration')
        check(all((version,phase,controller_count) in snapshots for phase in ('active','observe')),
              'missing new runtime')
        pairs=found(lines,ROLLBACK)
        check([p[:3] for p in pairs]==[('QA_FORWARD',previous,version),('QA_MIGRATED',version,version)] and
              len({p[3] for p in pairs})==1,'migration changed ledger or credentials')
        keys=found(lines,REPLAY)
        check(len(keys)==3 and len(set(keys))==1,'pending replay or receipt changed')
        read=next(line for line in lines if re.fullmatch(REPLAY,line))
        phases(lines,[LEDGER,read,next(line for line in lines if re.fullmatch(PREFIX,line)),read,
                      REVOKED,ACCOUNT,read,CONNECTION,next(line for line in lines if re.fullmatch(FORWARD,line)),FINAL])
        out.update(ledger=pairs[0][3],pending=keys[0][0],schema_before=first,schema_after=last,
                   session_revoked=True)
    if action=='test-lab-upgrade':
        pairs=found(lines,ROLLBACK)
        check([p[0] for p in pairs]==['QA_UPGRADE','QA_OPEN_NEXT','QA_ROLLBACK','QA_BACK','QA_REAPPLY',
              'QA_RETURN','QA_CUTOVER'] and len({p[3] for p in pairs})==1,'release ledger changed')
        route=[previous,version,version,previous,previous,version,version,version]
        check([p[1:3] for p in pairs]==list(zip(route,route[1:])),'inconsistent release order')
        keys=found(lines,REPLAY)
        check(len(keys)==4 and len(set(keys))==1,'pending row or receipt mismatch')
        check(one(lines,CYCLE)==(previous,version,previous,version),'incomplete change')
        same=found(lines,UNCHANGED)
        check(len(same)==3 and len(set(same))==1,'migration ledger missing or changed')
        schema=next(line for line in lines if re.fullmatch(UNCHANGED,line))
        read=next(line for line in lines if re.fullmatch(REPLAY,line))
        steps=[line for line in lines if re.fullmatch(ROLLBACK,line)]
        sequence=[LEDGER]
        for label,step in zip(pairs,steps,strict=True):
            if label[1]!=label[2]:
                sequence.extend([schema,step])
            else:
                active=(f'runtime {label[2]} active verified {controller_count} controllers, image IDs, '
                        'volumes, policies, settings and local routing')
                sequence.extend([active,step,read])
        phases(lines,sequence+[next(line for line in lines if re.fullmatch(CYCLE,line)),FINAL])
        out.update(ledger=pairs[0][3],pending=keys[0][0],unchanged_migrations=int(same[0][0]))
    if action=='test-lab-rebuild':
        points=[r.split()[1:] for r in lines if r.startswith('WITNESS ')]
        check([len(p) for p in points]==[6,2,3,4],'incomplete transfer evidence')
        old,transfer,fresh,bound=points
        check(old[1]==transfer[1]==bound[0] and old[2]!=fresh[1] and old[4]!=fresh[2] and
              bound[1:3]==fresh[1:] and old[5]==bound[3], 'handoff mismatch')
        phases(lines,[HOLD,FINAL,'Verified schema, accounts, approvals, deliveries, audit, references, book and session revocation',
                      'Replacement verified and frozen. Separate output ownership, review and activation required.',LIFT])
        out['preservation_released']=True
        full=one(lines,r'FULL_BACKUP (recon_[0-9]{8}T[0-9]{6}Z)')[0]
        lag,elapsed=one(lines,TRANSFER)
        check(0<=int(lag)<=900 and 0<float(elapsed)<=14400 and full>fresh[0],'transfer time or checkpoint')
        out.update(source_point=old[0],point_age_seconds=int(lag),elapsed_seconds=float(elapsed),
                   book=old[1],transfer=transfer[0],replacement_point=full,shared_host=True)
    return out


def validate(data):
    fields={'schema','environment','status','command','profile','version','previous','started_at',
            'exit_code','elapsed_ms','harness_sha256','release_sha256','prior_sha256','transcript_sha256',
            'events','observed'}
    check(isinstance(data,dict) and set(data)==fields and data['schema'] in ('guest-1','guest-2','guest-3')
          and data['environment']=='isolated-guest' and data['status']=='PASS'
          and type(data['exit_code']) is int and data['exit_code']==0
          and type(data['elapsed_ms']) is int and data['elapsed_ms']>0 and
          datetime.fromisoformat(data['started_at']).tzinfo is not None,'invalid guest record')
    command=data['command']
    action=command.removeprefix('make ')
    check(action in ACTIONS and command=='make '+action,'unknown guest command')
    check(all(re.fullmatch(HEX,data[k]) for k in ('harness_sha256','release_sha256','transcript_sha256')),
          'digest missing')
    if action in TWO_PACKAGES:
        check(re.fullmatch(HEX,data['prior_sha256']) and data['prior_sha256']!=data['release_sha256'],
              'previous release missing')
    else:
        check(data['prior_sha256'] is None,'unexpected prior release')
    metrics=measured(data['events'],action,data['profile'],data['version'],data['previous'])
    check(('guest_resources' in metrics)==(data['schema']=='guest-3'),'unexpected guest resource record')
    check(('stage_ms' in metrics)==(data['schema']!='guest-1') and
          sum(metrics.get('stage_ms',{}).values())<=data['elapsed_ms'],'missing or impossible guest stage times')
    check(json.dumps(metrics,sort_keys=True)==json.dumps(data['observed'],sort_keys=True),
          'observations and evidence differ')
    if action=='test-lab-reboot':
        check(metrics['catchup_seconds']*1000 < data['elapsed_ms'],'impossible elapsed time')
    if action=='test-lab-rebuild':
        check(metrics['elapsed_seconds']*1000 < data['elapsed_ms'],'impossible elapsed time')
    return action


def verify_package(package,version,sha):
    check(package.is_dir() and package.name=='recon-ops-'+version+'-linux-amd64'
          and (package/'version').read_text().strip()==version and
          checksum(package/'CHECKSUMS')==sha,'release does not match measurement')
    subprocess.run([sys.executable,'-B',ROOT/'ops/release.py','verify',package,version],
                   check=True,timeout=600,stdout=subprocess.DEVNULL)


def receipt_observations(data, browser_package):
    source=browser_package/'tests/e2e/portal.py'
    if source.is_file() and b'receipt_reloads' in source.read_bytes():
        check(data['observed']['browser']['privacy'].get('receipt_reloads')==2,
              'missing browser receipt checks after refresh')


def portal_observations(data, package):
    rules=package/'ops.mk'
    if rules.is_file() and re.search(rb'^handover-info:',rules.read_bytes(),re.M):
        check(data['observed'].get('handover_inventory')==dict(files=27,release_sha256=data['release_sha256']),
              'missing or mismatched handover release')
    if (package/'deploy/backup/register.sql').is_file():
        check(data['observed'].get('backup_markers'),'missing approved backup timestamps')
        check(data['observed'].get('gateway',{}).get('samples',0)>=2,'missing gateway verification')
        if data['command']!='make test-lab-migrate':
            check(data['observed'].get('authentication'),'missing browser login measurements')
    if (package/'deploy/systemd/recon-logrotate.timer').is_file():
        check('entry_rotation' in data['observed'],'missing guest log rotation check')
    if (package/'ops/portal_check.py').is_file():
        check(data['observed'].get('portal_probes',0)>=2,'missing portal content checks')


def verify_migrations(action,observed,previous,target):
    def migrations(folder):
        return [(f.name,checksum(f)) for f in sorted((folder/'db/migrations').glob('*.sql'))]
    before,after=migrations(previous),migrations(target)
    if action=='test-lab-upgrade':
        check(before and before==after and len(before)==observed.get('unchanged_migrations'),
              'unchanged migration ledger differs from packages')
    elif action=='test-lab-migrate':
        check(before and len(before)<len(after) and before==after[:len(before)] and
              (len(before),len(after))==(observed.get('schema_before'),observed.get('schema_after')),
              'migration prefix differs from packages')


def proof_for(case,path):
    try:
        check(path.is_absolute() and path.resolve()==path and path.is_file() and
              0<path.stat().st_size<=1048576,'expected bounded guest record')
        data=record(path.read_bytes())
        action=validate(data)
        check(case in ACTIONS[action],'guest action does not exercise this case')
        target=Path(os.getenv('RECON_LAB_RELEASE') or
                    ROOT/'dist'/('recon-ops-'+data['version']+'-linux-amd64')).resolve()
        verify_package(target,data['version'],data['release_sha256'])
        portal_observations(data,target)
        if action in TWO_PACKAGES:
            prior=Path(os.getenv('RECON_LAB_PREVIOUS') or
                       ROOT/'dist'/('recon-ops-'+data['previous']+'-linux-amd64')).resolve()
            verify_package(prior,data['previous'],data['prior_sha256'])
            verify_migrations(action,data['observed'],prior,target)
        receipt_observations(data, prior if action in TWO_PACKAGES else target)
        return dict(data,case=case)
    except (SystemExit,TypeError,AttributeError,KeyError) as exc:
        raise ValueError('invalid guest measurement') from exc


def harness_digest():
    h=hashlib.sha256()
    for p in sorted((ROOT/'tests/lab').iterdir()):
        if p.is_file() and p.suffix in ('.py','.yaml','.sh'):
            h.update((p.name+' '+checksum(p)+'\n').encode())
    for p in (ROOT/'ops/tests/monitoring.py',ROOT/'tests/bench/live.py',ROOT/'ops/lab_record.py'):
        h.update((str(p.relative_to(ROOT))+' '+checksum(p)+'\n').encode())
    return h.hexdigest()


def launch(argv):
    version,_,release,_,action,profile,prior=argv
    cmd=[ROOT/'tests/lab/network.sh',*argv]
    if action=='test-lab-media':
        return subprocess.call(cmd)
    check(action in ACTIONS and profile in ('compact','standard') and re.fullmatch(VERSION,version),
          'use a supported lab action')
    check(os.geteuid()!=0,'ordinary user required')
    os.umask(0o077)
    start=datetime.now(timezone.utc)
    t0=time.monotonic()
    run_id=start.strftime('lab-%Y%m%dT%H%M%S.%fZ-')+secrets.token_hex(4)
    folder=ROOT/'evidence'/run_id
    check(folder.parent.resolve()==folder.parent,'unexpected evidence root')
    folder.mkdir(mode=0o700,parents=True)
    data=dict(schema='guest-3',environment='isolated-guest',status='FAIL',command='make '+action,
              profile=profile,version=version,started_at=start.isoformat(),previous=None,
              events=[],observed={},harness_sha256=harness_digest(),prior_sha256=None,exit_code=None)
    transcript=hashlib.sha256()
    try:
        package=Path(release).resolve()
        data['release_sha256']=checksum(package/'CHECKSUMS')
        if action in TWO_PACKAGES:
            check(prior,'provide RECON_LAB_PREVIOUS')
            older=Path(prior).resolve()
            before=(older/'version').read_text().strip()
            check(re.fullmatch(VERSION,before),'invalid prior version')
            data.update(previous=before,prior_sha256=checksum(older/'CHECKSUMS'))
        with subprocess.Popen(cmd,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.STDOUT) as child:
            for raw in child.stdout:
                transcript.update(raw)
                sys.stdout.buffer.write(raw)
                sys.stdout.buffer.flush()
                item=safe_line(raw.decode(errors='replace').rstrip('\r\n'))
                if item is not None and len(data['events'])<=512:
                    data['events'].append(item)
            data['exit_code']=child.wait()
        data.update(transcript_sha256=transcript.hexdigest(),elapsed_ms=int((time.monotonic()-t0)*1000))
        if data['exit_code']==0:
            check(checksum(package/'CHECKSUMS')==data['release_sha256'],'changed release')
            if action in TWO_PACKAGES:
                check(checksum(older/'CHECKSUMS')==data['prior_sha256'],'changed prior release')
            data['observed']=measured(data['events'],action,profile,version,data['previous'])
            if action in TWO_PACKAGES:
                verify_migrations(action,data['observed'],older,package)
            portal_observations(data,package)
            receipt_observations(data,older if action in TWO_PACKAGES else package)
            validate(dict(data,status='PASS'))
            data['status']='PASS'
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        print('Guest verification stopped:',type(exc).__name__,str(exc)[:160] if isinstance(exc,ValueError) else '',
              file=sys.stderr)
        data['failure']=type(exc).__name__
    finally:
        if data['status']!='PASS' and data.get('exit_code')!=0 and PHASES[1] not in data['events']:
            data['status']='BLOCKED'
        data.setdefault('transcript_sha256',transcript.hexdigest())
        data.setdefault('elapsed_ms',int((time.monotonic()-t0)*1000))
        path=folder/'measurement.json'
        with path.open('x') as out:
            json.dump(data,out,indent=2)
            out.write('\n')
            out.flush()
            os.fsync(out.fileno())
        print('Guest measurement',data['status'],path.relative_to(ROOT),flush=True)
    return 0 if data['status']=='PASS' else 1


if __name__=='__main__':
    if len(sys.argv)!=8:
        raise SystemExit('Use make test-lab, test-lab-reboot, test-lab-upgrade, test-lab-migrate or test-lab-rebuild')
    raise SystemExit(launch(sys.argv[1:]))
