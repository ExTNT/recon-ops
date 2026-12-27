#!/usr/bin/env bash
# Always recover into a fresh private directory. No application or TCP listener is started.
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "$0")/common.sh"
[[ ${1:-} == --restore && $# == 6 ]] || block 'requires isolated host, --restore OLD_ID NEW_ID POINT AGE_IDENTITY CHANGE'
old=$2 new=$3 point=$4 agekey=$5 change=$6
require_root
unset PGHOST PGPORT PGDATA PGDATABASE PGUSER PGPASSWORD PGOPTIONS PGSERVICE PGSERVICEFILE PGPASSFILE
instance_id "$old"
instance_id "$new"
[[ $old != "$new" && $point =~ ^recon_[0-9]{8}T[0-9]{6}Z$ && -f $agekey && ! -L $agekey && $(stat -c %u:%a "$agekey") == 0:600 ]] || block 'identity or recovery key'
[[ $(cat /etc/recon/environment) == isolated && ! -e /etc/recon/installed && ! -e /etc/rancher/k3s/k3s.yaml ]] || block 'dedicated recovery machine required'
version=$(cat "$RELEASE_ROOT/version")
release_id "$version"
require_change "$change" "$new" restore "$version" "$point"
lock_instance
start=$(date +%s)
backup=/mnt/recon-backup
dest=/srv/recon-drill/$new
for path in "$backup" /srv/recon-drill; do
    if [[ $(realpath -e "$path") != "$path" ]] || ! mountpoint -q "$path"; then block "mount $path"; fi
done
[[ $(cat "$backup/.recon-instance") == "$old" && $(cat /srv/recon-drill/.recon-instance) == "$new" && ! -e $dest ]] || block 'mount identity'
[[ $(stat -c %d "$backup") != "$(stat -c %d /srv/recon-drill)" && $(findmnt -no OPTIONS --mountpoint "$backup") == ro,* ]] || block 'separate read-only backup mount'
src=$backup/points/$point
[[ $(realpath -e "$src") == "$src" ]] || block 'point path'
label=$(python3 "$RELEASE_ROOT/ops/point.py" verify "$src" "$old")
[[ $(cat "$src/config/installed") == "$version" ]] || block 'point requires matching recovery tools'
require_change "$change" "$new" restore "$version" "$point"
[[ $(postgres --version) == *" 16."* ]] || block 'need PostgreSQL 16'
account=$(getent passwd 999) || block 'isolated database uid 999 required'
IFS=: read -r dbuser _ uid gid _ _ shell <<<"$account"
[[ $uid == 999 && $gid =~ ^[1-9][0-9]*$ && ( $shell == */nologin || $shell == */false ) ]] ||
    block 'unprivileged non-login database account required'
[[ $(getent group "$gid" | cut -d: -f1) == "$dbuser" ]] ||
    block 'dedicated primary database group required'
echo "restore account uid=$uid gid=$gid"
mkdir -m 0711 "$dest"
age -d -i "$agekey" -o "$dest/recovery.tar" "$src/recovery.tar.age"
for item in var/lib/rancher/k3s/server/{token,cred/encryption-config.json} etc/recon/{credentials/database,portal.key}; do
    tar -tf "$dest/recovery.tar" | grep -Fx "$item" >/dev/null
done
python3 "$RELEASE_ROOT/ops/point.py" verify-cluster "$src/k3s.db"
cp -a "$src"/{archive,reports,config,releases,k3s.db} "$dest/"
python3 "$RELEASE_ROOT/ops/point.py" refs "$dest" < <(head -n-1 "$src/refs")
db=$dest/isolated
install -d -m 0700 -o 999 -g "$gid" "$db" "$db/tmp"
as_db() {
    setpriv --reuid 999 --regid "$gid" --clear-groups --no-new-privs \
        env -i HOME="$db" USER="$dbuser" LOGNAME="$dbuser" PATH=/usr/bin:/usr/sbin:/bin \
        LC_ALL=C TMPDIR="$db/tmp" "$@" 9>&-
}
cp "$RELEASE_ROOT/deploy/backup/pgbackrest.conf" "$db/restore.conf"
chown "999:$gid" "$db/restore.conf"
as_db test -x "$backup/pg" || block 'recovery account cannot access repository'
as_db pgbackrest --config="$db/restore.conf" --lock-path="$db/tmp" --pg1-path="$db/data" --stanza=recon --repo1-path="$backup/pg" --set="$label" --type=name --target="$point" --target-action=pause restore
stop_db() { if [[ -s $db/data/postmaster.pid ]]; then as_db pg_ctl -D "$db/data" -w -m fast stop; fi; }
trap stop_db EXIT
as_db pg_ctl -D "$db/data" -l "$db/recovery.log" -o "-c listen_addresses='' -c unix_socket_directories=$db -c archive_mode=off -c default_transaction_read_only=on" -t 3600 -w start
query() { as_db psql -XAtq -h "$db" -U postgres -d recon -v ON_ERROR_STOP=1 -c "$1"; }
for ((i=0;i<3600;i++)); do
    [[ $(query 'select pg_get_wal_replay_pause_state()') == paused ]] && break
    sleep 1
done
[[ $(query 'select pg_get_wal_replay_pause_state()') == paused && $(query 'select instance_id from system_gate') == "$old" ]] || block 'target unreachable or wrong database'
[[ $(query "$(cat "$RELEASE_ROOT/deploy/backup/assert.sql")") == $'0\n0\n0\n0\n0\n0' ]] || block 'inconsistent reports, receipts or unknown outcomes'
query "select 'archive',archive_key,digest from input_manifest where state='VALIDATED' union all select 'reports',artifact,digest from candidate" | python3 "$RELEASE_ROOT/ops/point.py" refs "$dest"
query 'select (select count(*) from principal),(select count(*) from report),(select count(*) from recon_case),(select count(*) from receipt),(select count(*) from approval),(select count(*) from audit_event),(select count(*) from batch)'
echo "protected_restore_id=$new original_instance=$old elapsed_seconds=$(($(date +%s)-start))"
echo 'Review required before any promotion. No writer or scheduler started.'
