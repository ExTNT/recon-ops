#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
command -v nginx >/dev/null || { echo 'BLOCKED nginx'; exit 3; }
d=$(mktemp -d /tmp/recon-nginx.XXXXXXXX)
trap 'rm -rf "$d"' EXIT
openssl req -x509 -newkey rsa:2048 -nodes -subj /CN=localhost -addext subjectAltName=IP:127.0.0.1 -days 3 -keyout "$d/portal.key" -out "$d/portal.crt" 2>/dev/null
cp "$d/portal.crt" "$d/ca.crt"
ops/render-nginx.sh --test "$d" 10.43.0.4
grep -Fq 'proxy_pass http://10.43.0.4:8080;' "$d/nginx.conf"
cp "$d/nginx.conf" "$d/known"
if ops/render-nginx.sh --test "$d" '10.43.0.1;bad' 2>/dev/null; then exit 1; fi
cmp "$d/nginx.conf" "$d/known"
ops/render-nginx.sh --test "$d" 10.43.0.8
grep -Fq 'proxy_pass http://10.43.0.8:8080;' "$d/nginx.conf"
if ops/verify.sh --invalid >/dev/null 2>&1; then exit 1; else [[ $? == 2 ]]; fi

# The product timer must also work before the host's first reboot, without
# enabling any unrelated service or duplicating logrotate's state database.
test -s deploy/systemd/recon-logrotate.timer
grep -Fxq 'Wants=recon-logrotate.timer' deploy/systemd/recon-nginx.service
grep -Fxq 'ExecStart=/usr/sbin/logrotate --wait-for-state-lock /etc/logrotate.d/recon-nginx' deploy/systemd/recon-logrotate.service
grep -Fq 'systemctl start recon-logrotate.timer' ops/render-nginx.sh
grep -Fxq '    nodateext' deploy/nginx/logrotate
systemd-analyze calendar '*-*-* *:00/30:00' >/dev/null
grep -Fq "fcontext -a -t httpd_log_t '/var/lib/recon/nginx/logs(/.*)?'" deploy/selinux/contexts
grep -Fq 'access_log @STATE@/logs/access.log safe;' deploy/nginx/recon.conf
grep -Fq 'error_log @STATE@/logs/error.log crit;' deploy/nginx/recon.conf
grep -Fq '/var/lib/recon/nginx/logs/access.log /var/lib/recon/nginx/logs/error.log {' deploy/nginx/logrotate
test -d "$d/logs" && test -f "$d/logs/access.log"
