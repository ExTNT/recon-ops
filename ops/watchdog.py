"""Persist incident transitions independently of cluster availability."""
from pathlib import Path
import json
import os
import re
import sys
import time

LIMITS={'recon_scan_age_seconds':240,'recon_expired_leases':0,'recon_overdue_receipts':0,'recon_open_alerts':0}


def observe(metrics, now, state):
    issues=[]
    for key,limit in LIMITS.items():
        if key not in metrics: issues.append('MISSING_'+key)
        elif metrics[key]>limit: issues.append(key)
    depth=metrics.get('recon_queue_depth')
    if depth is None: issues.append('MISSING_queue')
    elif depth==0 or depth!=state.get('depth'):
        state.update(depth=depth,changed=now)
    elif now-state['changed']>=600: issues.append('QUEUE_STALLED')
    return issues


def events(state, now, problems, acknowledge=None, boot_id=None):
    current=state.setdefault('current',{})
    if acknowledge:
        code,person=acknowledge
        if code not in current or not re.fullmatch('[a-zA-Z0-9_-]{3,64}',person): raise ValueError('unknown incident or actor')
        current[code].update(actor=person,ack=now)
        yield dict(event='ACK',actor=person,code=code,time=now)
        return
    if 'last' in state:
        elapsed=now-state['last']
        changed=boot_id is not None and state.get('boot_id',boot_id)!=boot_id
        if changed or elapsed<0 or elapsed>150:
            reason='BOOT' if changed else 'CLOCK' if elapsed<0 else 'DELAY'
            yield dict(event='GAP',reason=reason,start=state['last'],time=now)
    if boot_id is not None:
        state['boot_id']=boot_id
    state['last']=now
    for code in sorted(set(problems)):
        if code not in current:
            current[code]=dict(opened=now,last=now)
            yield dict(event='OPEN',code=code,time=now)
        elif now-current[code]['last']>=1800:
            current[code]['last']=now
            yield dict(event='REMINDER',code=code,time=now,owner=current[code].get('actor'))
    for code in list(current):
        if code not in problems:
            yield dict(event='RECOVERED',code=code,time=now,opened=current.pop(code)['opened'])
            yield dict(event='CLOSED',code=code,time=now)


def main():
    root=Path('/var/lib/recon-watchdog')
    file=root/'health.json'
    state=json.loads(file.read_text()) if file.is_file() else {}
    now=int(time.time())
    if sys.argv[1]=='--ack':
        action=events(state,now,[],sys.argv[2:])
    else:
        metrics={}
        for line in sys.stdin:
            pair=line.strip().split()
            if len(pair)==2 and pair[0].startswith('recon_') and pair[1].isdigit():
                metrics[pair[0]]=int(pair[1])
        problems=sys.argv[2:]
        if 'API_DOWN' not in problems:
            problems+=observe(metrics,now,state)
        else:
            problems+= [i for i in state.get('current',{}) if i.startswith(('recon_','MISSING_','QUEUE_'))]
        boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        action=events(state,now,problems,boot_id=boot_id)
    for e in action:
        print(json.dumps(e,sort_keys=True), flush=True)
    tmp=root/'next.json'
    tmp.write_text(json.dumps(state))
    if os.getuid()==0:
        owner=root.stat()
        os.chown(tmp,owner.st_uid,owner.st_gid)
    os.replace(tmp,file)


if __name__=='__main__':
    main()
