#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "$0")/common.sh"
[[ -s /etc/recon/instance ]] || block 'installed instance required'
instance=$(cat /etc/recon/instance)
if [[ ${1:-} == --resume ]]; then
    [[ $# == 3 && $2 == "$instance" ]] || block '--resume INSTANCE CHANGE'
    require_root
    lock_instance
elif (( $# > 1 )) || [[ $# == 1 && $1 != --check ]]; then
    block 'use --check or --resume INSTANCE CHANGE'
fi
assert_instance "$instance"
if [[ ${1:-} == --resume ]]; then reviewed=$(activation_snapshot); fi
[[ $(timedatectl show -p NTPSynchronized --value) == yes ]] || block 'clock'
[[ $(sql_read 'select instance_id from system_gate') == "$instance" ]] || block 'database instance mismatch'
checks=$(sql_read "$(cat "$RELEASE_ROOT/deploy/backup/assert.sql")")
[[ $checks == $'0\n0\n0\n0\n0\n0' ]] || block 'reconcile pointers, receipts and unknown deliveries'
[[ $(sql_read 'select count(*) from pending_download') == 0 ]] || block 'reconcile incomplete downloads before resuming'
installed=$(cat /etc/recon/installed)
[[ $installed == "$(cat "$RELEASE_ROOT/version")" ]] || block 'release mismatch'
diff -u <(sha256sum "$RELEASE_ROOT"/db/migrations/*.sql | awk '{print $1}') <(sql_read 'select checksum from schema_migration order by version')
[[ $(sql_admin "$(cat "$RELEASE_ROOT/deploy/backup/sequences.sql")") == t ]] || block 'unsafe database sequence'
sql_admin "$(cat "$RELEASE_ROOT/deploy/backup/references.sql")" |
    python3 "$RELEASE_ROOT/ops/point.py" refs /srv/recon
sql_admin "SELECT binding FROM ($(cat "$RELEASE_ROOT/db/report-bindings.sql")) AS expected" |
    python3 -B "$RELEASE_ROOT/ops/point.py" bindings /srv/recon
echo "kernel_started=$(TZ=UTC uptime -s) UTC checked=$(date -u +%FT%TZ) current_boot=$(cat /proc/sys/kernel/random/boot_id)"
sql_read "select boot_id,frozen,version from system_gate; select state,count(*) from outbox group by state; select count(*) from attempt where state='RUNNING' and lease_until<clock_timestamp()"
if [[ ${1:-} == --resume ]]; then
    require_change "$3" "$instance" resume "$installed"
    [[ $(cat /etc/recon/output-owner) == "$instance" ]] || block 'unknown writer'
    # A restart fences the previous boot even if frozen=false. An explicit
    # administrative freeze, including a fresh install, requires activation.
    [[ $(sql_read "select frozen from system_gate") == f ]] || block 'frozen before recovery; review cutover'
    "$RELEASE_ROOT/ops/verify.sh"
    kn rollout status deployment/worker --timeout=90s
    kn rollout status deployment/dispatch --timeout=90s
    python3 "$RELEASE_ROOT/ops/runtime.py" active
    current=$(cat /proc/sys/kernel/random/boot_id)
    if [[ $(sql_read "select boot_id from system_gate") != "$current" ]]; then
        require_change "$3" "$instance" resume "$installed"
        [[ $(cat /etc/recon/output-owner) == "$instance" ]] || block 'output ownership changed'
        open_gate "$instance" "$reviewed" "$3" resume
    fi
    [[ $(sql_read "select not frozen and boot_id='$current' from system_gate") == t ]] || block 'resume incomplete'
    echo "resumed=$(date -u +%FT%TZ)"
else
    echo 'read-only check complete. Resume requires confirmed writer, change and boot review.'
fi
