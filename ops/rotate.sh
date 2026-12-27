#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "$0")/common.sh"
[[ $# == 5 && $1 == --apply ]] || block 'usage --apply INSTANCE USER PASSWORD_FILE CHANGE'
assert_instance "$2"
lock_instance
instance_id "$3"
require_change "$5" "$2" rotate "$(cat /etc/recon/installed)"
[[ -f $4 && ! -L $4 && $(stat -c '%u:%a' "$4") == 0:600 ]] || block 'root:0600 password file required'
credential_job "$2" rotate password "$4" "$3"
