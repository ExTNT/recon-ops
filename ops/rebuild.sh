#!/usr/bin/env bash
# Bind an independently reviewed application transfer to a fresh installation.
# No activation, bootstrap, old cluster adoption or credential import.
set -euo pipefail
# shellcheck source=ops/lifecycle.sh
source "$(dirname "$0")/lifecycle.sh"
# shellcheck source=ops/backup.sh
source "$(dirname "$0")/backup.sh"
[[ $# == 3 && ${1:-} == --apply ]] || block 'read runbooks/recovery.md, then --apply NEW_INSTANCE CHANGE'
instance=$2 change=$3
assert_instance "$instance"
lock_instance rebuild
version=$(cat "$RELEASE_ROOT/version")
profile=$(cat /etc/recon/profile)
release_id "$version"
[[ $(realpath -e /srv/recon/current) == "$RELEASE_ROOT" && $(cat /etc/recon/installed) == "$version" ]] ||
    block 'use the installed release'
[[ $(timedatectl show -p NTPSynchronized --value) == yes ]] || block 'clock'
[[ ! -e /etc/recon/output-owner && ! -L /etc/recon/output-owner && $(sql_read 'select frozen from system_gate') == t ]] ||
    block 'requires a frozen target without output rights'
require_change "$change" "$instance" rebuild "$version"
python3 -B "$RELEASE_ROOT/ops/release.py" verify "$RELEASE_ROOT" "$version"
journal_open "$change"
marker=/etc/recon/rebuilding
media=/srv/recon-drill
[[ $(realpath -e "$media") == "$media" && $(findmnt --mountpoint "$media" -nro FSROOT) == / &&
   $(findmnt --mountpoint "$media" -nro OPTIONS) == ro,* && ! -L $media/.recon-instance &&
   $(cat "$media/.recon-instance") == "$instance" ]] || block 'mount the new instance transfer read-only'
while read -r _ volume _; do
    [[ $(stat -c %d "$media") != "$(stat -c %d "$volume")" ]] || block 'transfer must be separate'
done <"$RELEASE_ROOT/deploy/storage/volumes.tsv"
[[ $(kn get cronjob scan -o jsonpath='{.spec.suspend}') == true &&
   $(kn get deploy worker dispatch -o jsonpath='{.items[*].spec.replicas}') == '0 0' ]] ||
    block 'worker, dispatch and scanner must be stopped'
if [[ ! -e $marker && ! -L $marker ]]; then
    [[ ! -e $journal/complete ]] || block 'replacement already completed'
    python3 "$RELEASE_ROOT/ops/runtime.py" frozen
    "$RELEASE_ROOT/ops/check-backup.sh" "$instance"
    python3 -B "$RELEASE_ROOT/ops/rebuild.py" check "$instance" "$change"
    record_stage EMPTY_TARGET "$instance"
    printf '%s\n' "$change" >"$marker"
    sync -f /etc/recon
fi
[[ -f $marker && ! -L $marker && $(cat "$marker") == "$change" ]] || block 'different unfinished replacement'
kn scale deployment api portal --replicas=0
for ((i=0;i<80;i++)); do
    [[ -z $(kn get pod -l 'app in (api,portal,worker,scan,dispatch)' --field-selector=status.phase!=Succeeded,status.phase!=Failed -o name) ]] && break
    sleep 2
done
(( i < 80 )) || block 'application clients still present'
inactive=$(kn get jobs -o jsonpath='{.items[*].status.active}')
[[ -z $inactive || $inactive =~ ^[0[:space:]]+$ ]] || block 'running job'
[[ $(sql_admin "select count(*) from pg_stat_activity where datname='recon' and pid<>pg_backend_pid() and backend_type='client backend'") == 0 ]] ||
    block 'database client remains'
record_stage CLIENTS_STOPPED "$instance"
cmp "$journal/approval" "/etc/recon/changes/$change.json"
python3 -B "$RELEASE_ROOT/ops/rebuild.py" stage "$instance" "$change"
assert_instance "$instance"
record_stage BOUND_FROZEN "$instance"
"$RELEASE_ROOT/ops/recover-boot.sh" --check
book "$journal/rebuilt"
# Keep the public API down until the complete replacement has its own full
# backup. No pre-transfer point is sufficient for subsequent activation.
require_change "$change" "$instance" rebuild "$version"
backup_point "$instance" full
"$RELEASE_ROOT/ops/check-backup.sh" "$instance"
cp /mnt/recon-backup/latest "$journal/first-replacement-point"
record_stage FULL_BACKUP "$(cat "$journal/first-replacement-point")"
kn scale deployment api portal --replicas=1
wait_ready "$instance"
"$RELEASE_ROOT/ops/recover-boot.sh" --check
book "$journal/after"
cmp "$journal/rebuilt" "$journal/after" || block 'book changed while frozen'
require_change "$change" "$instance" rebuild "$version"
[[ ! -e /etc/recon/output-owner && ! -L /etc/recon/output-owner &&
   $(sql_read 'select frozen,reason from system_gate') == 't|REBUILT' ]] || block 'replacement gate changed'
record_stage READY_FROZEN "$instance"
touch "$journal/complete"
sync -f "$journal"
unlink "$marker"
sync -f /etc/recon
echo 'Replacement verified and frozen. Separate output ownership, review and activation required.'
