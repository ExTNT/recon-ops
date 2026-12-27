#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "$0")/common.sh"
[[ -s /etc/recon/instance ]] || block 'installed instance required'
instance=$(cat /etc/recon/instance)
assert_instance "$instance"
[[ $(timedatectl show -p NTPSynchronized --value) == yes ]] || block 'clock'
[[ $(sql_read 'select instance_id from system_gate') == "$instance" ]] || block 'database instance mismatch'
checks=$(sql_read "$(cat "$RELEASE_ROOT/deploy/backup/assert.sql")")
[[ $checks == $'0\n0\n0\n0\n0\n0' ]] || block 'reconcile pointers, receipts and unknown deliveries'
installed=$(cat /etc/recon/installed)
[[ $installed == "$(cat "$RELEASE_ROOT/version")" ]] || block 'release mismatch'
diff -u <(sha256sum "$RELEASE_ROOT"/db/migrations/*.sql | awk '{print $1}') <(sql_read 'select checksum from schema_migration order by version')
sql_admin "select 'archive',archive_key,digest from input_manifest where state='VALIDATED' union all select 'reports',artifact,digest from candidate" |
    python3 "$RELEASE_ROOT/ops/point.py" refs /srv/recon
echo "host_available=$(uptime -s) checked=$(date -u +%FT%TZ) current_boot=$(cat /proc/sys/kernel/random/boot_id)"
sql_read "select boot_id,frozen,version from system_gate; select state,count(*) from outbox group by state; select count(*) from attempt where state='RUNNING' and lease_until<clock_timestamp()"
if [[ ${1:-} == --resume ]]; then
    [[ $# == 3 && $2 == "$instance" ]] || block '--resume INSTANCE CHANGE'
    require_change "$3" "$instance" resume "$installed"
    lock_instance
    [[ $(cat /etc/recon/output-owner) == "$instance" ]] || block 'unknown writer'
    "$RELEASE_ROOT/ops/verify.sh"
    if [[ $(sql_read "select not frozen and boot_id='$(cat /proc/sys/kernel/random/boot_id)' from system_gate") != t ]]; then maintenance "$instance" open; fi
    kn scale deployment worker dispatch --replicas=1
    kn patch cronjob scan --type=merge -p '{"spec":{"suspend":false}}'
    echo "resumed=$(date -u +%FT%TZ)"
else
    echo 'read-only check complete. Resume requires confirmed writer, change and boot review.'
fi
