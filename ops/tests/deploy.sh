#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
command -v kubectl >/dev/null || { echo 'BLOCKED kubectl'; exit 3; }
python3 -B - <<'PYTEST'
import yaml
from pathlib import Path
config = yaml.safe_load(Path("deploy/k3s/registries.yaml").read_text())
assert set(config["mirrors"]) == {"docker.io","*"}
assert all(v == {"endpoint":["https://127.0.0.1:1"]} for v in config["mirrors"].values())
installer=Path("ops/install.sh").read_text()
assert '--disable-default-registry-endpoint' in installer and '--selinux' in installer
assert installer.index('/etc/rancher/k3s/registries.yaml') < installer.index('INSTALL_K3S_SKIP_DOWNLOAD')
PYTEST
for p in compact standard; do
    python3 ops/render.py "$p" test-host sample-inventory 1.0.0-rc.1 | python3 ops/tests/check-deploy.py "$p"
done
if python3 ops/render.py standard bad/name bad/name latest >/dev/null 2>&1; then exit 1; fi
if ops/check-volumes.sh INVALID! 2>/dev/null; then exit 1; fi
# shellcheck source=ops/common.sh
source ops/common.sh
if (verify_k3s_binary deploy/versions.lock) 2>/dev/null; then exit 1; fi
if (verify_k3s_binary "$(command -v bash)") 2>/dev/null; then exit 1; fi
pkg=$(mktemp -d /tmp/recon-e2e-package.XXXXXXXX)
trap 'rm -rf "$pkg"' EXIT
stage_e2e "$pkg"
make --no-print-directory -C "$pkg" -n test-e2e | grep -Fx 'python3 tests/e2e/portal.py'
[[ $(make --no-print-directory -C "$pkg" -n qualify) == 'bash ops/qualify.sh' ]]
python3 -B - "$pkg" <<'PY'
import hashlib,json,sys
from pathlib import Path
from ops.release import inventory
root=Path(sys.argv[1])
files=[p for p in root.rglob('*') if p.is_file()]
expected={'Makefile','portal.mk','ops.mk','tests/e2e/prepare.py','tests/e2e/portal.py','tests/e2e/check_logs.py'}
expected.add('tests/golden/offset.json')
samples=('offset','multicurrency')
expected.update(f'tests/fixtures/{sample}/{side}/{file}' for sample in samples for side in 'AB'
                for file in ('manifest.json','trades-001.csv'))
assert {f.relative_to(root).as_posix() for f in files} == expected
with (root/'CHECKSUMS').open('x') as hashes:
    for path in files:
        print(hashlib.sha256(path.read_bytes()).hexdigest(),path.relative_to(root),file=hashes,sep='  ')
assert len(inventory(root,'CHECKSUMS'))==len(files)
for sample in samples:
    for side in ('A','B'):
        folder=root/'tests/fixtures'/sample/side
        m=json.loads((folder/'manifest.json').read_text())
        assert m['scope_id']=='TEST01' and m['source']==side and m['part_count']==len(m['parts'])==1
        assert m['parts'][0]['sha256']==hashlib.sha256((folder/'trades-001.csv').read_bytes()).hexdigest()
print('release E2E entry, exact inventory and four synthetic source manifests OK')
PY
cp -a docs runbooks ops deploy db contracts configs README.md "$pkg/"
python3 -B ops/installed_docs.py "$pkg" --stage
python3 -B ops/installed_docs.py "$pkg"
(
    cd "$pkg"
    python3 -B - <<'PY'
from ops import acceptance_core as c
for case in ('A09','A10','A11'):
    result=c.measurements(case,c.expected_observation(case))
    assert result['conserved'] is True
    print('Public fixture replay from deployment package',case,'OK')
PY
)
[[ ! -e $pkg/tests/integration/recovery_test.go && ! -e $pkg/tests/e2e/e2e.json ]]
printf '\n[unapproved](../outside-notes.log)\n' >>"$pkg/docs/progress.md"
if python3 -B ops/installed_docs.py "$pkg" --stage 2>/dev/null; then exit 1; fi
