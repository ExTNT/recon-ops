#!/usr/bin/env bash
# Create a loopback-only network. No host firewall, routes, services or clocks are changed.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
[[ $EUID != 0 ]] || { echo 'Run the lab as an ordinary user.' >&2; exit 2; }
clock=${RECON_LAB_PHC:-/dev/ptp0}
[[ $clock =~ ^/dev/ptp[0-9]+$ && -c $clock && ! -L $clock ]] || { echo 'Need an independent PHC.' >&2; exit 2; }
chrony=${RECON_LAB_CHRONYD:-$(command -v chronyd || :)}
[[ $chrony == /* && -f $chrony && -x $chrony ]] || { echo 'Set RECON_LAB_CHRONYD.' >&2; exit 2; }
py=$(command -v python3)
"$py" -B tests/lab/run.py check "$@"
ram=${RECON_LAB_RAM-auto}
scope=()
if [[ $ram == anonymous ]]; then
    # A sudo session may move the child outside the invoking user's cgroup.
    # Limit only the transient lab, leaving at least 2 GiB for the host.
    available=$(awk '$1=="MemAvailable:" {print int($2/1024)}' /proc/meminfo)
    [[ $available =~ ^[0-9]+$ && $available -ge 12288 ]] ||
        { echo 'BLOCKED anonymous lab needs at least 12 GiB available.' >&2; exit 2; }
    limit=$((available - 2048))
    if ((limit > 19456)); then limit=19456; fi
    [[ -x /usr/bin/systemd-run && -f /sys/fs/cgroup/cgroup.controllers ]] ||
        { echo 'BLOCKED anonymous lab needs systemd and cgroup v2 memory limits.' >&2; exit 2; }
    scope=(/usr/bin/systemd-run --quiet --scope --collect --property="MemoryMax=${limit}M" --property=MemorySwapMax=1G --)
    echo "Transient lab scope memory limit $limit MiB, swap limit 1 GiB"
fi
tmp=$(mktemp -d /tmp/recon-time.XXXXXXXX)
trap 'rm -rf -- "$tmp"' EXIT
cat >"$tmp/chrony.conf" <<CLOCK
refclock PHC $clock poll 2 dpoll 0 refid LAB
allow 127.0.0.0/8
bindaddress 127.0.0.1
bindcmdaddress $tmp/chronyd.sock
pidfile $tmp/chronyd.pid
driftfile $tmp/drift
CLOCK
# Restrict the privileged section to the new namespace and dropping credentials.
# The clock device's group is granted to the NTP process only.
sudo -n "${scope[@]}" /usr/bin/unshare --net /usr/bin/bash --noprofile --norc -seu -- \
    "$(readlink /proc/self/ns/net)" "$EUID" "$(id -g)" "$(id -G | tr ' ' ,)" \
    "$(id -un)" "$chrony" "$tmp" "$HOME" "$PATH" "$py" "${E2E_CHROMIUM:-}" \
    "${PLAYWRIGHT_BROWSERS_PATH:-}" "$clock" "$ram" "${limit:-}" "$@" <<'NET'
set -o pipefail
[[ $(readlink /proc/self/ns/net) != "$1" && $2 -gt 0 ]]
[[ $(ip -o link show | wc -l) == 1 && -z $(ip route) ]]
if [[ ${14} == anonymous ]]; then
    [[ ${15} =~ ^[0-9]{5}$ ]]
    cg=/sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup)
    [[ $(<"$cg/memory.max") == "$(( ${15} * 1048576 ))" && $(<"$cg/memory.swap.max") == 1073741824 ]] ||
        { echo 'BLOCKED anonymous lab memory limits not applied.' >&2; exit 2; }
fi
ip link set lo up
sysctl -q -w net.ipv4.ip_unprivileged_port_start=0
[[ ${13} =~ ^/dev/ptp[0-9]+$ && -c ${13} && ! -L ${13} ]]
g=$(stat -c %g "${13}")
[[ $g -gt 0 ]]
setpriv --reuid "$2" --regid "$3" --groups "$4,$g" --no-new-privs \
    env -i HOME="$8" PATH=/usr/sbin:/usr/bin "$6" -d -U -x -u "$5" -f "$7/chrony.conf" &
ntp=$!
trap 'kill "$ntp" 2>/dev/null || :; wait "$ntp" || :' EXIT
setpriv --reuid "$2" --regid "$3" --groups "$4" --no-new-privs \
    env -i HOME="$8" PATH="$9" LANG=C.UTF-8 USER="$5" LOGNAME="$5" \
    E2E_CHROMIUM="${11}" PLAYWRIGHT_BROWSERS_PATH="${12}" RECON_LAB_RAM="${14}" \
    "${10}" -uB tests/lab/run.py isolated "${@:16}" </dev/null
NET
