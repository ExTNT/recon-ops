#!/usr/bin/env bash
# Recover one signed, independently reconciled UNKNOWN item. Never send or acknowledge.
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

# Verify and parse the same bytes. The production entry point pins the trusted reviewer key.
verified_outbox_fields() {
    python3 - "$RELEASE_ROOT/ops" "$@" <<'PY'
import datetime as dt
import json
from pathlib import Path
import re
import subprocess
import sys

modules,record,key,instance,scope,outbox,report,recipient,tries,change,release=sys.argv[1:]
sys.path.insert(0,modules)
from change import validate

def deny(message):
    raise SystemExit('BLOCKED '+message)

def unique(items):
    obj=dict(items)
    if len(obj)!=len(items): deny('duplicate approval fields')
    return obj

raw=Path(record).read_bytes()
if len(raw)>65536: deny('oversized approval')
signature=subprocess.run(['openssl','dgst','-sha256','-verify',key,'-signature',record+'.sig'],
                         input=raw,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
if signature.returncode: deny('incident signature')
try:
    x=json.loads(raw,object_pairs_hook=unique)
    validate(x,instance,'review-outbox',release,dt.datetime.now(dt.timezone.utc))
except (ValueError,TypeError,AttributeError):
    deny('invalid approval or expired window')
if (x.get('change'),x.get('scope_id'),x.get('recipient'))!=(change,scope,recipient):
    deny('wrong incident')
for name,value in [('outbox_id',outbox),('report_id',report),('tries',tries)]:
    if type(x.get(name)) is not int or str(x[name])!=value: deny('wrong '+name)
if x.get('decision') not in ('NO_DELIVERY','ALREADY_AVAILABLE'):
    deny('unsupported decision')
for name in ['evidence','operator','reviewer']:
    if not isinstance(x.get(name),str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_./-]{0,127}',x[name]):
        deny('invalid '+name)
print(x['decision'],x['evidence'],x['operator'],x['reviewer'])
PY
}

if [[ ${BASH_SOURCE[0]} != "$0" ]]; then return 0; fi
[[ $# == 8 && $1 == --apply ]] || block 'read runbooks/failures.md then --apply INSTANCE SCOPE OUTBOX_ID REPORT_ID RECIPIENT TRIES CHANGE'
id=$2 scope=$3 outbox=$4 report=$5 recipient=$6 tries=$7 change=$8
instance_id "$id"
instance_id "$scope"
instance_id "$recipient"
instance_id "$change"
[[ $outbox =~ ^[1-9][0-9]*$ && $report =~ ^[1-9][0-9]*$ && $tries =~ ^(0|[1-9][0-9]*)$ ]] || block 'invalid object or tries'
require_root
lock_instance
assert_instance "$id"
release=$(cat /etc/recon/installed)
record="/etc/recon/changes/$change.json"
require_change "$change" "$id" review-outbox "$release"
[[ $(sql_read 'select frozen from system_gate') == t ]] || block 'freeze and drain instance first'
[[ $(kn get cronjob scan -o jsonpath='{.spec.suspend}') == true ]] || block 'suspend scan first'
active=$(kn get pods -l 'app in (worker,dispatch,scan)' --field-selector=status.phase!=Succeeded,status.phase!=Failed -o name)
[[ -z $active && $(sql_read "select count(*) from attempt where state='RUNNING' and lease_until>clock_timestamp()") == 0 ]] || block 'jobs or live leases remain'
fields=$(verified_outbox_fields "$record" /etc/recon/incident-review.pub "$id" "$scope" "$outbox" "$report" "$recipient" "$tries" "$change" "$release")
read -r decision evidence operator reviewer <<<"$fields"
kn exec -i db-0 -- psql -XAtq -d recon -U recon_owner -v ON_ERROR_STOP=1 \
    -v instance="$id" -v scope="$scope" -v outbox_id="$outbox" -v report_id="$report" \
    -v recipient="$recipient" -v tries="$tries" -v change="$change" -v decision="$decision" \
    -v evidence="$evidence" -v operator="$operator" -v reviewer="$reviewer" \
    <"$RELEASE_ROOT/deploy/backup/review-outbox.sql"
echo 'One UNKNOWN item reviewed. Instance and day remain frozen. Review the audit before any further action.'
