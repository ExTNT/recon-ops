#!/usr/bin/env bash
# Resolve a stopped TEST or approved production stream. Never issue a receipt.
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "$0")/common.sh"
if [[ $# == 2 && $1 == --list ]]; then
    assert_instance "$2" primary
    sql_read "select scope_id,business_date,report_id,delivery_id,start_event_id,outcome,opened_at
              from pending_download order by opened_at,start_event_id"
    exit
fi
[[ $# == 5 && $1 == --apply ]] || block '--list INSTANCE | --apply INSTANCE SCOPE START_EVENT CHANGE'
id=$2 scope=$3 start=$4 change=$5
instance_id "$id"
instance_id "$scope"
instance_id "$change"
[[ $start =~ ^[1-9][0-9]{0,18}$ ]] || block 'invalid start event'
require_root
lock_instance
assert_instance "$id" primary
version=$(cat /etc/recon/installed)
[[ $(realpath -e /srv/recon/current) == "$RELEASE_ROOT" && $version == "$(cat "$RELEASE_ROOT/version")" ]] || block 'use installed release'
[[ $(sql_read 'select frozen from system_gate') == t ]] || block 'freeze instance before review'
[[ $(kn get cronjob scan -o jsonpath='{.spec.suspend}') == true ]] || block 'suspend scan first'
active=$(kn get pods -l 'app in (worker,dispatch,scan)' --field-selector=status.phase!=Succeeded,status.phase!=Failed -o name)
[[ -z $active ]] || block 'jobs remain'
# A process ending its response can still write its completion record after
# the freeze. Never adjudicate a live response based on clock age alone.
live=$(sql_admin "select count(*) from download_attempt where start_event_id=$start
                 and outcome='IN_PROGRESS' and boot_id='$(cat /proc/sys/kernel/random/boot_id)' and review_event_id is null")
if [[ $live != 0 ]]; then
    [[ $(kn get deploy api -o jsonpath='{.spec.replicas}') == 0 ]] || block 'same boot. isolate API under maintenance approval first'
    pods=$(kn get pods -l app=api --field-selector=status.phase!=Succeeded,status.phase!=Failed -o name)
    [[ -z $pods ]] || block 'API may still be writing'
fi
fields=$(python3 -IB - "$RELEASE_ROOT/ops" "$id" "$scope" "$start" "$change" "$version" <<'PY'
import datetime as dt
from pathlib import Path
import sys
_,lib,instance,scope,start,ticket,version=sys.argv
sys.path.insert(0,lib)
import change
x=change.main(Path('/etc/recon/changes')/(ticket+'.json'),instance,'review-download',version)
if x['scope_id']!=scope or str(x['start_event_id'])!=start:
    raise SystemExit('BLOCKED download review identity')
expires=int(dt.datetime.fromisoformat(x['expires']).timestamp())
print(x['report_id'],x['delivery_id'],x['recipient'],x['report_digest'],x['outcome'],x['decision'],
      x['evidence_sha256'],x['_verified_sha256'],x['operator'],x['reviewer'],expires,
      'true' if x.get('test_only') else 'false',sep='|')
PY
)
IFS='|' read -r report delivery recipient digest outcome decision evidence approval operator reviewer expires test_only <<<"$fields"
kn exec -i db-0 -- psql -XAtq -d recon -U recon_owner -v ON_ERROR_STOP=1 \
    -v instance="$id" -v scope="$scope" -v start="$start" -v change="$change" -v report="$report" \
    -v delivery="$delivery" -v recipient="$recipient" -v digest="$digest" -v outcome="$outcome" \
    -v decision="$decision" -v evidence="$evidence" -v approval="$approval" -v operator="$operator" \
    -v reviewer="$reviewer" -v expires="$expires" -v test_only="$test_only" \
    <"$RELEASE_ROOT/deploy/backup/review-download.sql"
echo 'One incomplete download reviewed. No receipt created. Writer remains frozen.'
