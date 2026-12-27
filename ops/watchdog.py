"""Persist incident transitions independently of cluster availability."""
from pathlib import Path
import json
import os
import re
import stat
import sys
import tempfile
import time

LIMITS={'recon_scan_age_seconds':240,'recon_expired_leases':0,'recon_overdue_receipts':0,
        'recon_open_alerts':0,'recon_deadline_risks':0,'recon_stale_forecasts':0}


def observe(metrics, now, state):
    issues=[]
    for key,limit in LIMITS.items():
        if key not in metrics: issues.append('MISSING_'+key)
        elif metrics[key]>limit: issues.append(key)
    depth=metrics.get('recon_queue_depth')
    if depth is None: issues.append('MISSING_queue')
    elif depth==0 or depth!=state.get('depth') or now<state.get('changed',now):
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


def backup_issues(root, now):
    """Only accept the two root-published single-line Unix timestamps."""
    failures=[]
    for name,limit,issue in (("recovery-point",900,"RECOVERY_POINT_STALE"),
                             ("wal-check",600,"WAL_UNVERIFIED")):
        try:
            fd=os.open(root/name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            try:
                info=os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_size>21:
                    raise ValueError("invalid marker")
                raw=os.read(fd,22)
            finally:
                os.close(fd)
            if not re.fullmatch(rb"[1-9][0-9]{0,19}\n",raw) or not 0<=now-int(raw)<=limit:
                failures.append(issue)
        except (OSError,ValueError):
            failures.append(issue)
    return failures


def observations(lines):
    wanted=set(LIMITS)|{"recon_queue_depth"}
    seen=set()
    result={}
    for line in lines:
        pair=line.split()
        if not pair or pair[0] not in wanted:
            continue
        key=pair[0]
        if key in seen:
            result.pop(key,None)
            continue
        seen.add(key)
        if len(pair)==2 and re.fullmatch(r"[0-9]{1,20}",pair[1]):
            result[key]=int(pair[1])
    return result


def check_metrics(metrics,now,state,offline):
    # A missing observation cannot close a previously open business incident.
    current=state.get("current",{})
    if offline:
        return [code for code in current if code.startswith(("recon_","MISSING_","QUEUE_"))]
    problems=observe(metrics,now,state)
    for code in current:
        key="recon_queue_depth" if code=="QUEUE_STALLED" else code
        if key.startswith("recon_") and key not in metrics:
            problems.append(code)
    return problems


def valid_state(state):
    if type(state) is not dict or type(state.get("current")) is not dict:
        return False
    for field in ("last","depth","changed"):
        if field in state and type(state[field]) is not int:
            return False
    if ("depth" in state)!=("changed" in state):
        return False
    if "boot_id" in state and not isinstance(state["boot_id"],str):
        return False
    for code,item in state["current"].items():
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}",code) or type(item) is not dict:
            return False
        if any(type(item.get(k)) is not int for k in ("opened","last")):
            return False
        if "actor" in item and (type(item["actor"]) is not str
                                or not re.fullmatch(r"[a-zA-Z0-9_-]{3,64}",item["actor"])
                                or type(item.get("ack")) is not int):
            return False
    return True


def load_state(root):
    src=root/"health.json"
    bad=root/"health.invalid"
    problems=["WATCHDOG_STATE_CORRUPT"]
    raw=None
    try:
        fd=os.open(src,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        try:
            info=os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size>1024*1024:
                raise ValueError("invalid watchdog state")
            raw=os.read(fd,info.st_size+1)
        finally:
            os.close(fd)
        state=json.loads(raw)
        if not valid_state(state):
            raise ValueError("invalid watchdog state")
    except FileNotFoundError:
        state={}
    except (OSError,ValueError,RecursionError):
        # Keep the first damaged snapshot even if the active file is
        # subsequently written in place. Never follow an unexpected symlink.
        try:
            if raw is None:
                os.link(src,bad,follow_symlinks=False)
            else:
                fd=os.open(bad,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
                with os.fdopen(fd,"wb") as snapshot:
                    snapshot.write(raw)
                    snapshot.flush()
                    os.fsync(snapshot.fileno())
        except FileExistsError:
            pass
        return {},problems
    return state,problems if os.path.lexists(bad) else []


def save_state(root,state):
    if not valid_state(state):
        raise ValueError("refusing invalid health snapshot")
    with tempfile.NamedTemporaryFile("w",dir=root,prefix=".health-",delete=False) as tmp:
        try:
            json.dump(state,tmp,sort_keys=True)
            tmp.flush()
            if os.getuid()==0:
                owner=root.stat()
                os.fchown(tmp.fileno(),owner.st_uid,owner.st_gid)
            os.fsync(tmp.fileno())
            os.replace(tmp.name,root/"health.json")
            directory=os.open(root,os.O_RDONLY|os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def main():
    root=Path('/var/lib/recon-watchdog')
    state,alerts=load_state(root)
    now=int(time.time())
    if sys.argv[1]=='--ack':
        action=events(state,now,[],sys.argv[2:])
    elif sys.argv[1]=='--check':
        problems=sys.argv[2:]+alerts+backup_issues(Path('/var/lib/recon'),now)
        problems+=check_metrics(observations(sys.stdin),now,state,'API_DOWN' in problems)
        boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        action=events(state,now,problems,boot_id=boot_id)
    else:
        raise SystemExit("expected --check or --ack")
    for e in action:
        print(json.dumps(e,sort_keys=True), flush=True)
    save_state(root,state)


if __name__=='__main__':
    main()
