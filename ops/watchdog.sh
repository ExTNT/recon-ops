#!/usr/bin/env bash
# This process does not use kubeconfig, PostgreSQL credentials or the cluster API.
set -euo pipefail
dir=$(cd "$(dirname "$0")" && pwd)
[[ ${1:-} == --scheduled && -s /etc/recon-id && -d /var/lib/recon-watchdog ]] || { echo 'BLOCKED watchdog service not configured'; exit 3; }
exec 8>/var/lib/recon-watchdog/.lock
flock -n 8
issues=()
systemctl is-active --quiet k3s || issues+=(K3S_DOWN)
curl -fsS --noproxy '*' --max-time 8 --cacert /etc/recon-ca.crt -o /dev/null https://127.0.0.1:8443/ops/readyz || issues+=(ENTRY_DOWN)
metrics=
if [[ -s /etc/recon-metrics-ip && $(cat /etc/recon-metrics-ip) =~ ^[0-9.]+$ ]]; then
    metrics=$(curl -fsS --noproxy '*' --max-time 8 "http://$(cat /etc/recon-metrics-ip):8080/metrics") || issues+=(API_DOWN)
else issues+=(API_DOWN); fi
while read -r name path _; do
    if ! findmnt --mountpoint "$path" -n >/dev/null; then issues+=("MOUNT_$name"); continue; fi
    if ! used=$(df --output=pcent,ipcent "$path" | awk 'END{gsub("%","");print ($1+0>$2+0?$1+0:$2+0)}'); then issues+=("STAT_$name"); continue; fi
    if (( used >= 85 )); then issues+=("STOP_$name"); elif (( used >= 75 )); then issues+=("SPACE_$name"); fi
done <"$dir/../deploy/storage/volumes.tsv"
now=$(date +%s)
if [[ ! -r /var/lib/recon/recovery-point ]] || (( now - $(cat /var/lib/recon/recovery-point) > 900 )); then issues+=(RECOVERY_POINT_STALE); fi
if [[ ! -r /var/lib/recon/wal-check ]] || (( now - $(cat /var/lib/recon/wal-check) > 600 )); then issues+=(WAL_UNVERIFIED); fi
python3 "$dir/watchdog.py" --check "${issues[@]}" <<<"$metrics"
