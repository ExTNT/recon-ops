#!/usr/bin/env bash
set -euo pipefail
attempts=1
if [[ $# == 1 && $1 == --wait ]]; then
    attempts=10
elif (( $# )); then
    echo 'usage: ops/verify.sh [--wait]' >&2
    exit 2
fi
# Only retry harmless reads during startup. Keep routine checks single-shot.
probe() {
    local url=$1 code
    code=$(curl --silent --show-error --noproxy '*' --max-time 6 --cacert /etc/recon/ca.crt --output /dev/null --write-out '%{http_code}' "$url") || return 3
    case $code in
        200) return 0;;
        404) echo 'portal context missing' >&2;;
        502) echo 'check upstream ClusterIP/Tomcat' >&2;;
        503) echo 'API/database not ready' >&2;;
        *) echo "HTTP $code" >&2;;
    esac
    return 1
}
for name in healthz readyz; do
    for ((n=1;n<=attempts;n++)); do
        if probe "https://127.0.0.1:8443/ops/$name"; then
            echo "portal $name OK"
            break
        else
            rc=$?
        fi
        if (( n==attempts )); then
            if (( rc==3 )); then echo 'BLOCKED local TLS or connection' >&2; fi
            exit "$rc"
        fi
        sleep 1
    done
done
root=$(cd "$(dirname "$0")/.." && pwd -P)
python3 -IB "$root/ops/portal_check.py" "$root/ops.war" /etc/recon/ca.crt
