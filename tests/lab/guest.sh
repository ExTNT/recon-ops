#!/usr/bin/env bash
# Read on stdin by the disposable guest. No operation is valid on a real installation.
set -euo pipefail
umask 077
id=$1
version=$2
stage=$3
profile=$4
[[ $profile == compact || $profile == standard ]]
[[ $EUID == 0 && $id =~ ^lab_check_[0-9a-f]{12}$ && $(cat /var/lib/recon-lab-id) == "$id" ]]
node=recon-check
if [[ ! -e /root/lab-input/seed ]]; then node=recon-new; fi
[[ $(hostname) == "$node" && $(systemd-detect-virt) == qemu ]]
[[ $(cat /etc/recon/environment) == isolated && $(timedatectl show -p NTPSynchronized --value) == yes ]]
[[ $version =~ ^[0-9]+[.][0-9]+[.][0-9]+(-[a-zA-Z0-9.-]+)?$ ]]
release="/media/recon/recon-ops-$version-linux-amd64"

# Capture evidence on a failed rollout while the disposable node still exists.
# Sample only after failure, and keep the original status even if K3s is down.
rollout_failure() {
    local result=$? mode
    trap - EXIT
    if [[ $result != 0 && -x /usr/local/bin/k3s && -r /etc/rancher/k3s/k3s.yaml &&
          -f /root/lab-input/diagnostics.py ]]; then
        for mode in pods events; do
            timeout 18s /usr/local/bin/k3s kubectl --kubeconfig=/etc/rancher/k3s/k3s.yaml \
                --request-timeout=14s -n recon get "$mode" -o json 2>/dev/null |
                python3 -IB /root/lab-input/diagnostics.py "$mode" ||
                echo 'Guest rollout sample unavailable'
        done
    fi
    exit "$result"
}
case "$stage" in
    install|reinstall|activate|change) trap rollout_failure EXIT ;;
esac

if [[ $stage == install ]]; then
    date -u
    [[ $(getenforce) == Enforcing && -z $(swapon --show=NAME --noheadings) ]]
    for p in /etc/rancher/k3s /var/lib/rancher/k3s /usr/local/bin/k3s /etc/recon/instance /srv/recon; do
        [[ ! -e $p && ! -L $p ]]
        echo "Verified absent $p"
    done
    [[ $(lsblk -nro TYPE /dev/disk/by-label/RECON) == rom ]]
    install -d -m 0700 /media/recon
    mount -t iso9660 -o ro,nodev,nosuid /dev/disk/by-label/RECON /media/recon
    [[ $(cat "$release/version") == "$version" ]]
    install -d -m 0755 /srv/recon
    cd /root/lab-input/tls
    install -m 0600 ca.crt portal.crt portal.key recovery.age /etc/recon
    openssl verify -CAfile ca.crt -verify_ip 127.0.0.1 portal.crt
    awk '{print $1,$2,$3,$4}' volumes | cmp - <(awk '{print $1,$2,$3,$4}' "$release/deploy/storage/volumes.tsv")
    [[ $(wc -l <volumes) == 7 ]]
    while read -r name path label owner uuid; do
        [[ $uuid =~ ^[0-9a-f-]{36}$ && $name =~ ^[a-z]+$ && $owner =~ ^[0-9]+$ ]]
        [[ $path == /srv/recon/"$name" || ( $path == /mnt/recon-backup && $name == backup ) ]]
        [[ ! -e $path && ! -L $path && $(blkid -s LABEL -o value "/dev/disk/by-uuid/$uuid") == "$label" ]]
        mkdir -p "$path"
        echo "UUID=$uuid $path ext4 defaults,nodev,nosuid,noexec 0 2" >> /etc/fstab
        mount "$path"
        [[ $(findmnt -nro UUID --mountpoint "$path") == "$uuid" && ! -e $path/.recon-instance ]]
        echo "$id" >"$path/.recon-instance"
        chmod 0444 "$path/.recon-instance"
        chown "$owner:$owner" "$path"
        if ((owner==0)); then chmod 755 "$path"; else chmod 700 "$path"; fi
    done <volumes
    systemctl daemon-reload
    lsblk -lno NAME,TYPE,SIZE,LABEL
    rpm -q postgresql16-server nginx-core pgbackrest k3s-selinux || :
    cd "$release"
    ./ops/install.sh --init "$id" "$profile"
    date -u
    exit
fi

