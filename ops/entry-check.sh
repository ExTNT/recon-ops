#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "$0")/common.sh"
[[ -n ${RECON_ISOLATED_INSTANCE:-} ]] || block 'A18 requires RECON_ISOLATED_INSTANCE and isolated TLS entry'
assert_instance "$RECON_ISOLATED_INSTANCE"
[[ $(cat /etc/recon/environment) == isolated ]] || block 'not an isolated instance'
"$RELEASE_ROOT/ops/verify.sh"
# Test the actual Tomcat container. Resolve the destination first so that a DNS
# failure cannot masquerade as successful network isolation.
kn exec -i deployment/portal -- /bin/bash -se <<'PROBE'
    command -v timeout >/dev/null
    db_ip=$(getent ahostsv4 db | awk 'NR==1 {print $1}')
    [[ $db_ip =~ ^[0-9]+[.][0-9]+[.][0-9]+[.][0-9]+$ ]] || exit 1
    timeout 6 bash -c "exec 3<>/dev/tcp/api/8080"
    curl --noproxy "*" -fsS --max-time 10 http://api:8080/readyz >/dev/null
    if timeout 6 bash -c "exec 3<>/dev/tcp/$db_ip/5432" 2>/dev/null; then
        echo "BLOCKED portal directly reached database" >&2
        exit 3
    else
        rc=$?
        [[ $rc == 1 || $rc == 124 ]]
    fi
    echo "portal reached API and direct PostgreSQL connection was denied"
PROBE
