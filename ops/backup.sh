#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
# Publish markers atomically for the independent, unprivileged watchdog.
write_marker() (
    local path=$1 epoch=$2 temp
    [[ $epoch =~ ^[1-9][0-9]{0,19}$ ]] || block 'invalid checkpoint timestamp'
    temp=$(mktemp "$path.XXXXXXXX")
    trap 'rm -f -- "$temp"' EXIT
    printf '%s\n' "$epoch" >"$temp"
    chmod 0644 "$temp"
    mv -fT "$temp" "$path"
)
# A replacement checkpoint runs with the caller's exclusive maintenance lock.
# Scheduled/manual callers always obtain the shared lock below.
backup_point() (
    local instance=$1
    assert_instance "$instance"
    [[ $(cat /etc/recon/installed) == "$(cat "$RELEASE_ROOT/version")" ]] || block 'backup version mismatch'
    repo=/mnt/recon-backup
    points=$repo/points
    install -d -m 0700 "$points"
    pgbackrest_db() {
        /usr/local/bin/k3s kubectl --kubeconfig=/etc/rancher/k3s/k3s.yaml -n recon --request-timeout=4h exec db-0 -- pgbackrest --stanza=recon "$@" 7>&- 8>&- 9>&-
    }
    # Start-of-week full backup. The point timer retries missed backup dates on the next tick.
    week=$(date -u +%G%V)
    today=$(date -u +%Y%m%d)
    if [[ ${2:-} == full || ! -s $repo/full || $(cat "$repo/full") != "$week" ]]; then
        pgbackrest_db --type=full backup
        echo "$week" >"$repo/full"
        echo "$today" >"$repo/daily"
    elif [[ ! -s $repo/daily || $(cat "$repo/daily") != "$today" ]]; then
        pgbackrest_db --type=diff backup
        echo "$today" >"$repo/daily"
    fi
    name=$(date -u +recon_%Y%m%dT%H%M%SZ)
    dest=$points/$name.partial
    mkdir "$dest" "$dest/config"
    pgbackrest_db --output=json info >"$dest/pg-info.json"
    file_references=$(cat "$RELEASE_ROOT/deploy/backup/references.sql")
    [[ -n $file_references ]] || block 'empty reference query'
    kn exec -i db-0 -- psql -XAtq -d recon -U postgres -v ON_ERROR_STOP=1 -v "point=$name" -v "file_references=$file_references" <"$RELEASE_ROOT/deploy/backup/point.sql" >"$dest/refs"
    IFS='|' read -r marker timestamp wal < <(tail -n1 "$dest/refs")
    [[ $marker == point && $timestamp =~ ^[0-9]+$ && $wal =~ ^[0-9A-F]{24}$ ]] || block 'no WAL marker'
    sql_admin 'select pg_switch_wal()' >/dev/null
    pgbackrest_db check
    pgbackrest_db archive-get "$wal" "/tmp/$name.wal"
    kn exec db-0 -- rm "/tmp/$name.wal"
    write_marker /var/lib/recon/wal-check "$(date +%s)"
    previous=
    if [[ -s $repo/latest ]]; then previous=$(cat "$repo/latest"); [[ $previous =~ ^recon_[0-9]{8}T[0-9]{6}Z$ ]] || block 'invalid previous point'; fi
    # Select committed receipts at the marker only. Never copy an in-flight
    # .upload-* body or an unregistered hard link from a later transaction.
    python3 "$RELEASE_ROOT/ops/point.py" upload-list "$dest/refs" >"$dest/uploads.list"
    for area in archive reports releases uploads; do
        opts=()
        if [[ $area == uploads ]]; then opts+=("--files-from=$dest/uploads.list"); fi
        if [[ -n $previous && -d $points/$previous/$area ]]; then opts+=("--link-dest=$points/$previous/$area"); fi
        rsync -a --no-links --no-devices --no-specials --exclude='.part-*' --exclude='.pending-*' --exclude='.sealing-*' --exclude='*.part' "${opts[@]}" "/srv/recon/$area/" "$dest/$area/"
    done
    cp /etc/recon/{instance,installed,volumes,node,profile,namespace-uid,ca.crt,portal.crt,nginx.conf} "$dest/config/"
    python3 "$RELEASE_ROOT/ops/point.py" snapshot-cluster /var/lib/rancher/k3s/server/db/state.db "$dest/k3s.db"
    # Encryption identity must be held off-host. The public recipient file alone cannot decrypt.
    tar -C / -cf - var/lib/rancher/k3s/server/{token,cred/encryption-config.json} etc/recon/{credentials,portal.key} | age -R /etc/recon/recovery.age -o "$dest/recovery.tar.age"
    python3 "$RELEASE_ROOT/ops/point.py" seal "$dest"
    sync -f "$dest"
    mv -T "$dest" "$points/$name"
    echo "$name" >"$repo/.next"
    mv "$repo/.next" "$repo/latest"
    sync -f "$repo"
    write_marker /var/lib/recon/recovery-point "$timestamp"
    registered=$(kn exec -i db-0 -- psql -XAtq -d recon -U postgres -v ON_ERROR_STOP=1 \
        -v "point=$name" -v "instance=$instance" -v "release=$(cat "$RELEASE_ROOT/version")" \
        -v "epoch=$timestamp" <"$RELEASE_ROOT/deploy/backup/register.sql")
    [[ $registered == "$name" ]] || block 'could not register recovery point for this instance'
    echo "point=$name epoch=$timestamp"
)
if [[ ${BASH_SOURCE[0]} != "$0" ]]; then return 0; fi
if [[ ${1:-} == --scheduled && -f /etc/recon/installed ]]; then
    instance=$(cat /etc/recon/instance)
elif [[ ${1:-} == --apply && $# == 2 ]]; then instance=$2
else block 'dry run. --apply INSTANCE or installed systemd schedule required'; fi
require_root
instance_id "$instance"
exec 7>/run/recon-ops.lock
if [[ $1 == --scheduled ]]; then
    # A short activation must not discard the entire five-minute checkpoint.
    flock -w 600 -s 7 || block 'maintenance still active after 600 seconds'
    [[ $(realpath -e /srv/recon/current) == "$RELEASE_ROOT" ]] || block 'release changed during wait'
else
    flock -n -s 7 || block 'change in progress'
fi
exec 8>/run/recon-backup.lock
flock -n 8 || block 'backup in progress'
[[ ! -e /etc/recon/rebuilding && ! -L /etc/recon/rebuilding ]] || block 'replacement unfinished'
backup_point "$instance"
