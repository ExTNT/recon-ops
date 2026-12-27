#!/usr/bin/env bash
set -euo pipefail
for name in healthz readyz; do
    code=$(curl --silent --show-error --noproxy '*' --max-time 10 --cacert /etc/recon/ca.crt --output /dev/null --write-out '%{http_code}' "https://127.0.0.1:8443/ops/$name") || { echo 'BLOCKED local TLS or connection'; exit 3; }
    case $code in
        200) echo "portal $name OK";;
        404) echo 'portal context missing'; exit 1;;
        502) echo 'check upstream ClusterIP/Tomcat'; exit 1;;
        503) echo 'API/database not ready'; exit 1;;
        *) echo "HTTP $code"; exit 1;;
    esac
done