[[ $(cat /etc/recon/instance) == "$id" && $(cat /etc/recon/installed) == "$version" ]]
[[ $(cat /etc/recon/profile) == "$profile" ]]
if [[ $stage == resume ]]; then
    [[ $(cat /proc/sys/kernel/random/boot_id) != "$(cat /root/lab-input/prior-boot)" ]]
    for ((i=0; i<75; i++)); do
        if [[ $(systemctl show recon-recover -p ActiveState --value) == inactive &&
              $(systemctl show recon-recover -p Result --value) == success &&
              -n $(systemctl show recon-recover -p ExecMainExitTimestamp --value) ]] &&
           curl -fsS --max-time 8 --cacert /etc/recon/ca.crt -o /dev/null https://127.0.0.1:8443/ops/readyz; then
            echo "Recovery service and portal available at $(date -u +%FT%TZ)"
            break
        fi
        [[ $i != 74 ]]
        sleep 5
    done
fi
# shellcheck source=/dev/null
source /srv/recon/current/ops/common.sh
# A persistent five-minute timer may take a shared lock between the
# caller's preflight and the operation. Retry only the documented refusal
# from lock_instance(), before a change can have any side effect.
change_when_free() (
    local output result attempt remaining deadline=$((SECONDS + 1200))
    output=$(mktemp /run/recon-lab-lock.XXXXXXXX)
    trap 'unlink "$output"' EXIT
    for attempt in 1 2 3 4 5; do
        remaining=$((deadline - SECONDS))
        if (( remaining <= 0 )) || ! flock -w "$remaining" /run/recon-ops.lock true; then
            echo 'BLOCKED unable to acquire maintenance lock within lab wait budget' >&2
            return 3
        fi
        if "$@" >"$output" 2>&1; then cat "$output"; return 0; else result=$?; fi
        cat "$output" >&2
        if [[ $result != 3 || $(tail -n1 "$output") != 'BLOCKED another operation in progress' ]]; then
            return "$result"
        fi
        if (( attempt < 5 )); then echo "Waiting for active maintenance after contention $attempt"; fi
    done
    return 3
)
# Cross-check the immutable backup referenced by this TEST change. The
# independent timer can advance latest immediately after the gate opens.
approved_backup(){
    [[ -f $RELEASE_ROOT/deploy/backup/register.sql ]] || return 0
    local change=$1 label=$1 values point epoch registered
    [[ $change =~ ^QA_(ACTIVATE|RESUME|MIGRATED|OPEN_NEXT|BACK|RETURN|CUTOVER)$ ]]
    if [[ $change == QA_ACTIVATE && $node == recon-new ]]; then label=QA_REPLACEMENT; fi
    values=$(python3 - "$change" "$id" "$version" <<'PY'
from pathlib import Path
import json
import re
import sys
change,instance,version=sys.argv[1:]
approval=json.loads((Path("/etc/recon/changes")/(change+".json")).read_bytes())
name=approval["backup"]
if (not re.fullmatch(r"recon_[0-9]{8}T[0-9]{6}Z",name) or approval["change"]!=change or
        approval["instance"]!=instance or approval["test_only"] is not True or approval["to_version"]!=version):
    raise SystemExit("inconsistent TEST approval")
point=json.loads((Path("/mnt/recon-backup/points")/name/"point.json").read_bytes())
if (point["name"]!=name or point["instance"]!=instance or point["release"]!=version or
        type(point["epoch"]) is not int or not 0<point["epoch"]<=point["created"]):
    raise SystemExit("inconsistent TEST point")
print(name,point["epoch"])
PY
    )
    read -r point epoch <<<"$values"
    [[ $point =~ ^recon_[0-9]{8}T[0-9]{6}Z$ && $epoch =~ ^[1-9][0-9]{9}$ ]]
    registered=$(sql_read "select floor(extract(epoch from created_at))::bigint from recovery_point
        where instance_id='$id' and release_version='$version' and point_key='$point'
          and marker_at=to_timestamp($epoch)")
    if [[ ! $registered =~ ^[1-9][0-9]{9}$ ]] || ((registered < epoch)); then block 'backup registration mismatch'; fi
    echo "Guest approved backup $label $version WAL epoch $epoch registered $registered"
}
if [[ $stage == hold-evidence || $stage == release-evidence ]]; then
    [[ $(sql_admin 'select id,mode from scope') == 'TEST01|TEST' && $(sql_read 'select count(*) from receipt') == 2 ]]
    tool=$RELEASE_ROOT/ops/evidence-hold.sh
    if [[ $stage == hold-evidence ]]; then
        [[ $node == recon-check && ! -e /etc/recon/incident-review.pub ]]
        install -m0600 /root/preservation/incident-review.pub /etc/recon/
        install -m0600 /root/preservation/QA_HOLD.json{,.sig} /etc/recon/changes/
        change_when_free "$tool" --hold "$id" TEST01 QA_HOLD | grep -Fx HELD
        change_when_free "$tool" --hold "$id" TEST01 QA_HOLD | grep -Fx RECORDED
        "$tool" --list "$id" | grep -q '^TEST01|QA_HOLD|'
        [[ $(sql_read 'select count(*) from active_evidence_hold') == 1 &&
           $(sql_read "select count(*) from evidence_hold where change_id='QA_HOLD' and instance_id='$id'") == 1 ]]
        echo 'Source TEST preservation recorded exactly once'
    else
        [[ $node == recon-new && $(sql_read 'select frozen from system_gate') == t ]]
        cmp /root/preservation/incident-review.pub /etc/recon/incident-review.pub
        install -m0600 /root/preservation/QA_RELEASE.json{,.sig} /etc/recon/changes/
        "$tool" --list "$id" | grep -q '^TEST01|QA_HOLD|'
        [[ $(sql_read "select count(*) from evidence_hold where change_id='QA_HOLD' and instance_id<>'$id'") == 1 ]]
        change_when_free "$tool" --release "$id" TEST01 QA_HOLD QA_RELEASE | grep -Fx RELEASED
        [[ $(sql_read 'select count(*) from active_evidence_hold') == 0 &&
           $(sql_read "select count(*) from evidence_hold where releases='QA_HOLD' and instance_id='$id'") == 1 &&
           $(sql_read 'select frozen from system_gate') == t ]]
        echo 'Replacement TEST preservation verified and independently released while frozen'
    fi
    exit
fi
if [[ $stage == bind ]]; then
    [[ $(sql_admin 'select count(*) from principal') == 0 && $(sql_read 'select frozen from system_gate') == t ]]
    [[ ! -e /etc/recon/output-owner && ! -e /etc/recon/incident-review.pub && ! -e /root/lab-input/seed ]]
    install -m0600 /root/replacement/incident-review.pub /etc/recon/
    install -m0600 /root/replacement/QA_REBUILD.json{,.sig,.review} /etc/recon/changes/
    change_when_free "$RELEASE_ROOT/ops/rebuild.sh" --apply "$id" QA_REBUILD
    exit
fi
if [[ $stage == activate ]]; then
    [[ $(sql_admin 'select count(*) from principal') == 0 && $(sql_read 'select frozen from system_gate') == t ]]
    trap 'rm -f /root/lab-input/seed/bootstrap.json' EXIT
    change_when_free "$RELEASE_ROOT/ops/bootstrap.sh" --apply "$id" /root/lab-input/seed/bootstrap.json
fi
# After the forward change, the extra TEST identity remains in the database
# even after its last grant has been removed. Never accept it in a normal run.
if [[ $stage == enroll || $stage == rotate || $stage == revoked || ${5:-} == after-revocation ]]; then
    [[ $node == recon-check && -f /var/lib/recon/changes/QA_FORWARD/complete &&
       $(tail -n1 /var/lib/recon/changes/QA_MIGRATED/stages) == *" ACTIVE $id" ]] ||
        block 'migrated TEST guest required for the account exercise'
fi
# shellcheck source=/dev/null
source /root/lab-input/roster.sh
roster=$(guest_roster_sql "$stage" "${5:-}")
[[ $(sql_admin "$roster") == t ]] || block 'unexpected TEST roster or enrollment history for this stage'

fixture(){
    local day=$1 rows=$2 mode=$3 tmp=$4
    local dest="$tmp/$day"
    "$RELEASE_ROOT/recon-load" -input "$tmp/source-$day" -scope TEST01 -business-date "$day" -mode "$mode" -rows "$rows" -parts 4
    mkdir -m0755 "$dest"
    for side in A B; do
        mkdir -m0755 "$dest/$side"
        mv -T "$tmp/source-$day/$side" "$dest/$side/1"
        chown -R root:10001 "$dest/$side/1"
        chmod 0750 "$dest/$side/1"
        chmod 0440 "$dest/$side/1"/*
        sha256sum "$dest/$side/1/manifest.json" | awk -v day="$day" -v side="$side" -v rows="$rows" '{print day,side,rows,$1}'
    done
    rmdir "$tmp/source-$day"
    if selinuxenabled; then chcon -R --reference=/srv/recon/inbox "$dest"; fi
    sync -f "$dest"
}

interrupt_worker(){
assert_instance "$id"
[[ $(sql_admin 'select id,mode from scope') == 'TEST01|TEST' && $(sql_read 'select frozen from system_gate') == f ]]
[[ $(sql_read 'select count(*) from batch') == 2 && $(sql_read 'select count(*) from receipt') == 2 ]]
[[ $(sql_admin "select count(*) from config_version where state='APPROVED'") == 2 ]]
[[ $(sql_admin "select config->'calendar'->>'2026-12-19',config->'calendar'->>'2026-12-20' from rule_version order by id desc limit 1") == "OPEN|OPEN" ]]
root=/srv/recon/inbox/TEST01
[[ ! -e $root && ! -L $root ]]
install -d -m0755 "$root"
if selinuxenabled; then chcon --reference=/srv/recon/inbox "$root"; fi
tmp=$(mktemp -d -p /srv/recon/inbox .qa-pending.XXXXXX)
fixture 2026-12-19 30000 all "$tmp"
fixture 2026-12-20 1200 match "$tmp"
echo "prepared $(date -u +%FT%TZ)"
sql_admin "select count(*),count(distinct report_id) from delivery; select count(*) from receipt; select id,state from report order by 1"
mv -T "$tmp/2026-12-19" "$root/2026-12-19"
sync -f "$root"
echo "first pair sealed $(date -u +%FT%TZ)"
for ((i=0;i<190;i++));do
    running=$(sql_read "select a.id,a.fence_token,a.state,a.progress,extract(epoch from a.lease_until)::bigint from attempt a join batch b on b.id=a.batch_id where b.business_date='2026-12-19' order by a.id desc limit 1")
    if [[ -n $running ]];then
        echo "$running"
        [[ $running == *'|RUNNING|'* ]] || exit 4
        progress=$(cut -d '|' -f4 <<<"$running")
        if ((progress>0 && progress<30000)); then break; fi
    fi
    sleep 1
done
[[ $running =~ ^[1-9][0-9]*[|]1[|]RUNNING[|][1-9][0-9]*[|][0-9]+$ ]]
python3 - "$id" <<'PY'
from pathlib import Path
import sys,signal,os
instance=sys.argv[1].encode()
found=[]
for p in Path('/proc').glob('[0-9]*/cmdline'):
    try:
        if p.read_bytes().split(b'\0')[:2]!=[b'/recon',b'worker']:continue
        fd=os.pidfd_open(int(p.parent.name))
        if b'RECON_INSTANCE='+instance not in (p.parent/'environ').read_bytes().split(b'\0'):
            raise SystemExit("wrong worker instance")
        if b'kubepods' not in (p.parent/'cgroup').read_bytes() or p.parent.stat().st_uid!=10001:
            raise SystemExit("wrong worker cgroup or uid")
        found.append(fd)
    except (FileNotFoundError,ProcessLookupError):pass
if len(found)!=1: raise SystemExit("expected one running worker")
signal.pidfd_send_signal(found[0],signal.SIGKILL)
print('abrupt stop limited to the one TEST worker inside QEMU')
PY
mv -T "$tmp/2026-12-20" "$root/2026-12-20"
rmdir "$tmp"
sync -f "$root"
echo "missed pair sealed $(date -u +%FT%TZ)"
cat /proc/sys/kernel/random/boot_id >/root/lab-input/prior-boot
echo "Old boot $(cat /root/lab-input/prior-boot)"
}

if [[ $stage == reopen ]]; then
    [[ $(sql_read "select frozen,reason from system_gate") == 't|REBUILT' &&
       -s /var/lib/recon/changes/QA_REBUILD/first-replacement-point &&
       ! -e /etc/recon/rebuilding && ! -e /etc/recon/output-owner ]]
    stage=activate
fi
case "$stage" in
    enroll|rotate|revoked)
        # shellcheck source=/dev/null
        source /root/lab-input/accounts.sh
        ;;
    change)
        # shellcheck source=/dev/null
        source /root/lab-input/upgrade.sh
        ;;
    next-batches)
        [[ $(sql_read "select frozen,reason from system_gate") == 'f|open' &&
           $(sql_read "select count(*) from receipt") == 2 && ! -e /srv/recon/inbox/TEST01 ]]
        root=/srv/recon/inbox/TEST01
        install -d -m0755 "$root"
        if selinuxenabled; then chcon --reference=/srv/recon/inbox "$root"; fi
        tmp=$(mktemp -d -p /srv/recon/inbox .qa-pending.XXXXXXXX)
        fixture 2026-12-19 30000 all "$tmp"
        fixture 2026-12-20 1200 match "$tmp"
        mv -T "$tmp/2026-12-19" "$root/2026-12-19"
        mv -T "$tmp/2026-12-20" "$root/2026-12-20"
        rmdir "$tmp"
        sync -f "$root"
        ;;
    interrupt) interrupt_worker ;;
    pressure)
        assert_instance "$id"
        [[ $(sql_read 'select count(*) from batch') == 4 && $(sql_read 'select count(*) from receipt') == 2 ]]
        [[ $(sql_admin "select config->'calendar'->>'2026-12-21' from rule_version order by id desc limit 1") == OPEN ]]
        tmp=$(mktemp -d -p /srv/recon/inbox .qa-pending.XXXXXX)
        fixture 2026-12-21 1200 match "$tmp"
        python3 -IBu /root/lab-input/pressure.py "$id" "$tmp/2026-12-21"
        rmdir "$tmp"
        ;;
    reboot)
        [[ $(cat /root/lab-input/prior-boot) == "$(cat /proc/sys/kernel/random/boot_id)" ]]
        echo "QEMU reboot requested $(date -u +%FT%TZ)"
        systemctl reboot --no-block
        ;;
    recovered)
        gate=$(sql_read "select boot_id,frozen,version from system_gate")
        change_when_free "$RELEASE_ROOT/ops/recover-boot.sh" --resume "$id" QA_RESUME
        [[ $gate == "$(sql_read "select boot_id,frozen,version from system_gate")" ]]
        sql_admin "select b.business_date,a.state,a.fence_token,a.progress,
            (select count(*) from candidate c where c.attempt_id=a.id)
            from attempt a join batch b on b.id=a.batch_id order by a.id"
        [[ $(sql_admin "select count(*) from attempt where state='LEASE_LOST' and progress>0 and progress<30000") == 1 ]]
        [[ $(sql_admin "select count(*) from attempt a join candidate c on c.attempt_id=a.id where a.state<>'SUCCEEDED'") == 0 ]]
        [[ $(sql_admin "select count(*) from attempt a join batch b on b.id=a.batch_id where a.state='SUCCEEDED' and a.progress=30000 and a.fence_token=2 and b.business_date='2026-12-19'") == 1 ]]
        [[ $(sql_read "select count(*),count(*) filter(where state='REVIEW_PENDING') from batch") == '4|2' ]]
        [[ $(sql_read "select count(*) from receipt") == 2 && $(sql_read "select count(*) from report") == 2 ]]
        [[ $(sql_read "select count(*) from outbox where state='SENT'") == 2 ]]
        ;;
    activate|resume)
        if [[ $stage == resume ]]; then
            [[ $(cat /etc/recon/output-owner) == "$id" ]]
            [[ $(sql_read 'select boot_id from system_gate') == "$(cat /root/lab-input/prior-boot)" ]]
            [[ $(sql_read "select count(*) from attempt where state='RUNNING' and lease_until<clock_timestamp()") == 1 ]]
            "$RELEASE_ROOT/ops/recover-boot.sh" --check
        else
            [[ ! -e /etc/recon/output-owner ]]
            install -m0600 /etc/recon/instance /etc/recon/output-owner
        fi
        # Request the installed first backup after seed import. A calendar
        # timer may be almost five minutes away on a newly installed host.
        if [[ $stage == activate && ! -s /mnt/recon-backup/latest ]]; then
            systemctl start --no-block recon-backup.service
        fi
        for ((i=0;i<450;i++)); do
            if [[ -s /mnt/recon-backup/latest && $(systemctl show recon-backup.service -p ActiveState --value) == inactive ]]; then
                break
            fi
            sleep 4
        done
        [[ -s /mnt/recon-backup/latest ]]
        python3 - "$id" "$version" "$stage" <<'PY'
