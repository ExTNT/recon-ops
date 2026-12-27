#!/usr/bin/env bash
# Pure observations only. Do not query a user's active Kubernetes context.
set -euo pipefail
export LC_ALL=C GOENV=off GOTOOLCHAIN=local GOPROXY=off GOWORK=off
root=$(cd "$(dirname "$0")/.." && pwd -P)
dev=() deploy=() admit=()
echo "kernel=$(uname -srmo) uid=$EUID"
grep -E '^(NAME|VERSION_ID)=' /etc/os-release || :
date -u '+UTC=%FT%TZ'
printf 'cpu=%s ' "$(nproc)"
awk '/MemTotal/{print "memoryKiB="$2}' /proc/meminfo
for cmd in go make python3; do command -v "$cmd" >/dev/null || dev+=("$cmd"); done
if command -v go >/dev/null; then
    # Let the local toolchain validate go.mod and vendor without fetching or compiling.
    [[ -f $root/go.mod ]] && (cd "$root" && GOCACHE=off go list -m -mod=vendor >/dev/null) ||
        dev+=(go_module)
fi
if command -v python3 >/dev/null; then
    python3 -IB -c 'import sys; sys.exit(sys.version_info < (3,11))' || dev+=(python3.11)
fi
for cmd in go java javac mvn pg_ctl psql docker k3s kubectl nginx shellcheck; do
    if command -v "$cmd" >/dev/null; then
        case $cmd in
          go) go version || dev+=(go_version);;
          k3s) k3s --version | sed -n '1p' || deploy+=(k3s_version);;
          kubectl) kubectl version --client | sed -n '1p' || deploy+=(kubectl_version);;
          nginx) nginx -v 2>&1;;
          *) "$cmd" --version 2>&1 | sed -n '1p' || :;;
        esac
    else echo "$cmd missing"; fi
done
(( EUID == 0 )) || deploy+=(root)
[[ $(uname -m) == x86_64 ]] || deploy+=(amd64)
(( $(nproc) >= 4 && $(awk '/MemTotal/{print $2}' /proc/meminfo) >= 7500000 )) || deploy+=(compact_resources)
for cmd in nginx k3s openssl curl rsync sqlite3 ss findmnt; do command -v "$cmd" >/dev/null || deploy+=("$cmd"); done
[[ -d /run/systemd/system ]] || deploy+=(systemd)
if command -v getenforce >/dev/null; then echo "selinux=$(getenforce)"; else echo "selinux=unknown"; fi
[[ $(timedatectl show -p NTPSynchronized --value 2>/dev/null || :) == yes ]] || deploy+=(clock)
if [[ -e /etc/rancher/k3s/k3s.yaml || -d /var/lib/rancher/k3s ]]; then
    if [[ -s /etc/recon/instance ]]; then echo 'k3s_owner=check_instance'; else deploy+=(unmanaged_cluster); fi
else echo 'k3s_owner=not_detected'; fi
if command -v ss >/dev/null; then
    for port in 8443 6443; do
        if [[ -n $(ss -H -lnt "sport = :$port" 2>/dev/null) ]]; then
            echo "port=$port busy"
            [[ -s /etc/recon/instance ]] || deploy+=("port_$port")
        else echo "port=$port free_or_unknown"; fi
    done
fi
lsblk -lno NAME,TYPE,SIZE,FSTYPE,LABEL 2>/dev/null || :
df -ih .; df -h .
for vol in archive reports pgdata work inbox uploads; do
    mountpoint -q "/srv/recon/$vol" || deploy+=("$vol")
done
if [[ -r /etc/recon/instance ]]; then
    "$(dirname "$0")"/check-volumes.sh "$(cat /etc/recon/instance)" || deploy+=(volumes)
else deploy+=(instance); fi
mountpoint -q /mnt/recon-backup || admit+=(A23_missing_backup_mount)
admit+=(A18_offline_test A20_capacity A23_restore A24_shadow A25_cutover A26_signoff)
printf 'development=%s %s\n' "$([[ ${#dev[@]} == 0 ]] && echo OK || echo BLOCKED)" "${dev[*]}"
printf 'deployment=%s %s\n' "$([[ ${#deploy[@]} == 0 ]] && echo CHECKED || echo BLOCKED)" "${deploy[*]}"
printf 'production=BLOCKED %s\n' "${admit[*]}"
[[ ${#dev[@]} == 0 ]]
