#!/usr/bin/env bash
# Sourced after guest.sh checked the disposable virtual machine and instance.
# shellcheck shell=bash
# shellcheck source=/dev/null
source /srv/recon/current/ops/common.sh
id=$1 version=$2 stage=$3
[[ $(hostname) == recon-check && $(systemd-detect-virt) == qemu &&
   $(cat /etc/recon/environment) == isolated && $(cat /var/lib/recon-lab-id) == "$id" &&
   $(cat /etc/recon/installed) == "$version" && $(cat /etc/recon/output-owner) == "$id" &&
   $(sql_admin "select id,mode from scope") == 'TEST01|TEST' &&
   $(sql_read "select count(*) from receipt") == 2 && $(sql_read 'select frozen from system_gate') == f ]]
if [[ $stage == revoked ]]; then
    secrets=$(kn get secret -o name)
    [[ $secrets != *"/maintenance-"* &&
       $(sql_admin "select count(*) from session where username='qa_newhire' and not revoked") == 0 &&
       $(sql_admin "select count(*) from role_grant where username='qa_newhire'") == 0 &&
       $(sql_admin "select count(distinct action) from audit_event where action in ('ENROLL','ROTATE')
            and detail->>'username'='qa_newhire'") == 2 ]]
    echo 'Two account audit actions, no temporary secrets, live sessions or grants, two receipts'
    exit
fi
[[ $# == 5 && $5 =~ ^age1[a-z0-9]{58}$ && ( $stage == enroll || $stage == rotate ) ]]
change=QA_${stage^^}
pub=$5
out=$(mktemp -d /run/recon-lab-identity.XXXXXXXX)
trap 'rm -rf -- "$out"' EXIT
python3 - "$id" "$version" "$change" "$stage" <<'PY'
import datetime as dt
import json
from pathlib import Path
import sys
instance,version,change,action=sys.argv[1:]
now=dt.datetime.now(dt.timezone.utc)
data=dict(instance=instance,from_version=version,to_version=version,actions=[action],
          change=change,approved=True,test_only=True,reason='QA TEST account in disposable VM',
          operator='QA_OPERATOR',reviewer='QA_REVIEWER',backup=Path('/mnt/recon-backup/latest').read_text().strip(),
          starts=(now-dt.timedelta(seconds=10)).isoformat(),expires=(now+dt.timedelta(hours=1)).isoformat())
with (Path('/etc/recon/changes')/(change+'.json')).open('x') as f:
    json.dump(data,f)
PY
# Standard output contains only the encrypted envelope and is captured off the console.
if [[ $stage == enroll ]];then
    [[ $(sql_admin "select count(*) from principal where username='qa_newhire'") == 0 ]]
    printf '{"scope_id":"TEST01","mode":"TEST","users":[{"username":"qa_newhire","person":"qa_person","roles":[],"age_recipient":"%s"}]}\n' "$pub" >"$out/roster"
    python3 "$RELEASE_ROOT/ops/issue-accounts.py" --enroll "$id" --roster "$out/roster" --output "$out/issued" >&2
    change_when_free "$RELEASE_ROOT/ops/enroll.sh" --apply "$id" "$out/issued/enroll.json" "$change" >&2
    cat "$out/issued/qa_newhire.age"
else
    [[ $(sql_admin "select count(*) from session where username='qa_newhire' and not revoked") == 1 ]]
    python3 -c 'import secrets,sys;sys.stdout.write(secrets.token_urlsafe(28))' >"$out/password"
    change_when_free "$RELEASE_ROOT/ops/rotate.sh" --apply "$id" qa_newhire "$out/password" "$change" >&2
    age -r "$pub" "$out/password"
fi
