#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "$0")/common.sh"
instance=${RECON_ISOLATED_INSTANCE:-}
scope=${RECON_QUALIFY_SCOPE:-}
change=${RECON_QUALIFY_CHANGE:-}
[[ -n $instance && -n $scope && -n $change && -n ${RECON_QUALIFY_DAYS:-} ]] || block 'A20 needs isolated VM, RECON_ISOLATED_INSTANCE, RECON_QUALIFY_SCOPE, RECON_QUALIFY_CHANGE and five unused RECON_QUALIFY_DAYS'
instance_id "$scope"
assert_instance "$instance"
[[ $(cat /etc/recon/environment) == isolated ]] || block 'not isolated'
require_change "$change" "$instance" qualify "$(cat /etc/recon/installed)"
# Keep the scheduled backup path live during the long qualification. Block
# upgrades and other qualification runs, including invocations with other IDs.
exec 9>/run/recon-ops.lock
flock -n -s 9 || block 'maintenance active'
exec 8>/run/recon-qualify.lock
flock -n 8 || block 'another qualification active'
[[ $(realpath -e /srv/recon/current) == "$RELEASE_ROOT" && $(cat /etc/recon/installed) == "$(cat "$RELEASE_ROOT/version")" ]] || block 'release changed'
require_change "$change" "$instance" qualify "$(cat /etc/recon/installed)"
[[ $(timedatectl show -p NTPSynchronized --value) == yes ]] || block 'clock'
[[ $(sql_read "select not frozen and boot_id='$(cat /proc/sys/kernel/random/boot_id)' from system_gate") == t ]] || block 'inactive writer'
[[ $(sql_admin "select count(*) from scope where mode<>'TEST' or id<>'$scope' or not enabled") == 0 &&
   $(sql_admin "select count(*) from scope where id='$scope' and mode='TEST'") == 1 &&
   $(sql_admin "select count(*) from role_grant where role='RECIPIENT'") == 0 ]] || block 'one enabled TEST scope with dispatch disabled required'
[[ $(kn get cronjob scan -o jsonpath='{.spec.suspend}') == false && $(kn get deploy worker -o jsonpath='{.status.readyReplicas}') == 1 ]] || block 'scheduler or worker unavailable'
[[ $(sql_read "select count(*) from batch where state in ('QUEUED','RUNNING')") == 0 ]] || block 'queue not idle'
out=/var/lib/recon/qualify/"$change"
install -d -m 0700 /var/lib/recon/qualify
mkdir "$out"
"$RELEASE_ROOT/ops/preflight.sh" >"$out/host" || :
python3 "$RELEASE_ROOT/ops/qualify.py" "$scope" "$RECON_QUALIFY_DAYS" "$out" /srv/recon/current/recon-load
python3 -B "$RELEASE_ROOT/ops/qualification_review.py" "$out" "$RELEASE_ROOT"
