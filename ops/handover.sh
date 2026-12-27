#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "$0")/common.sh"
cd "$RELEASE_ROOT"
documents=(
    README.md
    docs/{progress,acceptance,acceptance-results,changes,known-limitations,portal,rbac,operations-boundary,commands,data-dictionary,lab-validation,host-inventory}.md
    runbooks/{install,alerts,backup,recovery,failures,change,rollback,handover}.md
    deploy/versions.lock contracts/{openapi.yaml,trades-v1.md} docs/shadow/{baseline.md,ledger.csv}
)
missing=()
for f in "${documents[@]}"; do
    [[ -s $f && -f $f && ! -L $f ]] || missing+=("$f")
done
((${#missing[@]}==0)) || block "missing ${missing[*]}"
inventory=$(sha256sum -- "${documents[@]}" | sha256sum | awk '{print $1}')
printf 'handover files present %d inventory %s\n' "${#documents[@]}" "$inventory"
[[ ${1:-} == --local ]] && exit 0
[[ -n ${RECON_HANDOVER_RECORD:-} && -s ${RECON_HANDOVER_RECORD:-} && -f /etc/recon/handover-review.pub ]] || block 'A26 requires RECON_HANDOVER_RECORD, independent signature and evidence'
require_root
instance=$(cat /etc/recon/instance)
release=$(cat /etc/recon/installed)
instance_id "$instance"
release_id "$release"
[[ $(cat "$RELEASE_ROOT/version") == "$release" && $(realpath -e /srv/recon/current) == "$RELEASE_ROOT" ]] || block 'run from installed release'
[[ $(timedatectl show -p NTPSynchronized --value) == yes ]] || block 'clock'
args=$(python3 "$RELEASE_ROOT/ops/handover.py" "$RECON_HANDOVER_RECORD" "$instance" "$release")
read -r point first second completed <<<"$args"
"$RELEASE_ROOT/ops/check-backup.sh" "$instance"
dir=/mnt/recon-backup/points/$point
[[ $(realpath -e "$dir") == "$dir" ]] || block 'recovery point path'
base=$(python3 "$RELEASE_ROOT/ops/point.py" verify "$dir" "$instance")
kn exec db-0 -- pgbackrest --stanza=recon --output=json info | python3 "$RELEASE_ROOT/ops/point.py" chain "$base"
python3 "$RELEASE_ROOT/ops/point.py" verify-cluster "$dir/k3s.db"
python3 - "$dir/point.json" "$completed" "$release" <<'POINT'
import json,sys
from pathlib import Path
p=json.loads(Path(sys.argv[1]).read_text())
if not 0<p['epoch']<=float(sys.argv[2]) or p['release']!=sys.argv[3]:
    raise SystemExit('BLOCKED incompatible handover point')
POINT
batches=$(kn exec -i db-0 -- psql -XAtq -d recon -U postgres -v ON_ERROR_STOP=1 \
    -v batch_one="$first" -v batch_two="$second" -v mode=PRODUCTION \
    -v release="$release" -v completed="$completed" <"$RELEASE_ROOT/deploy/backup/handover.sql")
[[ $batches == 2 ]] || block 'two completed production batches with delivery receipts required'
echo 'handover signature, inventory and two batches checked, formal acceptance remains external'
