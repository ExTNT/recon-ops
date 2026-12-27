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
boot={}
assert list(events(boot,100,[],boot_id='first'))==[]
assert list(events(boot,110,[],boot_id='second'))==[dict(event='GAP',reason='BOOT',start=100,time=110)]
assert list(events(boot,115,[],boot_id='second'))==[]
assert list(events(boot,450,[],boot_id='third'))==[dict(event='GAP',reason='BOOT',start=115,time=450)]
assert list(events(boot,601,[],boot_id='third'))==[dict(event='GAP',reason='DELAY',start=450,time=601)]
assert list(events(boot,570,[],boot_id='third'))==[dict(event='GAP',reason='CLOCK',start=601,time=570)]
print('watchdog incident/gap/stall checks OK')
PY
systemd-analyze calendar '*-*-* *:00/5:00' >/dev/null
