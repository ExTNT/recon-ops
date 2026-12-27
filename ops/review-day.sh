#!/usr/bin/env bash
# A reviewed incident may release one day, never publish a report or open the writer.
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "$0")/common.sh"
[[ $# == 6 && $1 == --apply ]] || block 'read runbooks/failures.md, then --apply INSTANCE SCOPE YYYY-MM-DD VERSION CHANGE'
id=$2 scope=$3 day=$4 version=$5 change=$6
assert_instance "$id"
instance_id "$scope"
[[ $day =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ && $version =~ ^[1-9][0-9]*$ ]] || block 'date/version'
lock_instance
release=$(cat /etc/recon/installed)
require_change "$change" "$id" review-day "$release"
record="/etc/recon/changes/$change.json"
openssl dgst -sha256 -verify /etc/recon/incident-review.pub -signature "$record.sig" "$record"
python3 - "$record" "$scope" "$day" "$version" <<'PY'
import json,sys
x=json.load(open(sys.argv[1]))
if (x.get('scope_id'),x.get('business_date'),x.get('day_version'))!=(sys.argv[2],sys.argv[3],int(sys.argv[4])):
    raise SystemExit('BLOCKED wrong incident')
if x.get('files_reviewed') is not True or x.get('deliveries_reviewed') is not True:
    raise SystemExit('BLOCKED review incomplete')
PY
[[ $(sql_read 'select frozen from system_gate') == t ]] || block 'first freeze instance and drain all active jobs'
[[ $(sql_read "select count(*) from attempt where state='RUNNING' and lease_until>clock_timestamp()") == 0 ]] || block 'worker active'
"$RELEASE_ROOT/ops/recover-boot.sh" --check
require_change "$change" "$id" review-day "$release"
kn exec -i db-0 -- psql -XAtq -d recon -U recon_owner -v ON_ERROR_STOP=1 -v instance="$id" -v scope="$scope" -v day="$day" -v version="$version" -v change="$change" <"$RELEASE_ROOT/deploy/backup/review-day.sql"
echo 'Day reviewed. Writer remains frozen. Reconcile all open alerts before resuming.'
