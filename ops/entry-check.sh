#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "$0")/common.sh"
[[ -n ${RECON_ISOLATED_INSTANCE:-} ]] || block 'A18 requires RECON_ISOLATED_INSTANCE and isolated TLS entry'
assert_instance "$RECON_ISOLATED_INSTANCE"
[[ $(cat /etc/recon/environment) == isolated ]] || block 'not an isolated instance'
"$RELEASE_ROOT/ops/verify.sh"
