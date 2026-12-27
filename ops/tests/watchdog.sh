#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
python3 -B - <<'PY'
from ops.watchdog import events,observe,LIMITS
s={}
def run(t,p,ack=None):return [e['event'] for e in events(s,t,p,ack)]
assert run(0,['K3S_DOWN'])==['OPEN']
assert run(60,['K3S_DOWN'])==[]
assert run(70,[],['K3S_DOWN','oncall'])==['ACK']
assert run(1801,['K3S_DOWN'])==['GAP','REMINDER']
assert run(1860,[])==['RECOVERED','CLOSED']
v=dict.fromkeys(LIMITS,0)|{'recon_queue_depth':5}
assert observe(v,0,s)==[] and observe(v,600,s)==['QUEUE_STALLED']
v['recon_scan_age_seconds']=241
assert 'recon_scan_age_seconds' in observe(v,900,s)
assert 'MISSING_queue' in observe({},901,s)
for metric in ('recon_deadline_risks','recon_stale_forecasts'):
    zero=dict.fromkeys(LIMITS,0)|{'recon_queue_depth':0}
    assert observe(zero|{metric:1},1000,{})==[metric]
    assert 'MISSING_'+metric in observe({},1001,{})
    fault={}
    assert [e['event'] for e in events(fault,1002,observe(zero|{metric:1},1002,{}))]==['OPEN']
    assert [e['event'] for e in events(fault,1003,observe(zero,1003,{}))]==['RECOVERED','CLOSED']
print('watchdog early deadline warning and stale forecast lifecycle OK')
boot={}
assert list(events(boot,100,[],boot_id='first'))==[]
assert list(events(boot,110,[],boot_id='second'))==[dict(event='GAP',reason='BOOT',start=100,time=110)]
assert list(events(boot,115,[],boot_id='second'))==[]
assert list(events(boot,450,[],boot_id='third'))==[dict(event='GAP',reason='BOOT',start=115,time=450)]
assert list(events(boot,601,[],boot_id='third'))==[dict(event='GAP',reason='DELAY',start=450,time=601)]
assert list(events(boot,570,[],boot_id='third'))==[dict(event='GAP',reason='CLOCK',start=601,time=570)]
from ops.watchdog import observations, backup_issues, check_metrics, save_state, load_state
from pathlib import Path
from tempfile import TemporaryDirectory
import os
with TemporaryDirectory() as d:
    root=Path(d)
    point,wal=root/'recovery-point',root/'wal-check'
    stale,missing='RECOVERY_POINT_STALE','WAL_UNVERIFIED'
    now=1800000000
    problems=lambda t:backup_issues(root,t)
    assert problems(now)==[stale,missing]
    point.write_text(f"{now-900}\n")
    wal.write_text(f"{now-600}\n")
    assert problems(now)==[]
    assert problems(now+1)==[stale,missing]
    point.write_text(f"{now}\n")
    for bad in [f"{now+1}\n".encode(),b"01\n",b"\n",b"",b"\xff",
                b"1799999999+1\n",b"1800000000\n1800000000\n",b"1799999999  \n",
                b"1800000000\0",b"1"*5000]:
        wal.write_bytes(bad)
        assert problems(now)==[missing]
    wal.unlink()
    wal.symlink_to(point)
    assert problems(now)==[missing]
    wal.unlink()
    os.mkfifo(wal)
    assert problems(now)==[missing]
    wal.unlink()
    wal.write_text(f"{now}\n")
    state={}
    point.write_bytes(b"corrupt")
    assert [x["event"] for x in events(state,now,problems(now))]==['OPEN']
    assert list(events(state,now+1,problems(now+1)))==[]
    point.write_text(f"{now}\n")
    assert [x["event"] for x in events(state,now+2,problems(now+2))]==['RECOVERED','CLOSED']
    assert load_state(root)==({},[])
    save_state(root,state)
    assert load_state(root)==(state,[])
    for bad in (b"{",b"[]",b'{"current":[]}',b'{"current":{"K3S_DOWN":{"last":"abc"}}}',b'{"changed":1,"depth":true}'):
        (root/"health.json").write_bytes(bad)
        broken,issues=load_state(root)
        assert broken=={} and issues==["WATCHDOG_STATE_CORRUPT"]
        assert (root/"health.json").read_bytes()==bad
    (root/"health.json").write_text("broken")
    save_state(root,state)
    assert load_state(root)==(state,["WATCHDOG_STATE_CORRUPT"])
    assert (root/"health.invalid").read_bytes()==b"{"
    (root/"health.invalid").unlink()
    assert load_state(root)==(state,[])
    assert (root/"health.json").stat().st_mode&0o077==0
key="recon_scan_age_seconds"
for bad in ['0.1','0 0','-1','NaN','²','5'*5000]:
    assert key not in observations([key+' '+bad])
assert key not in observations([key+' 0',key+' 5'])
assert observations(['# HELP only','recon_ignored 1',key+' 240','recon_queue_depth 7'])=={key:240,'recon_queue_depth':7}
state={"current":{key:{"opened":1,"last":1},"QUEUE_STALLED":{"opened":1,"last":1}}}
for code in (key,"QUEUE_STALLED"):
    assert code in check_metrics({},now,state,offline=False)
    assert code in check_metrics({},now,state,offline=True)
    assert code not in check_metrics(dict.fromkeys(LIMITS,0)|{"recon_queue_depth":0},now,state,offline=False)
assert check_metrics({},now,{"current":{"K3S_DOWN":{},"MISSING_queue":{}}},offline=True)==["MISSING_queue"]
print("watchdog state survives partial metrics and API outages. Corruption retained and announced")
print("watchdog valid boundaries, invalid clocks and files, recovery, malformed and duplicate observations OK")

print('watchdog incident/gap/stall checks OK')
PY
systemd-analyze calendar '*-*-* *:00/5:00' >/dev/null

# shellcheck source=ops/backup.sh
source ops/backup.sh
area=$(mktemp -d)
trap 'rm -rf -- "$area"' EXIT
write_marker "$area/recovery-point" 1800000000
[[ $(stat -c %a "$area/recovery-point") == 644 ]]
ln "$area/recovery-point" "$area/previous"
write_marker "$area/recovery-point" 1800000010
[[ $(cat "$area/recovery-point") == 1800000010 && $(cat "$area/previous") == 1800000000 ]]
if write_marker "$area/recovery-point" 'bad' >/dev/null 2>&1; then exit 1; fi
[[ $(cat "$area/recovery-point") == 1800000010 ]]
echo 'watchdog timestamp publication and replacement OK'
