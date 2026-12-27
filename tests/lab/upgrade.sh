#!/usr/bin/env bash
# Sourced only by guest.sh after its checks of QEMU, instance and synthetic roles.
# shellcheck shell=bash
# shellcheck source=/dev/null
source /srv/recon/current/ops/common.sh
id=$1 version=$2 stage=$3
[[ $stage == change && $# == 7 && $(hostname) == recon-check && $(systemd-detect-virt) == qemu &&
   $(cat /etc/recon/environment) == isolated && $(cat /var/lib/recon-lab-id) == "$id" &&
   $(cat /etc/recon/installed) == "$version" && $(cat /etc/recon/output-owner) == "$id" ]]
operation=$5 target=$6 change=$7
case "$operation-$change" in
    upgrade-QA_FORWARD|activate-QA_MIGRATED|upgrade-QA_UPGRADE|upgrade-QA_REAPPLY|rollback-QA_ROLLBACK|activate-QA_OPEN_NEXT|activate-QA_BACK|activate-QA_RETURN|drill-QA_CUTOVER) ;;
    *) exit 3 ;;
esac
release_id "$target"
base=/root/lab-input/prior-inventory
if [[ $change == QA_UPGRADE || $change == QA_FORWARD ]]; then
    [[ ! -e $base && ! -e $base.count ]]
    sql_read 'select count(*) from schema_migration' >"$base.count"
