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
lock_instance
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