from pathlib import Path
import datetime as dt
import json
import sys
now = dt.datetime.now(dt.timezone.utc)
instance, version, action = sys.argv[1:]
change = "QA_" + action.upper()
fixture = dict(test_only=True, instance=instance, change=change, actions=[action],
               approved=True, from_version=version, to_version=version,
               backup=Path("/mnt/recon-backup/latest").read_text().strip(),
               operator="QA_AUTOMATED_OPERATOR", reviewer="QA_AUTOMATED_REVIEW_FIXTURE",
               reason="Isolated TEST only. No human signature or production authority.",
               starts=(now-dt.timedelta(seconds=2)).isoformat(), expires=(now+dt.timedelta(minutes=45)).isoformat())
with Path("/etc/recon/changes", change + ".json").open("x") as f:
    json.dump(fixture, f)
PY
        if [[ $stage == activate ]]; then
            change_when_free "$RELEASE_ROOT/ops/cutover.sh" --activate "$id" QA_ACTIVATE
            approved_backup QA_ACTIVATE
        else
            change_when_free "$RELEASE_ROOT/ops/recover-boot.sh" --resume "$id" QA_RESUME
            approved_backup QA_RESUME
        fi
        ;;
    verify)
        if [[ -f /media/recon-next/recon-ops-$version-linux-amd64/version ]]; then
            release=/media/recon-next/recon-ops-$version-linux-amd64
        fi
        date -u
        [[ $(sql_admin "select count(*) from receipt") == 2 ]]
        [[ $(sql_admin "select count(*) from report where state='CURRENT'") == 1 ]]
        [[ $(sql_admin "select count(*) from case_work where state='DISAPPEARED'") == 2 ]]
        sql_admin "select state,count(*) from report group by state; select state,count(*) from outbox group by state"
        [[ -s /etc/rancher/k3s/registries.yaml ]]
        grep -q -- '--disable-default-registry-endpoint' /etc/systemd/system/k3s.service
        python3 - <<'PY'
