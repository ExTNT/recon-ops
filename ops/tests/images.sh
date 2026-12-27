#!/usr/bin/env bash
# Run only explicitly named, preloaded images. Private network namespace + tmpfs. No host ports.
set -euo pipefail
cd "$(dirname "$0")/../.."
umask 077
version=${1:?version}
base=${2:-localhost/recon}
[[ $version =~ ^[a-zA-Z0-9_.-]+$ && $base =~ ^localhost/recon(-qa)?$ ]] || exit 2
db_image=$base/db:$version
api_image=$base/engine:$version
portal_image=$base/portal:$version
for image in "$db_image" "$api_image" "$portal_image"; do
    docker image inspect "$image" --format '{{.Os}}/{{.Architecture}} {{.Config.User}} {{.Id}}'
done
d=$(mktemp -d /tmp/recon-containers.XXXXXXXX)
ids=()
cleanup() {
    local id
    for id in "${ids[@]}"; do
        docker stop --time 12 "$id" >/dev/null 2>&1 || :
        docker rm "$id" >/dev/null 2>&1 || :
    done
    rm -rf -- "$d"
}
trap cleanup EXIT
trap 'exit 130' INT TERM
start_database() {
local d=$1 instance=$2 attempt locale opt
python3 - "$d" <<'PY'
import secrets, sys
from pathlib import Path
root=Path(sys.argv[1])
passwords={k:secrets.token_hex(32) for k in ['POSTGRES','OWNER','APP','READ','BACKUP']}
(root/'db').write_text(''.join(f'{k}_PASSWORD={v}\n' for k,v in passwords.items()))
for role in ['OWNER','APP']:
    (root/role).write_text(f'RECON_DSN=postgresql://recon_{role.lower()}:{passwords[role]}@127.0.0.1:5432/recon?sslmode=disable\n')
PY
flags=(--pull never --cap-drop ALL --security-opt no-new-privileges --read-only)
db=$(docker run -d "${flags[@]}" --network none --add-host api:127.0.0.1 --add-host alertmanager:127.0.0.1 --env-file "$d/db" -e "RECON_INSTANCE=$instance" \
    --tmpfs /tmp:uid=999,gid=999,mode=0700,size=512m --tmpfs /var/run/postgresql:uid=999,gid=999,mode=0700 \
    --tmpfs /srv/recon/pgdata:uid=999,gid=999,mode=0700,size=512m --tmpfs /mnt/recon-backup:uid=999,gid=999,mode=0700,size=512m \
    --entrypoint /bin/bash "$db_image" -ec '
      for path in /srv/recon/pgdata /mnt/recon-backup; do echo "$RECON_INSTANCE" >"$path/.recon-instance"; done
      cp /srv/recon/pgdata/.recon-instance /srv/recon/pgdata/.allow-init
      mkdir -m 0700 /mnt/recon-backup/pg
      exec /usr/local/bin/recon-db postgres -c shared_preload_libraries=pg_stat_statements -c track_io_timing=on -c archive_mode=on -c "archive_command=pgbackrest --stanza=recon archive-push %p" -c archive_timeout=300s -c unix_socket_directories=/var/run/postgresql
    ')
ids+=("$db")
for ((attempt=0;attempt<60;attempt++)); do
    if docker exec "$db" pg_isready -h 127.0.0.1 -U postgres -d recon >/dev/null; then break; fi
    sleep 1
done
((attempt<60)) || { echo 'database startup failed'; exit 1; }
locale=$(docker exec "$db" psql -XAtq -v ON_ERROR_STOP=1 -U postgres -d recon -c "select datcollate,datctype,pg_encoding_to_char(encoding) from pg_database where datname=current_database()")
echo "database collation/ctype/encoding=$locale"
[[ $locale == 'C|C|UTF8' ]] || { echo "BLOCKED database requires deterministic UTF8 byte ordering"; exit 1; }
docker exec "$db" pgbackrest --stanza=recon stanza-create
docker exec "$db" pgbackrest --stanza=recon check
flags+=(--network "container:$db")
for opt in --init ''; do
    docker run --rm "${flags[@]}" -e "RECON_INSTANCE=$instance" --env-file "$d/OWNER" "$api_image" migrate ${opt:+"$opt"}
done
}
instance=img_${d##*.}
start_database "$d" "$instance"
docker exec "$db" psql -Xq -U postgres -d recon -v ON_ERROR_STOP=1 -c "CREATE SCHEMA recon_perf AUTHORIZATION postgres; CREATE EXTENSION pg_stat_statements WITH SCHEMA recon_perf"
docker exec "$db" psql -XAtq -U postgres -d recon -v ON_ERROR_STOP=1 -c "SELECT count(*)>0 FROM recon_perf.pg_stat_statements" | grep -Fx t
if [[ ${RECON_TEST_MONITORING:-} == 1 ]]; then
    python3 -B ops/tests/monitoring.py "$db" "$base" "$version" "$instance" "$d/APP"
fi
portal=$(docker run -d "${flags[@]}" --tmpfs /tmp --tmpfs /usr/local/tomcat/logs --tmpfs /usr/local/tomcat/work \
    -e RECON_API=http://127.0.0.1:18081 "$portal_image")
ids=("$portal" "${ids[@]}")
for ((attempt=0;attempt<60;attempt++)); do
    if docker exec "$portal" curl -fs --max-time 4 http://127.0.0.1:8080/ops/healthz >/dev/null; then break; fi
    sleep 1
done
((attempt<60)) || { echo 'portal liveness failed'; exit 1; }
[[ $(docker exec "$portal" curl -sS -o /dev/null -w '%{response_code}' --max-time 5 http://127.0.0.1:8080/ops/readyz) == 503 ]]
echo 'Portal alive and correctly not ready (503) with API stopped'
api=$(docker run -d "${flags[@]}" -e "RECON_INSTANCE=$instance" -e RECON_ADDR=127.0.0.1:18081 --env-file "$d/APP" "$api_image" api)
ids=("$api" "${ids[@]}")
for ((attempt=0;attempt<60;attempt++)); do
    if docker exec "$portal" curl -fs --max-time 4 http://127.0.0.1:8080/ops/readyz; then break; fi
    sleep 1
done
((attempt<60)) || { echo 'portal startup failed'; exit 1; }
echo 'Portal ready after API startup'
docker exec "$portal" curl -fsS --max-time 10 http://127.0.0.1:8080/ops/ >"$d/portal.html"
grep -q 'id="login"' "$d/portal.html"
docker exec "$portal" curl -fsS http://127.0.0.1:18081/metrics | grep '^recon_'
docker exec "$db" pgbackrest --stanza=recon --type=full backup
point=$(date -u +recon_%Y%m%dT%H%M%SZ)
sql() { docker exec -i "$db" psql -XAtq -v ON_ERROR_STOP=1 -U postgres -d recon "$@"; }
sql -c "UPDATE system_gate SET reason='before_marker'"
wal=$(sql -v "point=$point" -v "file_references=$(cat deploy/backup/references.sql)" <deploy/backup/point.sql | tail -n1 | cut -d '|' -f3)
[[ $wal =~ ^[0-9A-F]{24}$ ]] || exit 1
sql -c "UPDATE system_gate SET reason='after_marker'"
sql -c 'SELECT pg_switch_wal()' >/dev/null
docker exec "$db" pgbackrest --stanza=recon check
docker exec "$db" pgbackrest --stanza=recon archive-get "$wal" /tmp/check.wal
docker exec "$db" mkdir -m 0700 /tmp/restore /tmp/restore/tmp /tmp/restore/spool
python3 -B ops/point.py restore-config /tmp/restore |
    docker exec -i "$db" sh -ec 'umask 077; cat >/tmp/restore/restore.conf'
docker exec "$db" pgbackrest --config=/tmp/restore/restore.conf --stanza=recon --type=name --target="$point" --target-action=pause restore
docker exec "$db" pg_ctl -D /tmp/restore/data -l /tmp/recovery.log -o "-c listen_addresses='' -c unix_socket_directories=/tmp/restore -c archive_mode=off -c default_transaction_read_only=on" -w start
recovered() { docker exec -i "$db" psql -XAtq -v ON_ERROR_STOP=1 -U postgres -h /tmp/restore -d recon "$@"; }
for ((attempt=0;attempt<60;attempt++)); do
    if [[ $(recovered -c 'select pg_get_wal_replay_pause_state()') == paused ]]; then break; fi
    sleep 1
done
((attempt<60)) || { echo 'restore point not reached'; exit 1; }
[[ $(recovered -c 'select instance_id, reason from system_gate') == "$instance|before_marker" ]]
[[ $(sql -c 'select reason from system_gate') == after_marker ]]
[[ $(recovered <deploy/backup/assert.sql) == $'0\n0\n0\n0\n0\n0' ]]
[[ $(recovered <deploy/backup/relationships.sql) == t ]]
[[ $(recovered <deploy/backup/sequences.sql) == t ]]
[[ $(recovered -c "select pg_is_in_recovery() and current_setting('transaction_read_only')='on' and current_setting('listen_addresses')=''") == t ]]
identity=$(docker exec "$db" pgbackrest --stanza=recon --output=json info | python3 -B ops/point.py database-id '')
[[ $(recovered -c 'select system_identifier from pg_control_system()') == "$identity" ]]
python3 -B - "$db" "$instance" "$point" "$version" "$d" <<'PYTRANSFER'
from pathlib import Path
import sys
from ops.rebuild import Database, read_transfer
db,old,point,version,work = sys.argv[1:]
source=Database(('docker','exec','-i','-e','PGHOST=/tmp/restore',db))
if source.query("select current_setting('recovery_target_name')") != point:
    raise SystemExit('unexpected paused target')
files=Path(work)
digest=source.export(files/'transfer',files,old,'test-replacement',point,version,'PREP_CONTAINERS')
manifest=read_transfer(files/'transfer','test-replacement',version,digest)
if manifest['counts']['system_gate']!=1 or manifest['counts']['report']!=0:
    raise SystemExit('unexpected application transfer')
print('Verified standby export of',len(manifest['counts']),'tables and',len(manifest['sequences']),'sequences')
PYTRANSFER
docker exec "$db" pg_ctl -D /tmp/restore/data -m fast -w stop
# A different database system, private namespace, and fresh credentials.
mkdir -m0700 "$d/new"
start_database "$d/new" test-replacement
docker run --rm "${flags[@]}" -e RECON_INSTANCE=test-replacement --env-file "$d/new/OWNER" "$api_image" gate freeze
python3 -B - "$db" "$d" "$version" <<'PYREBUILD'
from pathlib import Path
import sys
from ops.rebuild import Database, read_transfer, checksum
db,work,version=sys.argv[1:]
transfer=Path(work)/'transfer'
target=Database(('docker','exec','-i',db))
seal=checksum(transfer/'manifest.json')
meta=read_transfer(transfer,'test-replacement',version,seal)
target.prepare(transfer,meta,seal,'QA_IMG_REBUILD',Path('/proc/sys/kernel/random/boot_id').read_text().strip(),True)
target.switch('test-replacement')
target.confirm(meta,seal,'QA_IMG_REBUILD','recon')
print('PASS fresh credentials, replacement identity, trusted schema, switch and frozen ledger')
PYREBUILD
docker run --rm "${flags[@]}" -e RECON_INSTANCE=test-replacement --env-file "$d/new/OWNER" "$api_image" migrate
docker run --rm "${flags[@]}" -e RECON_INSTANCE=test-replacement --env-file "$d/new/APP" "$api_image" gate status
docker exec "$db" pgbackrest --stanza=recon --type=full backup
docker exec "$db" pgbackrest --stanza=recon check
echo "PASS image startup, repeated migrations, JSP, portal readiness, metrics, full backup, WAL retrieval, PITR $point, independent SQL assertions"
