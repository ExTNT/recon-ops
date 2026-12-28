#!/usr/bin/env bash
# Verify the locally built engineering archive in a fresh directory. No cluster is accessed.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(id -u) != 0 ]] || { echo 'BLOCKED run component verification as a normal user'; exit 3; }
v=${VERSION:-1.0.0-rc.4}
[[ $v =~ ^[0-9]+[.][0-9]+[.][0-9]+(-[A-Za-z0-9.-]+)?$ ]] || exit 2
name="recon-components-$v-linux-amd64"
archive="$PWD/dist/$name.tar.gz"
[[ -s $archive && -s $archive.sha256 ]] || { echo 'BLOCKED make source-package first'; exit 3; }
tmp=$(mktemp -d /tmp/recon-component-check.XXXXXXXX)
trap 'rm -rf -- "$tmp"' EXIT
python3 -B - "$archive" "$tmp" "$name" <<'PY'
from pathlib import Path
import json,sys,tarfile,zipfile
from ops.release import inventory,checksum,config_digest,require
archive=Path(sys.argv[1])
dest=Path(sys.argv[2])
name=sys.argv[3]
require(Path(str(archive)+'.sha256').read_text().strip()==checksum(archive)+'  '+archive.name,'archive digest')
with tarfile.open(archive,'r:gz') as t:
    seen=set()
    for entry in t:
        p=Path(entry.name)
        require(p.parts and p.parts[0]==name and '..' not in p.parts and not p.is_absolute() and
                (entry.isfile() or entry.isdir()) and p not in seen,'archive member')
        seen.add(p)
    t.extractall(dest,filter='data')
root=dest/name
hashes=inventory(root,'CHECKSUMS')
sbom=json.loads((root/'sbom.json').read_text())
require(sbom['release_ready'] is False and sbom['kind']=='engineering-components','unexpected package')
modules=(root/'go-modules.txt').read_text().splitlines()
require(modules and modules[0].startswith('recon: go') and sbom['go']==modules,'module report or build path')
for key in ['ops.war','recon','recon-load','engine.tar']:
    require(sbom['artifacts'][key]==hashes[key],key)
tag='localhost/recon/engine:'+sbom['version']
require(config_digest(root/'engine.tar',tag)==sbom['images'][tag],'OCI configuration digest')
with zipfile.ZipFile(root/'ops.war') as z:
    require(z.testzip() is None and 'WEB-INF/classes/cn/recon/Gateway.class' in z.namelist(),'WAR integrity')
print('archive and inventory verified, files',len(hashes))
PY
(
 cd "$tmp/$name"
 unset GIT_DIR GIT_WORK_TREE
 export GOPROXY=off GOTOOLCHAIN=local GOWORK=off GOPATH="$tmp/gopath"
 if [[ -s SOURCE.sha256 ]]; then python3 -B ops/release.py sources SOURCE.sha256; fi
 [[ $(./recon version) == "$v" ]]
 ./recon check --input tests/fixtures/offset --scope TEST01 --business-date 2026-12-18 >"$tmp/check.json"
 python3 - "$tmp/check.json" <<'PY'
import json,sys
assert json.load(open(sys.argv[1]))==json.load(open('docs/results/A10.json'))
print('packaged CLI output equals A10')
PY
 make --no-print-directory build VERSION="$v"
 cmp recon bin/recon
 echo 'offline Go rebuild identical'
 make --no-print-directory test-contract test-core test-sql test-standalone handover-local >"$tmp/results" || { tail -30 "$tmp/results"; exit 1; }
 grep -F -- '--- PASS: TestWorkflow' "$tmp/results"
 echo 'unpacked engineering components verified'
)