from pathlib import Path
import re
import subprocess
log = Path("/var/lib/rancher/k3s/agent/containerd/containerd.log")
journal = subprocess.check_output(["journalctl", "-u", "k3s", "-b", "--no-pager"])
external = re.compile(rb"(?:https?://|lookup )(?:[a-z0-9-]+[.])*(?:docker[.]io|quay[.]io|docker[.]com|"
                      rb"registry[.]k8s[.]io|rancher[.]io|ghcr[.]io|gcr[.]io)(?:$|[\\/\" :])", re.I)
for source, data in [("k3s", journal), ("containerd", log.read_bytes())]:
    if not data or external.search(data):
        raise SystemExit("Missing log or external registry request in " + source)
    print(source, len(data.splitlines()), "log lines, no external registry requests detected")
PY
        export RECON_ISOLATED_INSTANCE=$id OFFLINE_PACKAGE=$release
        "$RELEASE_ROOT/ops/verify-offline.sh" "$profile"
        "$RELEASE_ROOT/ops/entry-check.sh"
        ;;
    logs)
        kn logs --all-containers -l 'app in (worker,dispatch,scan,api,db,portal)' --tail=-1 --prefix=true
        logs=/var/lib/recon/nginx
        if [[ -d $logs/logs ]]; then logs=$logs/logs; fi
        cat "$logs"/{access,error}.log
        for file in "$logs"/*.log.*; do
            [[ -f $file && ! -L $file ]] || continue
            if [[ $file == *.gz ]]; then gzip -cd "$file"; else cat "$file"; fi
        done
        journalctl -u recon-nginx -u recon-backup -u recon-recover -u recon-watchdog --no-pager
        ;;
    browser-failure)
        # Never return URLs, raw error messages, identifiers or request bodies.
        logs=/var/lib/recon/nginx
        if [[ -d $logs/logs ]]; then logs=$logs/logs; fi
        python3 - "$logs/access.log" <<'PY'
from pathlib import Path
from collections import deque
import re
import sys
with Path(sys.argv[1]).open("rb") as f:
    for line in deque(f,64):
        parts=line.split()
        if (len(parts)==7 and parts[2] in (b"GET",b"POST",b"DELETE",b"PUT") and
                re.fullmatch(rb"[1-5][0-9]{2}",parts[3]) and
                re.fullmatch(rb"[1-5][0-9]{2}|-",parts[4]) and
                all(re.fullmatch(rb"\d{1,5}\.\d{3}|-",x) for x in parts[5:])):
            print("Guest method, entry and upstream status, elapsed and upstream seconds",b" ".join(parts[2:]).decode("ascii"))
PY
        kn logs deploy/api --since=15m --tail=500 --limit-bytes=1048576 2>/dev/null |
            python3 -IB /root/lab-input/diagnostics.py api || echo 'Guest API sample unavailable'
        kn get pods -l 'app in (worker,dispatch,scan,api,db,portal)' -o json 2>/dev/null |
            python3 -IB /root/lab-input/diagnostics.py pods || echo 'Guest pod sample unavailable'
        sql_admin "select 'Guest DB connections, blocked, idle transaction, rollbacks, deadlocks',
           (select count(*) from pg_stat_activity where datname=current_database()),
           (select count(*) from pg_stat_activity where datname=current_database() and wait_event_type='Lock'),
           (select count(*) from pg_stat_activity where datname=current_database() and state like 'idle in transaction%'),
           xact_rollback,deadlocks from pg_stat_database where datname=current_database()"
        sql_admin "select 'Guest login, denial, configuration, reports, receipts',
           (select count(*) from audit_event where action='LOGIN'),
           (select count(*) from audit_event where action='LOGIN_DENIED'),
           (select count(*) from config_version),(select count(*) from report),(select count(*) from receipt)"
        ;;
    handover)
        # Older retained packages predate the read-only inventory command.
        grep -q '^handover-info:' "$RELEASE_ROOT/ops.mk" || exit 0
        [[ $(cat /etc/recon/installed) == "$version" &&
           $(sql_admin 'select id,mode from scope') == 'TEST01|TEST' &&
           $(sql_read 'select count(*) from receipt') == 2 ]]
        point=$(cat /mnt/recon-backup/latest)
        [[ $point =~ ^recon_[0-9]{8}T[0-9]{6}Z$ ]]
        documents=$("$RELEASE_ROOT/ops/handover.sh" --local)
        [[ $documents =~ ^handover\ files\ present\ 27\ inventory\ ([0-9a-f]{64})$ ]]
        inventory=${BASH_REMATCH[1]}
        summary=$(RECON_HANDOVER_POINT="$point" "$RELEASE_ROOT/ops/handover.sh" --info)
        manifest=$(sha256sum "$RELEASE_ROOT/CHECKSUMS" | cut -d' ' -f1)
        backup=$(sha256sum "/mnt/recon-backup/points/$point/CHECKSUMS" | cut -d' ' -f1)
        for expected in "instance=$id release=$version backup_point=$point" \
                        "release_sha256=$manifest" "inventory_sha256=$inventory" "point_sha256=$backup"; do
            [[ $(grep -Fxc "$expected" <<<"$summary") == 1 ]]
        done
        echo "Guest handover checked 27 files $version $manifest"
        ;;
    rotation)
        # This destructive log rollover is restricted to the disposable TEST
        # guest above, after its log privacy check and before shutdown.
        [[ -f $RELEASE_ROOT/deploy/systemd/recon-logrotate.timer ]] || exit 0
        # The probe role deliberately cannot inspect tenant configuration.
        # Require exactly the seeded TEST scope, including on a reinstallation.
        [[ $(getenforce) == Enforcing && $(sql_admin 'select id,mode from scope') == 'TEST01|TEST' ]]
        systemctl is-active --quiet recon-logrotate.timer
        systemctl start recon-logrotate.service
        [[ $(systemctl show recon-logrotate.service -p Result --value) == success ]]
        logs=/var/lib/recon/nginx/logs
        policy=/etc/logrotate.d/recon-nginx
        cmp "$RELEASE_ROOT/deploy/nginx/logrotate" "$policy"
        [[ $(stat -c %C "$logs") == *:httpd_log_t:* ]]
        marker=rotation_$(cat /proc/sys/kernel/random/uuid)
        probe(){
            curl --noproxy '*' -fsS --max-time 12 --cacert /etc/recon/ca.crt \
                -H "X-Request-ID: ${marker}_$1" -o /dev/null https://127.0.0.1:8443/ops/readyz
        }
        probe before
        original=$(stat -c %i "$logs/access.log")
        systemd-run --wait --collect --quiet --property=ProtectSystem=full \
            --property=ProtectHome=yes --property=PrivateTmp=yes --property=RestrictAddressFamilies=AF_UNIX \
            /usr/sbin/logrotate -f --wait-for-state-lock "$policy"
        [[ $(stat -c %i "$logs/access.log.1") == "$original" &&
           $(stat -c %i "$logs/access.log") != "$original" &&
           $(stat -c '%a:%U:%G' "$logs/access.log") == 600:nginx:nginx &&
           $(stat -c %C "$logs/access.log") == *:httpd_log_t:* ]]
        for ((i=1;i<=24;i++)); do
            probe "$i"
            if grep -Fq " ${marker}_$i GET 200 200 " "$logs/access.log"; then break; fi
            sleep 1
        done
        ((i<=24))
        [[ $(grep -Fc " ${marker}_before GET 200 200 " "$logs/access.log.1") == 1 ]]
        for ((n=1;n<=i;n++)); do
            [[ $(grep -Fhc " ${marker}_$n GET 200 200 " "$logs/access.log"{,.1} | awk '{n+=$1} END {print n}' ) == 1 ]]
        done
        echo "Guest entry rotation verified. Enforcing, httpd_log_t, mode 0600, $((i+1)) TLS probes accounted for"
        ;;
    monitor)
        [[ $profile == standard ]]
        assert_instance "$id"
        [[ $(sql_read 'select count(*) from receipt') == 2 && $(sql_read 'select frozen from system_gate') == f ]]
        [[ $(sql_read "select count(*) from batch where state in ('QUEUED','RUNNING')") == 0 ]]
        [[ $(kn get deploy api -o jsonpath='{.status.readyReplicas}') == 1 ]]
        kn exec deploy/prometheus -- promtool check config /config/prometheus.yml
        kn exec deploy/alertmanager -- amtool check-config /config/alertmanager.yml
        check_scrape(){
            python3 -IBu - "$1" <<'PY'
import json
import runpy
import subprocess
import sys
def read(controller, url):
    args = ["/usr/local/bin/k3s","kubectl","--kubeconfig=/etc/rancher/k3s/k3s.yaml",
            "--request-timeout=30s","-n","recon","exec","deploy/"+controller,"--",
            "wget","-q","-T","5","-O","-","http://127.0.0.1:"+url]
    try:
        return json.loads(subprocess.check_output(args,timeout=45))
    except (subprocess.CalledProcessError,subprocess.TimeoutExpired,json.JSONDecodeError):
        return None
runpy.run_path("/root/lab-input/monitoring.py")["until"](
    "prometheus","alertmanager",sys.argv[1]=="up",read=read,timeout=285)
PY
        }
        check_scrape up
        trap 'kn scale deployment/api --replicas=1' EXIT
        kn scale deployment/api --current-replicas=1 --replicas=0
        check_scrape down
        kn scale deployment/api --current-replicas=0 --replicas=1
        kn rollout status deployment/api --timeout=180s
        trap - EXIT
        check_scrape up
        [[ $(sql_read 'select count(*) from receipt') == 2 && $(sql_read 'select count(*) from report') == 2 ]]
        "$RELEASE_ROOT/ops/verify.sh" --wait
        python3 "$RELEASE_ROOT/ops/runtime.py" active
        echo 'PASS standard K3s scrape, ApiDown, alert resolution and original reports'
        ;;
    reinstall)
        snapshot(){
            {
                sql_admin "select system_identifier from pg_control_system();
                    select * from system_gate;
                    select id,mode,version,enabled,rule_id from scope order by id;
                    select username,hash from principal order by username;
                    select scope_id,watermark from scan_cursor order by scope_id;
                    select count(*) from input_manifest;
                    select count(*) from input_file;
                    select count(*) from approval;"
                sql_read "$(cat /srv/recon/current/deploy/backup/book.sql)"
                sha256sum /etc/recon/{instance,installed,volumes,profile,ca.crt,portal.crt,portal.key,credentials/*}
                kn get secret database migration application -o jsonpath='{.items[*].metadata.uid}'
                kn get cronjob scan -o jsonpath='{.metadata.uid}:{.spec.suspend}'
                kn get pvc -o jsonpath='{.items[*].metadata.uid}'
            } | sha256sum
        }
        date -u
        snapshot >/root/lab-input/first
        change_when_free "$release/ops/install.sh" --init "$id" "$profile"
        snapshot >/root/lab-input/second
        cmp /root/lab-input/{first,second}
        echo "Database identity, gate, users, credentials, watermark, tasks, reports, receipts, PVC, Secret and CronJob unchanged"
        date -u
        ;;
    shutdown)
        systemctl poweroff --no-block
        ;;
    *) exit 2 ;;
esac
