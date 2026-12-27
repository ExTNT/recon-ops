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
print('watchdog incident/gap/stall checks OK')
PY
systemd-analyze calendar '*-*-* *:00/5:00' >/dev/null
