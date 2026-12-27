#!/usr/bin/env bash
set -euo pipefail
[[ $# == 1 && $1 =~ ^(activation|upgrade|rebuild|download|space-bytes|space-inodes|file-point|calendar-revision|alert-events|forecast|control-review|batch-trace|worker-pause|input-progress|input-versions|history|history-small|sql|db|dictionary|check-dictionary|shadow|enrollment|standalone|lease|ingest|scan|publish|cases|delivery|auth|fault)$ ]] ||
    { echo 'BLOCKED select an explicit test target';exit 3; }
for tool in initdb pg_ctl postgres psql; do command -v "$tool" >/dev/null || { echo "BLOCKED $tool"; exit 3; }; done
[[ "$(postgres --version)" == *" 16."* && $EUID != 0 ]] || { echo "BLOCKED PostgreSQL 16 and non-root required"; exit 3; }
unset RECON_SPACE_MODE RECON_PARENT_MOUNT RECON_DOWNLOAD_CRASH_TEST RECON_DOWNLOAD_CHILD RECON_REBUILD_TEST RECON_HISTORY_ROWS RECON_TEST_DATA RECON_TEST_SOCKET RECON_UPGRADE_DATA RECON_STANDALONE_NEW
unset RECON_PAUSE_TEST RECON_PAUSE_CHILD
unset PGHOST PGDATABASE PGUSER PGPORT PGOPTIONS PGSERVICE PGSERVICEFILE PGDATA PGPASSWORD PGSSLMODE PGHOSTADDR PGAPPNAME
dir=$(mktemp -d /tmp/recon-pg.XXXXXXXX)
data=$dir/data
if [[ $1 == history || $1 == history-small ]]; then
 mkdir -p .local
 [[ $(realpath -e .local) == "$PWD/.local" && $(df -B1 --output=avail .local | tail -n1) -ge 8589934592 ]] ||
   { rmdir "$dir"; echo 'BLOCKED history test needs 8 GiB'; exit 3; }
 data=$(mktemp -d "$PWD/.local/history.XXXXXXXX")
 if [[ $1 == history ]]; then export RECON_HISTORY_ROWS=1500000; fi
fi
cleanup() {
 if [[ -s $data/postmaster.pid && -S $dir/.s.PGSQL.5432 ]]; then pg_ctl -D "$data" -w -m fast stop; fi
 if [[ $data == "$PWD"/.local/history.* ]]; then rm -rf -- "$data"; fi
 rm -rf -- "$dir"
}
trap cleanup EXIT
initdb --no-locale -E UTF8 -D "$data" -A trust -U recon_owner >/dev/null
if [[ ${1:-} == upgrade ]]; then
 RECON_UPGRADE_DATA=$dir/data go test -count=1 -v -run TestUpgrade ./tests/integration
 exit
fi
if [[ $1 == standalone ]]; then
 export RECON_TEST_DATA=$dir/data
 echo 'PostgreSQL 16 standalone · serial transactions only'
 flags=()
 if [[ ${RECON_RACE:-} == 1 ]]; then flags=(-race); fi
 go test "${flags[@]}" -count=1 -v ./tests/integration
 exit
fi
if [[ $1 == dictionary || $1 == check-dictionary ]]; then
  python3 -B ops/data_dictionary.py "$1" "$dir/data"
  exit
fi
if [[ ${1:-} == sql ]]; then
  python3 tests/integration/sql.py "$dir/data"
  exit
fi
if ! pg_ctl -D "$data" -l "$dir/log" -o "-h '' -k $dir -c max_connections=32 -c logging_collector=off" -w start; then
 cat "$dir/log"
 echo 'BLOCKED PostgreSQL socket. Run make test-sql for standalone checks.'
 exit 3
fi
export PGHOST=$dir PGUSER=recon_owner PGDATABASE=postgres
psql -X -v ON_ERROR_STOP=1 -c "CREATE DATABASE recon_versions_test TEMPLATE template0"
psql -X -v ON_ERROR_STOP=1 -c "CREATE DATABASE recon_points_test TEMPLATE template0"
psql -X -v ON_ERROR_STOP=1 -c "CREATE DATABASE recon_calendar_test TEMPLATE template0"
psql -X -v ON_ERROR_STOP=1 -c "CREATE DATABASE recon_gate_test TEMPLATE template0"
psql -X -v ON_ERROR_STOP=1 -c "CREATE DATABASE recon_shadow_test TEMPLATE template0"
psql -X -v ON_ERROR_STOP=1 -c "CREATE DATABASE recon_accounts_test TEMPLATE template0"
psql -X -v ON_ERROR_STOP=1 -c 'CREATE ROLE recon_app LOGIN; CREATE ROLE recon_read; CREATE ROLE recon_backup;'
echo "PostgreSQL 16 service · Unix socket and separate clients · $1"
export RECON_TEST_SOCKET=$dir
if [[ $1 == worker-pause ]]; then
 psql -X -v ON_ERROR_STOP=1 -c "CREATE DATABASE recon_pause_test TEMPLATE template0"
 RECON_PAUSE_TEST=1 go test -timeout=4m -count=1 -v -run '^TestWorkerPause$' ./tests/integration
 exit
fi
psql -X -v ON_ERROR_STOP=1 -c "CREATE DATABASE recon_history_test TEMPLATE template0"
psql -X -v ON_ERROR_STOP=1 -c "CREATE DATABASE recon_alert_test TEMPLATE template0"
psql -X -v ON_ERROR_STOP=1 -c "CREATE DATABASE recon_forecast_test TEMPLATE template0"
psql -X -v ON_ERROR_STOP=1 -c "CREATE DATABASE recon_progress_test TEMPLATE template0"
psql -X -v ON_ERROR_STOP=1 -c "CREATE DATABASE recon_trace_test TEMPLATE template0"
psql -X -v ON_ERROR_STOP=1 -c "CREATE DATABASE recon_takeover_test TEMPLATE template0"
psql -X -v ON_ERROR_STOP=1 -c "CREATE DATABASE recon_controls_test TEMPLATE template0"
psql -X -v ON_ERROR_STOP=1 -c "CREATE DATABASE recon_control_legacy_test TEMPLATE template0"
for stage in approve dispatch download; do
 psql -X -v ON_ERROR_STOP=1 -c "CREATE DATABASE recon_binding_${stage}_test TEMPLATE template0"
done
if [[ $1 == control-review ]]; then
 go test -count=1 -v -run '^TestControlReview' ./tests/integration
 exit
fi
if [[ $1 == batch-trace ]]; then
 go test -count=1 -v -run '^Test(BatchTrace|TakeoverLimit)$' ./tests/integration
 exit
fi
if [[ $1 == input-progress ]]; then
 go test -count=1 -v -run '^TestInputProgress$' ./tests/integration
 exit
fi
if [[ $1 == forecast ]]; then
 go test -count=1 -v -run '^TestBatchForecast$' ./tests/integration
 exit
fi
if [[ $1 == alert-events ]]; then
 go test -count=1 -v -run '^TestBusinessAlerts$' ./tests/integration
 exit
fi
if [[ $1 == history || $1 == history-small ]]; then
 go test -timeout=60m -count=1 -v -run '^TestLegacyCaseHistory$' ./tests/integration
 exit
fi
if [[ $1 == input-versions ]]; then
 go test -count=1 -v -run "^TestInputVersions$" ./tests/integration
 exit
fi
if [[ $1 == space-bytes || $1 == space-inodes ]]; then
 if ! command -v unshare >/dev/null || ! unshare --user --map-root-user --mount --propagation private true; then
    echo "BLOCKED kernel ENOSPC checks require a private user and mount namespace"
    exit 3
 fi
 go test -c -o "$dir/workflow.test" ./tests/integration
 CGO_ENABLED=0 go build -mod=vendor -trimpath -buildvcs=false -o "$dir/recon" ./cmd/recon
 RECON_PARENT_MOUNT=$(readlink /proc/self/ns/mnt)
 export RECON_PARENT_MOUNT
 unshare --user --map-root-user --mount --propagation private -- bash tests/fault/space.sh "$dir" "${1#space-}"
 exit
fi
if [[ $1 == download ]]; then
 RECON_DOWNLOAD_CRASH_TEST=1 go test -timeout=5m -count=1 -v -run "^TestWorkflow$" ./tests/integration
 exit
fi
if [[ $1 == rebuild ]]; then
 RECON_REBUILD_TEST=1 go test -timeout=10m -count=1 -v -run "^TestWorkflow$" ./tests/integration
 exit
fi
if [[ $1 == file-point ]]; then
 go test -count=1 -v -run "^TestFilePoint$" ./tests/integration
 exit
fi
if [[ $1 == calendar-revision ]]; then
 go test -count=1 -v -run "^TestCalendarRevision$" ./tests/integration
 exit
fi
if [[ $1 == activation ]]; then
 go test -count=1 -v -run "^TestActivationGuard$" ./tests/integration
 exit
fi
if [[ $1 == enrollment ]]; then
 go test -count=1 -v -run "^TestAccountEnrollment$" ./tests/integration
 exit
fi
if [[ $1 == shadow ]]; then
 go test -count=1 -v -run "^TestShadowChain$" ./tests/integration
 exit
fi
# This is one budget for the complete instrumented package, including setup,
# real password hashing, multiple databases and crash/recovery probes.
go test -race -timeout=30m -count=1 -v ./tests/integration/... ./tests/fault/... ./tests/security/...
