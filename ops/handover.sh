#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "$0")/common.sh"
cd "$RELEASE_ROOT"
missing=()
for f in README.md docs/{progress,acceptance,known-limitations,portal}.md runbooks/{install,alerts,backup,recovery,failures,change,rollback,handover}.md deploy/versions.lock docs/shadow/{baseline.md,ledger.csv}; do
    [[ -s $f ]] || missing+=("$f")
done
((${#missing[@]}==0)) || block "missing ${missing[*]}"
echo 'handover files present'
[[ ${1:-} == --local ]] && exit 0
[[ -n ${RECON_HANDOVER_RECORD:-} && -s ${RECON_HANDOVER_RECORD:-} && -f /etc/recon/handover-review.pub ]] || block 'A26 requires RECON_HANDOVER_RECORD, independent signature and evidence'
openssl dgst -sha256 -verify /etc/recon/handover-review.pub -signature "$RECON_HANDOVER_RECORD.sig" "$RECON_HANDOVER_RECORD"
python3 - "$RECON_HANDOVER_RECORD" <<'PY'
import json,sys
from pathlib import Path
e=json.load(open(sys.argv[1]))
fields=['operator','reviewer','completed_at','instance','release','backup_point','boot_review','recovery_test','failure_test','batch_one','batch_two','issues_register']
if not all(e.get(k) for k in fields) or e['operator']==e['reviewer'] or e['batch_one']==e['batch_two']:
    raise SystemExit('BLOCKED incomplete independent record')
if e['instance']!=Path('/etc/recon/instance').read_text().strip() or e['release']!=Path('/etc/recon/installed').read_text().strip():
    raise SystemExit('BLOCKED different release or instance')
print('handover record and signature checked, formal acceptance remains external')
PY
