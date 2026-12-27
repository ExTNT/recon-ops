#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "$0")/common.sh"
[[ -n ${RECON_SHADOW_DIR:-} && -n ${RECON_SHADOW_INSTANCE:-} && -n ${RECON_SHADOW_TARGET:-} ]] || block 'A24 requires RECON_SHADOW_DIR, RECON_SHADOW_INSTANCE, RECON_SHADOW_TARGET and external approvals'
instance_id "$RECON_SHADOW_TARGET"
assert_instance "$RECON_SHADOW_INSTANCE"
dir=$RECON_SHADOW_DIR/$RECON_SHADOW_TARGET
[[ $(realpath -e "$dir") == "$dir" && -r $dir/baseline.sig ]] || block 'signed baseline required'
mode=${1:-first}
[[ $mode == first || $mode == prepare || $mode == five || $mode == activate ]] || block 'expected first|prepare|five|activate'
scope=$(python3 "$RELEASE_ROOT/ops/shadow.py" scope "$dir")
instance_id "$scope"
digest=$(sha256sum /srv/recon/current/recon | awk '{print $1}')
kn exec -i db-0 -- psql -XAtq -U postgres -d recon -v ON_ERROR_STOP=1 \
    -v shadow_scope="$scope" -v target_scope="$RECON_SHADOW_TARGET" -f - <"$RELEASE_ROOT/db/shadow.sql" |
    python3 "$RELEASE_ROOT/ops/shadow.py" "$dir" "$mode" "$RECON_SHADOW_INSTANCE" "$(cat /etc/recon/installed)" "$digest" "$scope"
