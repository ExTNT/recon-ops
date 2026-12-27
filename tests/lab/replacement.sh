#!/usr/bin/env bash
# Disposable machine only. The previous system and its data volumes never
# coexist with the fresh target, and the recovery guest has no K3s.
set -euo pipefail
umask 077
id=$1 version=$2 stage=$3 profile=$4
[[ $EUID == 0 && $id =~ ^lab_check_[0-9a-f]{12}$ && $(cat /var/lib/recon-lab-id) == "$id" ]]
node=recon-check
if [[ $stage == vacant || $stage == bound ]]; then node=recon-new; fi
[[ $(hostname) == "$node" && $(systemd-detect-virt) == qemu && $(getenforce) == Enforcing ]]
[[ $(cat /etc/recon/environment) == isolated && $(timedatectl show -p NTPSynchronized --value) == yes ]]
[[ $version =~ ^[0-9]+[.][0-9]+[.][0-9]+(-[a-zA-Z0-9.-]+)?$ ]]
check_volume(){
    [[ $1 =~ ^[0-9a-f-]{36}$ && $(blkid -s LABEL -o value "/dev/disk/by-uuid/$1") == "$2" ]]
    [[ $(lsblk -nro RO "/dev/disk/by-uuid/$1") == "$3" ]]
}
if [[ $stage == shutdown ]];then
    [[ ! -e /etc/recon/installed && ! -e /usr/local/bin/k3s ]]
    systemctl poweroff --no-block
    exit
fi
if [[ $stage == restore ]];then
    old=$5 point=$6 origin=$7 work=$8 handoff=$9
    [[ $old =~ ^lab_check_[0-9a-f]{12}$ && $id != "$old" && $point =~ ^recon_[0-9]{8}T[0-9]{6}Z$ ]]
    [[ ! -e /etc/recon/instance && ! -e /etc/recon/installed && ! -e /usr/local/bin/k3s &&
       ! -e /etc/rancher/k3s && ! -e /var/lib/rancher/k3s && ! -e /srv/recon ]]
    install -d -m0700 /media/recon
    mount -t iso9660 -o ro,nodev,nosuid /dev/disk/by-label/RECON /media/recon
    cd "/media/recon/recon-ops-$version-linux-amd64"
    python3 -B ops/release.py verify "$PWD" "$version"
    python3 -B ops/rpms.py install "$PWD/rpms"
    if ! getent passwd 999;then
        useradd --system --uid 999 --user-group --no-create-home --shell /usr/sbin/nologin recon-restore
    fi
    [[ $(getent passwd 999|cut -d: -f1) == recon-restore ]]
    check_volume "$origin" RECON_BACKUP 1
    check_volume "$work" RECON_WORK 0
    check_volume "$handoff" RECON_HANDOFF 0
    install -d -m0700 /etc/recon/changes
    install -m0600 /root/replacement/incident-review.pub /etc/recon/
    install -m0600 /root/replacement/QA_PREPARE.json{,.sig} /etc/recon/changes/
    install -d -m0755 /mnt/recon-backup /srv/recon-drill /srv/recon-handoff
    mount -o ro,noload,nodev,nosuid,noexec "/dev/disk/by-uuid/$origin" /mnt/recon-backup
    mount -o nodev,nosuid,noexec "/dev/disk/by-uuid/$work" /srv/recon-drill
    mount -o nodev,nosuid,noexec "/dev/disk/by-uuid/$handoff" /srv/recon-handoff
    [[ $(cat /mnt/recon-backup/.recon-instance) == "$old" && ! -e /srv/recon-drill/.recon-instance &&
       ! -e /srv/recon-handoff/.recon-instance ]]
    chmod 0755 /srv/recon-drill
    printf '%s\n' "$id" >/srv/recon-drill/.recon-instance
    chmod 0444 /srv/recon-drill/.recon-instance
    ./ops/restore-isolated.sh --prepare-rebuild "$old" "$id" "$point" /root/replacement/recovery.key QA_PREPARE
    [[ ! -e /srv/recon-drill/$id/isolated/data/postmaster.pid ]]
    cp -a /srv/recon-drill/.recon-instance /srv/recon-handoff/
    install -d -m0700 "/srv/recon-handoff/$id"
    cp -a "/srv/recon-drill/$id/transfer" "/srv/recon-handoff/$id/"
    manifest="/srv/recon-handoff/$id/transfer/manifest.json"
    digest=$(sha256sum "$manifest" | cut -d' ' -f1)
    book=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["book"])' "$manifest")
    sync -f /srv/recon-handoff
    umount /srv/recon-handoff /srv/recon-drill /mnt/recon-backup
    echo "WITNESS $digest $book"
    exit
