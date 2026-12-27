#!/usr/bin/env bash
# A scope can have several independent preservation orders.
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "$0")/common.sh"
case "$#:${1:-}" in
    2:--list)
        assert_instance "$2" primary
        sql_read 'select scope_id,change_id,created_at from active_evidence_hold order by scope_id,created_at,change_id'
        exit 0
        ;;
    4:--hold) action=hold-evidence hold=$4 change=$4 prior='' ;;
    5:--release) action=release-evidence hold=$4 change=$5 prior=$4 ;;
    *) block '--list INSTANCE | --hold INSTANCE SCOPE CHANGE | --release INSTANCE SCOPE HOLD CHANGE' ;;
esac
id=$2 scope=$3
instance_id "$scope"
instance_id "$hold"
instance_id "$change"
assert_instance "$id" primary
lock_instance
version=$(cat /etc/recon/installed)
release_id "$version"
require_change "$change" "$id" "$action" "$version"
if [[ $action == release-evidence ]]; then
    "$RELEASE_ROOT/ops/check-backup.sh" "$id"
fi
mode=$(kn exec db-0 -- psql -XAtq -U recon_owner -d recon -v ON_ERROR_STOP=1 -c "select mode from scope where id='$scope'")
[[ -n $mode ]] || block 'missing scope'
# Use the digest and the fields from the same verified byte string.
fields=$(python3 -IB - "$RELEASE_ROOT/ops" "$change" "$id" "$action" "$version" "$scope" "$hold" "$mode" <<'PY'
import sys
from pathlib import Path
_,lib,change_id,instance,action,version,scope,hold_id,mode = sys.argv
sys.path.insert(0,lib)
import change
record = change.main(Path('/etc/recon/changes')/(change_id+'.json'),instance,action,version)
if ((record['scope_id'],record['hold_id']) != (scope,hold_id) or
        (record.get('test_only') and mode != 'TEST')):
    raise SystemExit('BLOCKED scope or hold mismatch')
print('|'.join((record['operator'],record['reviewer'],record['_verified_sha256'])))
PY
)
IFS='|' read -r operator reviewer digest <<<"$fields"
kn exec -i db-0 -- psql -XAtq -d recon -U recon_owner -v ON_ERROR_STOP=1 \
    -v id="$id" -v scope="$scope" -v change="$change" -v prior="$prior" \
    -v operator="$operator" -v reviewer="$reviewer" -v digest="$digest" <<'SQL'
select record_evidence_hold(:'id',:'scope',:'change',nullif(:'prior',''),:'operator',:'reviewer',:'digest');
SQL
sql_read "select count(*) as remaining from active_evidence_hold where scope_id='$scope'"
