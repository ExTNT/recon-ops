#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "$0")/common.sh"
[[ $# == 3 && $1 == --apply ]] || block 'usage --apply INSTANCE /secure/bootstrap.json'
assert_instance "$2"
lock_instance
[[ -f $3 && ! -L $3 && $(stat -c '%u:%a' "$3") == 0:600 ]] || block 'root:0600 input required'
[[ $(sql_read 'select frozen from system_gate') == t ]] || block 'freeze before bootstrap'
python3 - "$3" <<'PYCODE'
import json,sys
c=json.load(open(sys.argv[1]))
if c['mode']=='SHADOW' and any('RECIPIENT' in u['roles'] for u in c['users']):
    raise SystemExit('BLOCKED shadow must not have recipients')
PYCODE
kn create secret generic bootstrap --from-file=bootstrap.json="$3"
trap 'kn delete secret bootstrap --ignore-not-found' EXIT
maintenance "$2" bootstrap