fi
[[ $(cat /etc/recon/instance) == "$id" && $(cat /etc/recon/installed) == "$version" &&
   $(cat /etc/recon/profile) == "$profile" ]]
# shellcheck source=/dev/null
source /srv/recon/current/ops/common.sh
assert_instance "$id"
[[ $(cat /etc/recon/node) == "$node" ]]
if [[ $stage == vacant ]]; then
    [[ $(sql_admin 'select count(*) from scope') == 0 && ! -e /etc/recon/output-owner ]]
    check_volume "$5" RECON_HANDOFF 1
    install -d -m0700 /srv/recon-drill
    mount -o ro,noload,nodev,nosuid,noexec "/dev/disk/by-uuid/$5" /srv/recon-drill
    [[ $(cat /srv/recon-drill/.recon-instance) == "$id" && -f /srv/recon-drill/$id/transfer/manifest.json ]]
else
    [[ $(sql_admin 'select id,mode from scope') == 'TEST01|TEST' &&
       $(sql_read "select count(*) from receipt") == 2 &&
       $(sql_read "select count(*) from delivery where state='ACKED'") == 2 &&
       $(sql_read "select count(*) from outbox where state='SENT'") == 2 ]]
    book=$(sql_admin "$(cat "$RELEASE_ROOT/deploy/backup/book.sql")" | sha256sum | cut -d' ' -f1)
    deliveries=$(sql_admin "select r.id,r.version,c.digest,d.id,d.recipient,d.state,t.id
        from report r join candidate c on r.candidate_id=c.id
        join delivery d on d.report_id=r.id join receipt t on t.delivery_id=d.id
        order by r.id,d.id,t.id" | sha256sum | cut -d' ' -f1)
fi
credentials=$(sha256sum /etc/recon/credentials/* /etc/recon/portal.crt /etc/recon/ca.crt | sha256sum | cut -d' ' -f1)
system=$(sql_admin 'select system_identifier from pg_control_system()')
if [[ $stage == bound ]];then
    [[ ! -e /etc/recon/output-owner && ! -e /etc/recon/rebuilding &&
       $(sql_read "select frozen,reason from system_gate") == 't|REBUILT' &&
       $(sql_admin 'select count(*) from session where not revoked') == 0 &&
       $(sql_admin "select count(*) from audit_event where action='REBUILT'") == 1 ]]
    point=$(cat /var/lib/recon/changes/QA_REBUILD/first-replacement-point)
    [[ $point =~ ^recon_[0-9]{8}T[0-9]{6}Z$ ]]
    head -n-1 "/mnt/recon-backup/points/$point/refs" |
        cmp - "/srv/recon-drill/$id/transfer/references"
    "$RELEASE_ROOT/ops/check-backup.sh" "$id"
    umount /srv/recon-drill
    echo "WITNESS $book $system $credentials $deliveries"
    exit
fi
[[ $stage == checkpoint || $stage == vacant ]]
systemctl start recon-backup.service
"$RELEASE_ROOT/ops/check-backup.sh" "$id"
point=$(cat /mnt/recon-backup/latest)
[[ $point =~ ^recon_[0-9]{8}T[0-9]{6}Z$ ]]
if [[ $stage == checkpoint ]]; then
    epoch=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["epoch"])' "/mnt/recon-backup/points/$point/point.json")
    echo "WITNESS $point $book $system $epoch $credentials $deliveries"
else
    echo "WITNESS $point $system $credentials"
fi