fi
count=$(cat "$base.count")
[[ $count =~ ^[1-9][0-9]*$ ]]
snapshot(){
    {
        sql_admin "select system_identifier from pg_control_system();
            select id,mode,enabled,version,rule_id from scope order by id;
            select id,scope_id,config from rule_version order by id;
            select username,person,enabled,hash from principal order by username;
            select * from role_grant order by username,scope_id,role;
            select scope_id,watermark from scan_cursor order by scope_id;
            select id,scope_id,business_date,state,digest,archive_key from input_manifest order by id;
            select * from approval order by id;
            select id,scope_id,business_date,state,assignee,submitter,version,handled_revision from recon_case order by id;
            select id,case_id,actor,action,reason,version,created_at from case_event order by id;
            select id,attempt_id,artifact,digest,content_digest from candidate order by id;
            select id,report_id,recipient,state from delivery order by id;
            select * from receipt order by id;
            select version,checksum from schema_migration order by version limit $count"
        sql_admin "$(cat "$RELEASE_ROOT/deploy/backup/book.sql")"
        kn get pvc -o jsonpath='{.items[*].metadata.uid}'
        kn get secret application migration database -o jsonpath='{.items[*].metadata.uid}'
        sha256sum /etc/recon/{instance,volumes,profile,ca.crt,portal.crt,portal.key,credentials/*}
    } | sha256sum
}
if [[ $change == QA_UPGRADE || $change == QA_FORWARD ]]; then
    [[ ! -e $base && $(lsblk -nro TYPE /dev/disk/by-label/RECON_NEXT) == rom ]]
    install -d -m0700 /media/recon-next
    mount -t iso9660 -o ro,nodev,nosuid /dev/disk/by-label/RECON_NEXT /media/recon-next
    snapshot >"$base"
fi
snapshot | cmp - "$base"
if [[ $operation == activate ]]; then
    [[ $target == "$version" && $(sql_read 'select frozen from system_gate') == t ]]
else
    [[ $(sql_read "select frozen from system_gate") == f &&
       $(kn get cronjob scan -o jsonpath='{.spec.suspend}') == false ]]
fi
if [[ $operation == upgrade ]];then
    input=/media/recon-next/recon-ops-$target-linux-amd64
elif [[ $operation == rollback ]];then
    input=/srv/recon/releases/$target
fi
# Wait for the scheduled post-switch copy, or create a matching point explicitly.
systemctl start recon-backup.service
"$RELEASE_ROOT/ops/check-backup.sh" "$id"
python3 - "$id" "$version" "$target" "$operation" "$change" <<'PY'
from pathlib import Path
import datetime as dt
import json
import sys
now=dt.datetime.now(dt.timezone.utc)
instance,version,target,action,change=sys.argv[1:]
record=dict(instance=instance,from_version=version,to_version=target,change=change,actions=[action],
            test_only=True,approved=True,backup=Path('/mnt/recon-backup/latest').read_text().strip(),
            operator='QA_SYNTHETIC_OPERATOR',reviewer='QA_SYNTHETIC_REVIEW',
            reason='Isolated release test only. No real signature or production authority.',
            starts=(now-dt.timedelta(seconds=5)).isoformat(),expires=(now+dt.timedelta(hours=1)).isoformat())
with Path('/etc/recon/changes',change+'.json').open('x') as f:
    json.dump(record,f)
PY
journal=/var/lib/recon/changes/$change
date -u
if [[ $operation == upgrade || $operation == rollback ]]; then
    [[ $target != "$version" && $(cat "$input/version") == "$target" ]]
    change_when_free "$RELEASE_ROOT/ops/$operation.sh" --apply "$id" "$input" "$change"
    [[ -f $journal/complete && $(cat /etc/recon/installed) == "$target" &&
       $(sql_read 'select frozen from system_gate') == t &&
       $(kn get cronjob scan -o jsonpath='{.spec.suspend}') == true ]]
    cmp "$journal/before" "$journal/after"
    sql_read 'select checksum from schema_migration order by version' | cmp "$journal/target-schema" -
    if [[ $change == QA_FORWARD ]]; then
        new_count=$(wc -l <"$journal/target-schema")
        [[ $new_count -gt $count && $new_count -ge 15 && $(wc -l <"$journal/existing-schema") == "$count" ]]
        head -n "$count" "$journal/target-schema" | cmp "$journal/existing-schema" -
        [[ $(sql_admin "select count(*) from principal where provision_mode is distinct from 'TEST'") == 0 &&
           $(sql_admin "select count(*) from day_control d left join checked_day_cases c using(scope_id,business_date)
               where d.published_cases<>coalesce(c.published_cases,0) or d.closed_cases<>coalesce(c.closed_cases,0)") == 0 &&
           $(sql_admin "select count(*) from attempt a left join checked_attempt_cases c on a.id=c.attempt_id
               where a.new_cases<>coalesce(c.new_cases,0)") == 0 &&
           $(sql_read 'select count(*) from active_evidence_hold') == 0 ]]
        if (( count < 18 && new_count >= 18 )); then
            [[ $(sql_admin "select count(*) from case_event where action='ASSIGN' and
                num_nonnulls(report_id,revision,row_version,previous_state,result_state,previous_assignee,
                             assignee,previous_submitter,submitter)=0") == 1 &&
               $(sql_admin "select count(*) from case_work where state='DISAPPEARED' and assignee is not null") == 1 &&
               $(sql_admin "$(cat "$input/deploy/backup/relationships.sql")") == t ]]
        fi
        echo "Verified migration prefix $count through $new_count and backfilled history"
    else
        cmp "$journal/existing-schema" "$journal/target-schema"
        echo "Verified unchanged migration ledger $(wc -l <"$journal/target-schema")"
    fi
else
    [[ $target == "$version" ]]
    change_when_free "$RELEASE_ROOT/ops/cutover.sh" "--$operation" "$id" "$change"
    [[ $(sql_read 'select frozen from system_gate') == f &&
       $(kn get cronjob scan -o jsonpath='{.spec.suspend}') == false ]]
    approved_backup "$change"
    if [[ $operation == drill ]]; then cmp "$journal/before" "$journal/after";fi
fi
cat "$journal/stages"
snapshot | cmp - "$base"
[[ $(cat /etc/recon/output-owner) == "$id" && $(sql_read "select count(*) from receipt") == 2 ]]
echo "PASS $change $version to $target. Ledger, delivery, identities and credentials unchanged. $(cut -d' ' -f1 "$base")"
date -u
