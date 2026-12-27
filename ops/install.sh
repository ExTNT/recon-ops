#!/usr/bin/env bash
# Explicit first-install only. Other states are observed, never adopted or wiped.
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "$0")/common.sh"
instance=${2:-}
profile=${3:-compact}
[[ $profile == compact || $profile == standard ]] || block 'profile'
echo "profile=$profile root=/srv/recon config=/etc/recon backup=/mnt/recon-backup portal=https://127.0.0.1:8443/ops/"
if [[ ${1:-} != --init || $# != 3 ]]; then
    "$RELEASE_ROOT/ops/preflight.sh" || :
    block 'dry-run only. Read runbooks/install.md, then use --init INSTANCE compact|standard'
fi
require_root
instance_id "$instance"
lock_instance
version=$(cat "$RELEASE_ROOT/version")
release_id "$version"
python3 "$RELEASE_ROOT/ops/release.py" verify "$RELEASE_ROOT" "$version"
if [[ -e /etc/recon/instance ]]; then
    assert_instance "$instance"
    [[ -f /etc/recon/installed && $(cat /etc/recon/installed) == "$version" ]] || block 'existing instance requires recovery or upgrade'
    [[ $(cat /etc/recon/profile) == "$profile" ]] || block 'existing profile mismatch'
    cmp "$RELEASE_ROOT/CHECKSUMS" /srv/recon/current/CHECKSUMS || block 'release collision'
    python3 "$RELEASE_ROOT/ops/release.py" verify /srv/recon/current "$version"
    python3 "$RELEASE_ROOT/ops/runtime.py" observe
    "$RELEASE_ROOT/ops/verify.sh"
    exit
fi
for path in /srv/recon/current /etc/systemd/system/k3s.service.d /etc/recon/installed /etc/recon/node /etc/recon/namespace-uid /etc/recon/volumes /etc/rancher/k3s /var/lib/rancher/k3s /usr/local/bin/k3s /etc/systemd/system/k3s.service /etc/recon/credentials /srv/recon/pgdata/data /srv/recon/pgdata/.init-consumed /srv/recon/pgdata/.allow-init /mnt/recon-backup/pg; do
    [[ ! -e $path && ! -L $path ]] || block "existing installation or data at $path"
done
command -v k3s >/dev/null && block 'existing K3s'
# Validate the packaged binary before reserving the instance or touching the data volumes.
verify_k3s_binary "$RELEASE_ROOT/k3s"
[[ $(uname -m) == x86_64 && -d /run/systemd/system && $(timedatectl show -p NTPSynchronized --value) == yes ]] || block 'host architecture, systemd or clock'
if ! grep -qx 'ID=fedora' /etc/os-release || ! grep -qx 'VERSION_ID=44' /etc/os-release; then block 'Fedora 44 required'; fi
for path in /srv/recon/{pgdata,reports,archive,uploads,work} /mnt/recon-backup; do
    leftover=$(find "$path" -mindepth 1 -maxdepth 1 ! -name .recon-instance ! -name lost+found -print -quit)
    [[ -z $leftover ]] || block "$path not empty"
done
[[ -d /etc/recon && ! -L /etc/recon && -f /etc/recon/portal.key && -f /etc/recon/portal.crt && -f /etc/recon/ca.crt ]] || block 'TLS materials required'
openssl verify -CAfile /etc/recon/ca.crt -verify_ip 127.0.0.1 /etc/recon/portal.crt
ports=$(ss -lntH '( sport = :6443 or sport = :8443 )')
[[ -z $ports ]] || block 'occupied port'
"$RELEASE_ROOT/ops/check-volumes.sh" "$instance" prepare >/dev/null
if [[ $profile == standard ]]; then
    (( $(nproc) >= 8 && $(awk '/MemTotal/{print $2}' /proc/meminfo) >= 15000000 )) || block 'standard resources'
else
    (( $(nproc) >= 4 && $(awk '/MemTotal/{print $2}' /proc/meminfo) >= 7500000 )) || block 'compact resources'
fi
release=/srv/recon/releases/$version
[[ ! -e $release ]] || block 'release path exists'
[[ -f /etc/recon/recovery.age ]] || block "public key for recovery required"
for f in /etc/recon/{portal.key,portal.crt,ca.crt,recovery.age}; do
    [[ -f $f && ! -L $f && $(stat -c %u "$f") == 0 ]] || block "unsafe file $f"
done
[[ $(realpath -m "$release") == "$release" && $(realpath -m /var/lib/recon) == /var/lib/recon ]] || block 'unsafe release/state directory'
openssl x509 -noout -checkend 86400 -in /etc/recon/portal.crt
diff <(openssl x509 -in /etc/recon/portal.crt -pubkey -noout) <(openssl pkey -in /etc/recon/portal.key -pubout -passin pass:)
# Resolve only the tools we use from signed local media. Run before reserving a new identity.
python3 -B "$RELEASE_ROOT/ops/rpms.py" install "$RELEASE_ROOT/rpms"
for cmd in nginx rsync sqlite3 curl pgbackrest age logrotate selinuxenabled semanage semodule restorecon matchpathcon; do command -v "$cmd" >/dev/null || block "missing RPM $cmd"; done
python3 -c 'import yaml'
install -d /srv/recon/releases /etc/recon/changes /var/lib/recon
chmod 0755 /var/lib/recon /srv/recon/releases
cp -a --no-preserve=context,xattr "$RELEASE_ROOT" "$release"
chmod -R a+rX,go-w "$release"
chown -R root:root "$release"
ln -s "$release" /srv/recon/current
printf '%s\n' "$instance" >/etc/recon/instance
printf '%s\n' "$profile" >/etc/recon/profile
"$RELEASE_ROOT/ops/check-volumes.sh" "$instance" prepare >/etc/recon/volumes
install -m 0644 /etc/recon/ca.crt /etc/recon-ca.crt
install -m 0644 /etc/recon/instance /etc/recon-id
install -d -o nginx -g nginx -m 0700 /var/lib/recon/nginx
selinux=()
if selinuxenabled; then
    selinux=(--selinux)
    # ISO media and removable drives may carry labels unsuitable for systemd.
    # Label only this release and the verified empty volumes, never their contents.
    semanage import -f "$release/deploy/selinux/contexts"
    semodule -i "$release/deploy/selinux/recon_nginx.cil"
    restorecon -RF "$release" /var/lib/recon/nginx
    restorecon -F /etc/recon /etc/recon/{portal.key,portal.crt,ca.crt}
    while read -r _ mount_path _; do
        restorecon -F "$mount_path" "$mount_path/.recon-instance"
    done <"$release/deploy/storage/volumes.tsv"
    matchpathcon -V "$release/ops/volume-guard.sh" /var/lib/recon/nginx
fi
chgrp nginx /etc/recon /etc/recon/{portal.key,portal.crt,ca.crt}
chmod 0710 /etc/recon
chmod 0640 /etc/recon/{portal.key,portal.crt,ca.crt}
install -d -o 999 -g 999 -m 0700 /mnt/recon-backup/pg
cp /etc/recon/instance /srv/recon/pgdata/.allow-init
chown 999:999 /srv/recon/pgdata/.allow-init
install -d /var/lib/rancher/k3s/agent/images /etc/systemd/system/k3s.service.d /etc/rancher/k3s
install -m 0600 "$release/deploy/k3s/registries.yaml" /etc/rancher/k3s/registries.yaml
install -m 0755 "$release/k3s" /usr/local/bin/k3s
if ((${#selinux[@]})); then restorecon -F /usr/local/bin/k3s /srv/recon/pgdata/.allow-init /mnt/recon-backup/pg; fi
install -m 0600 "$release/k3s-airgap-images-amd64.tar.zst" /var/lib/rancher/k3s/agent/images/
install -m 0644 "$release/deploy/systemd/k3s-volumes.conf" /etc/systemd/system/k3s.service.d/volumes.conf
INSTALL_K3S_SKIP_DOWNLOAD=true INSTALL_K3S_SKIP_SELINUX_RPM=true sh "$release/install.sh" server "${selinux[@]}" --disable-default-registry-endpoint --secrets-encryption --disable=traefik,servicelb,local-storage --write-kubeconfig-mode=600 9>&-
# A newly started API server can be ready before the kubelet registers its Node.
for ((attempt=1;attempt<=30;attempt++)); do
    if nodes=$(kc get nodes -o name --request-timeout=4s 2>/dev/null) && [[ -n $nodes ]]; then break; fi
    [[ $attempt != 30 ]] || block 'K3s node registration timed out'
    sleep 2
done
kc wait node --all --for=condition=Ready --timeout=80s
node=$(kc get nodes -o jsonpath='{.items[*].metadata.labels.kubernetes\.io/hostname}')
[[ $node =~ ^[a-z0-9.-]+$ ]] || block 'need exactly one node'
printf '%s\n' "$node" >/etc/recon/node
import_images "$release"
stage platform
kc get ns recon -o jsonpath='{.metadata.uid}' >/etc/recon/namespace-uid
python3 "$release/ops/credentials.py"
for name in database migration application; do kn create secret generic "$name" --from-env-file=/etc/recon/credentials/"$name"; done
stage database
kn rollout status statefulset/db --timeout=80s
kn exec db-0 -- pgbackrest --stanza=recon stanza-create
kn exec db-0 -- pgbackrest --stanza=recon check
stage migration
kn wait --for=condition=complete --timeout=80s "job/migrate-${version//./-}"
maintenance "$instance" freeze
stage application
install_units
wait_ready "$instance"
printf '%s\n' "$version" >/etc/recon/installed
systemctl start recon-watchdog.timer recon-backup.timer
echo 'Installed frozen. Bootstrap identities and complete change approval before activation.'
