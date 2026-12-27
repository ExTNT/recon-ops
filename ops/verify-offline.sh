#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "$0")/common.sh"
[[ ${1:-} == compact || ${1:-} == standard ]] || block 'profile'
[[ -n ${RECON_ISOLATED_INSTANCE:-} && -n ${OFFLINE_PACKAGE:-} && -f $OFFLINE_PACKAGE/version ]] || block 'A18 needs OFFLINE_PACKAGE and RECON_ISOLATED_INSTANCE'
assert_instance "$RECON_ISOLATED_INSTANCE"
[[ $(cat /etc/recon/environment) == isolated && $(cat /etc/recon/profile) == "$1" ]] || block 'wrong isolated profile'
version=$(cat "$OFFLINE_PACKAGE/version")
python3 "$RELEASE_ROOT/ops/release.py" verify "$OFFLINE_PACKAGE" "$version"
[[ $(cat /etc/recon/installed) == "$version" ]] || block 'unexpected runtime version'
cmp "$OFFLINE_PACKAGE/CHECKSUMS" /srv/recon/current/CHECKSUMS || block 'release collision'
systemctl is-active --quiet recon-logrotate.timer || block 'entry log rotation timer inactive'
cmp "$RELEASE_ROOT/deploy/nginx/logrotate" /etc/logrotate.d/recon-nginx
python3 "$RELEASE_ROOT/ops/runtime.py" observe
kc get nodes
kn get pods,pvc,svc,networkpolicy,cronjob
"$RELEASE_ROOT/ops/verify.sh"
"/srv/recon/current/ops/recover-boot.sh" --check
echo 'Read-only inventory verified. Cold install, end-to-end, reboot and reinstall evidence still required.'
