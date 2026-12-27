#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "$0")/common.sh"
cd "$RELEASE_ROOT"
documents=(
    README.md
    docs/{progress,acceptance,acceptance-results,changes,known-limitations,portal,rbac,operations-boundary,commands,data-dictionary,lab-validation,host-inventory}.md
    runbooks/{install,alerts,backup,recovery,failures,change,rollback,handover,receive}.md
    deploy/versions.lock contracts/{openapi.yaml,trades-v1.md} docs/shadow/{baseline.md,ledger.csv}
)
missing=()
for f in "${documents[@]}"; do
    [[ -s $f && -f $f && ! -L $f && $(realpath -e "$f") == "$RELEASE_ROOT/$f" ]] || missing+=("$f")
done
((${#missing[@]}==0)) || block "missing ${missing[*]}"
inventory=$(sha256sum -- "${documents[@]}" | sha256sum | awk '{print $1}')
printf 'handover files present %d inventory %s\n' "${#documents[@]}" "$inventory"
[[ ${1:-} == --local ]] && exit 0
if [[ ${1:-} == --info ]]; then
    point=${RECON_HANDOVER_POINT:-}
    [[ $point =~ ^recon_[0-9]{8}T[0-9]{6}Z$ ]] || block 'specify RECON_HANDOVER_POINT'
    completed=$(date +%s)
else
    [[ $# == 0 && ${RECON_HANDOVER_RECORD:-} == /* && -s ${RECON_HANDOVER_RECORD:-} && -f /etc/recon/handover-review.pub ]] || block 'A26 requires RECON_HANDOVER_RECORD, independent signature and evidence'
fi
require_root
exec 9>/run/recon-ops.lock
flock -n -s 9 || block 'change in progress'
[[ ! -e /etc/recon/rebuilding && ! -L /etc/recon/rebuilding ]] || block 'replacement not complete'
[[ -s /etc/recon/instance && -s /etc/recon/installed ]] || block 'installed instance required'
instance=$(cat /etc/recon/instance)
release=$(cat /etc/recon/installed)
instance_id "$instance"
release_id "$release"
[[ $(cat "$RELEASE_ROOT/version") == "$release" && $(realpath -e /srv/recon/current) == "$RELEASE_ROOT" ]] || block 'run from installed release'
[[ $(timedatectl show -p NTPSynchronized --value) == yes ]] || block 'clock'
if [[ ${1:-} != --info ]]; then
    args=$(python3 "$RELEASE_ROOT/ops/handover.py" "$RECON_HANDOVER_RECORD" "$instance" "$release" "$inventory")
    read -r point first second completed release_hash point_hash <<<"$args"
fi
python3 "$RELEASE_ROOT/ops/release.py" verify "$RELEASE_ROOT" "$release"
"$RELEASE_ROOT/ops/check-backup.sh" "$instance"
dir=/mnt/recon-backup/points/$point
[[ $(realpath -e "$dir") == "$dir" ]] || block 'recovery point path'
base=$(python3 "$RELEASE_ROOT/ops/point.py" verify "$dir" "$instance")
kn exec db-0 -- pgbackrest --stanza=recon --output=json info | python3 "$RELEASE_ROOT/ops/point.py" chain "$base"
python3 "$RELEASE_ROOT/ops/point.py" verify-cluster "$dir/k3s.db"
python3 "$RELEASE_ROOT/ops/handover.py" --check-point "$dir/point.json" "$completed" "$release"
[[ $(sha256sum -- "${documents[@]}" | sha256sum | awk '{print $1}') == "$inventory" ]] || block 'documents changed during handover'
if [[ ${1:-} == --info ]]; then
    echo "instance=$instance release=$release backup_point=$point"
    python3 "$RELEASE_ROOT/ops/handover.py" --info "$point" "$inventory"
    echo 'Checked inventory only. Independent observation and signature still required.'
    exit
fi
[[ $(sha256sum CHECKSUMS | cut -d' ' -f1) == "$release_hash" &&
   $(sha256sum "$dir/CHECKSUMS" | cut -d' ' -f1) == "$point_hash" ]] || block 'signed manifests changed during handover'
batches=$(kn exec -i db-0 -- psql -XAtq -d recon -U postgres -v ON_ERROR_STOP=1 \
    -v batch_one="$first" -v batch_two="$second" -v mode=PRODUCTION \
    -v release="$release" -v completed="$completed" <"$RELEASE_ROOT/deploy/backup/handover.sql")
[[ $batches == 2 ]] || block 'two completed production batches with delivery receipts required'
echo 'handover signature, inventory and two batches checked, formal acceptance remains external'
