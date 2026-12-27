#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "$0")/common.sh"
[[ $# == 4 && $1 == --apply ]] || block 'usage --apply INSTANCE /secure/enroll.json CHANGE'
assert_instance "$2"
lock_instance
require_change "$4" "$2" enroll "$(cat /etc/recon/installed)"
[[ -f $3 && ! -L $3 && $(stat -c '%u:%a' "$3") == 0:600 ]] || block 'root:0600 input required'
credential_job "$2" enroll enroll.json "$3"
