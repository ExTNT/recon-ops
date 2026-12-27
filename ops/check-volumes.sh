#!/usr/bin/env bash
# Only inspect, never create paths or relabel media. Inspect backing disks too.
set -euo pipefail
instance=${1:-}
mode=${2:-all}
fail() { echo "BLOCKED volume $*" >&2; exit 3; }
[[ $instance =~ ^[A-Za-z0-9_-]{3,64}$ && $mode =~ ^(all|primary|prepare)$ ]] || fail 'instance or mode'
backing() {
    local device
    device=$(findmnt --mountpoint "$1" -no MAJ:MIN)
    lsblk -nsro MAJ:MIN,TYPE "/dev/block/$device" | awk '$2=="disk" {print $1}' | sort -u
}
declare -A primary=()
for disk in $(backing /); do primary[$disk]=1; done
((${#primary[@]} > 0)) || fail 'unknown OS backing disk'
while read -r name path label uid size; do
    if [[ $name == backup && $mode == primary ]]; then continue; fi
    [[ -d $path && $(realpath -e "$path") == "$path" ]] || fail "$name path"
    mountpoint -q "$path" || fail "$name mount"
    [[ $(findmnt --mountpoint "$path" -nro LABEL) == "$label" ]] || fail "$name label expected $label"
    [[ $(findmnt --mountpoint "$path" -nro OPTIONS) == rw,* ]] || fail "$name read-only"
    [[ $(findmnt --mountpoint "$path" -nro FSROOT) == / ]] || fail "$name bind/subvolume"
    marker=$path/.recon-instance
    [[ -f $marker && ! -L $marker && $(cat "$marker") == "$instance" ]] || fail "$name identity"
    [[ $(stat -c %u "$marker") == 0 && $(stat -c %a "$marker") =~ ^(444|644)$ ]] || fail "$name marker owner/mode"
    [[ $(stat -c %u "$path") == "$uid" && $(stat -c %a "$path") =~ ^(700|750|755)$ ]] || fail "$name uid/mode"
    if [[ $name == backup || $name == inbox ]]; then
        [[ $(stat -c %a "$path") == 755 ]] || fail "$name requires pod traversal permission"
    fi
    (( $(df -B1 --output=size "$path" | tail -n1) >= ${size%Gi} * 1073741824 )) || fail "$name capacity"
    uuid=$(findmnt --mountpoint "$path" -nro UUID)
    [[ -n $uuid ]] || fail "$name UUID"
    if [[ $mode != prepare ]]; then
        grep -Fxq "$name $uuid" /etc/recon/volumes || fail "$name UUID mismatch"
    fi
    disks=$(backing "$path")
    [[ -n $disks ]] || fail "$name unknown backing"
    for disk in $disks; do
        if [[ $name == backup ]]; then [[ ! ${primary[$disk]+x} ]] || fail 'same physical disk'; else primary[$disk]=1; fi
    done
    if [[ $mode == prepare ]]; then echo "$name $uuid"; else echo "$name OK"; fi
done <"$(dirname "$0")/../deploy/storage/volumes.tsv"
