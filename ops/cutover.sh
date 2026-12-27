#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=ops/lifecycle.sh
source "$(dirname "$0")/lifecycle.sh"
action=${1:-preflight}
if [[ $action == preflight ]]; then
    [[ -n ${RECON_ISOLATED_INSTANCE:-} ]] || block 'A25 requires isolated deployment; set RECON_ISOLATED_INSTANCE'
    assert_instance "$RECON_ISOLATED_INSTANCE"
    [[ $(cat /etc/recon/environment) == isolated ]] || block 'isolation required'
    kn get jobs,pods,cronjobs
    sql_read "select frozen,version from system_gate;select state,count(*) from outbox group by state;select count(*) from receipt"
    "$RELEASE_ROOT/ops/check-backup.sh" "$RECON_ISOLATED_INSTANCE"
    block 'read-only preflight done; obtain approval and invoke --drill INSTANCE CHANGE'
fi
[[ $# == 3 && $action =~ ^--(freeze|activate|drill)$ ]] || block 'expected --freeze|--activate|--drill INSTANCE CHANGE'
instance=$2 change=$3
assert_instance "$instance"
lock_instance
require_change "$change" "$instance" "${action#--}" "$(cat /etc/recon/installed)"
journal_open "$change"
require_change --begin "$change" "$instance" "${action#--}" "$(cat /etc/recon/installed)"
case $action in
    --freeze) drain "$instance";;
    --activate)
        reviewed=$(activation_snapshot)
        verified_point=$(cat /mnt/recon-backup/latest)
        "$RELEASE_ROOT/ops/check-backup.sh" "$instance"
        formal=$(sql_admin "select id from scope where mode='PRODUCTION' and enabled order by id")
        if [[ -n $formal ]]; then
            while read -r scope; do
                RECON_SHADOW_INSTANCE="$instance" RECON_SHADOW_TARGET="$scope" "$RELEASE_ROOT/ops/shadow.sh" activate
            done <<<"$formal"
        fi
        resume_writer "$instance" "$reviewed" "$verified_point";;
    --drill)
        [[ $(cat /etc/recon/environment) == isolated && $(sql_admin "select count(*) from scope where mode<>'TEST'") == 0 ]] || block 'test-only deployment required'
        verified_point=$(cat /mnt/recon-backup/latest)
        "$RELEASE_ROOT/ops/check-backup.sh" "$instance"
        drain "$instance"
        reviewed=$(activation_snapshot)
        resume_writer "$instance" "$reviewed" "$verified_point"
        echo 'isolated drain and resume complete. V06 requires review of per-delivery inventory.';;
esac
