#!/usr/bin/env bash
set -euo pipefail
umask 077
from=$(cd "$(dirname "$0")/.." && pwd)
if [[ ${1:-} == --test ]]; then
    [[ $# == 3 && $2 == /tmp/recon-nginx.* && $(realpath -e "$2") == "$2" ]] || exit 2
    tls=$2 state=$2 ip=$3
else
    tls=/etc/recon state=/var/lib/recon/nginx
    [[ ${1:-} == --apply && ${2:-} == "$(cat /etc/recon/instance)" ]] || { echo 'BLOCKED use --apply INSTANCE or --test'; exit 3; }
    ip=$(/usr/local/bin/k3s kubectl --kubeconfig=/etc/rancher/k3s/k3s.yaml -n recon get svc portal -o jsonpath='{.spec.clusterIP}')
fi
python3 -c 'import ipaddress,sys; a=ipaddress.IPv4Address(sys.argv[1]); assert a.is_private and not (a.is_loopback or a.is_unspecified)' "$ip"
openssl x509 -noout -checkend 86400 -in "$tls/portal.crt"
openssl verify -CAfile "$tls/ca.crt" -verify_ip 127.0.0.1 "$tls/portal.crt"
new=$(mktemp "$tls/.nginx.XXXXXXXX")
trap 'rm -f "$new"' EXIT
sed -e "s|@IP@|$ip|g;s|@TLS@|$tls|g;s|@STATE@|$state|g" "$from/deploy/nginx/recon.conf" >"$new"
if [[ $1 == --test ]] && ! python3 -c 'import socket;socket.socket()' 2>/dev/null; then
    grep -Fxq '        listen 127.0.0.1:8443 ssl;' "$new"
    if ! nginx -t -e stderr -c "$new" -p "$state" >"$state/nginx-check" 2>&1; then
        cat "$state/nginx-check"
        grep -q 'syntax is ok' "$state/nginx-check"
        grep -q 'socket() 127.0.0.1:8443 failed (1: Operation not permitted)' "$state/nginx-check"
        echo 'BLOCKED TCP bind. Syntax, certificate, prefix and target tests only.'
    fi
else
    if [[ $1 == --apply ]]; then
        chgrp nginx "$new"
        chmod 0640 "$new"
        runuser -u nginx -- nginx -t -e stderr -c "$new" -p "$state"
    else
        nginx -t -e stderr -c "$new" -p "$state"
    fi
fi
mv -f "$new" "$tls/nginx.conf"
if [[ $1 == --apply ]]; then systemctl reload-or-restart recon-nginx; fi
