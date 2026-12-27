#!/usr/bin/env bash
# Disposable, unprivileged Linux integration stack. No existing service or browser profile is used.
set -euo pipefail
cd "$(dirname "$0")/../.."
umask 077
mode=${1:-browser}
[[ $mode == browser || $mode == load || $mode == published || $mode == published-small ]] || exit 2
block() { echo "BLOCKED $*" >&2; exit 3; }
[[ $EUID != 0 ]] || block 'non-root only'
for dep in nginx logrotate certutil psql pg_ctl initdb openssl python3 curl java; do
    command -v "$dep" >/dev/null || block "$dep"
done
[[ $(pg_ctl --version) == *' 16.'* && -x ${CATALINA_HOME:-}/bin/catalina.sh && -f portal/target/ops.war && -x bin/recon ]] || block 'PostgreSQL 16, CATALINA_HOME, compiled WAR and Go binary required'
"$CATALINA_HOME/bin/version.sh" | grep -F 'Tomcat/10.1.' || block 'Tomcat 10.1'
java -version 2>&1 | grep -F '"17.' || block 'JDK 17'
# Prevent two test runs sharing the browser URL or sending credentials to an existing listener.
python3 - <<'PY'
import socket
listeners=[]
for port in (8443,18080,18081,18082,18083):
    listener=socket.socket()
    listener.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
    listener.bind(('127.0.0.1',port))
    listener.listen(1)
    listeners.append(listener)
PY
for name in ${!PG@} ${!RECON_@}; do unset "$name"; done
unset E2E_APPROVED_CONFIG_ID http_proxy https_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY all_proxy
d=$(mktemp -d /tmp/recon-stack.XXXXXXXX)
area=$d
db_options=''
pids=()
cleanup() {
    local pid
    for pid in "${pids[@]}"; do kill "$pid" 2>/dev/null || :; done
    for pid in "${pids[@]}"; do wait "$pid" 2>/dev/null || :; done
    if [[ -s $area/data/postmaster.pid && -S $d/.s.PGSQL.5432 ]]; then pg_ctl -D "$area/data" -m fast -w stop; fi
    if [[ -d $area/volumes ]]; then find "$area/volumes" -type d -exec chmod u+rwx {} +; fi
    if [[ $area != "$d" && $area == "$PWD"/.local/stack-load.* ]]; then rm -rf -- "$area"; fi
    rm -rf -- "$d"
}
trap cleanup EXIT
trap 'exit 130' INT TERM
if [[ $mode != browser ]]; then
    [[ -x bin/recon-load ]] || block 'make test-load required'
    mkdir -p .local
    [[ $(realpath -e .local) == "$PWD/.local" ]] || block 'unsafe storage'
    (( $(df -B1 --output=avail .local | tail -n1) >= 30*1024*1024*1024 )) || block '30 GiB free required'
    area=$(mktemp -d "$PWD/.local/stack-load.XXXXXXXX")
    db_options="-c shared_preload_libraries=pg_stat_statements -c track_io_timing=on"
fi
export PGHOST=$d PGUSER=postgres PGDATABASE=recon
export RECON_INSTANCE=stack_${d##*.} RECON_ROOT=$area/volumes RECON_PROFILE=compact
export E2E_INSTANCE=$RECON_INSTANCE E2E_CONFIG=$d/seed/e2e.json
mkdir -p "$d"/{log,state,home} "$RECON_ROOT"/{inbox,uploads,archive,reports,work}
for vol in "$RECON_ROOT"/*; do echo "$RECON_INSTANCE" >"$vol/.recon-instance"; done
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=stack-test-root -addext 'basicConstraints=critical,CA:true' -addext 'keyUsage=critical,keyCertSign,cRLSign' -keyout "$d/ca.key" -out "$d/ca.crt" 2>/dev/null
openssl req -newkey rsa:2048 -nodes -subj /CN=localhost -keyout "$d/portal.key" -out "$d/request" 2>/dev/null
openssl x509 -req -in "$d/request" -CA "$d/ca.crt" -CAkey "$d/ca.key" -CAcreateserial -days 1 -out "$d/portal.crt" \
    -extfile <(printf 'basicConstraints=critical,CA:false\nsubjectAltName=IP:127.0.0.1\nextendedKeyUsage=serverAuth\n')
for dir in "$d/home"/{.pki,.local/share/pki}/nssdb; do
    mkdir -p "$dir"
    certutil -d "sql:$dir" -N --empty-password
    certutil -d "sql:$dir" -A -n stack-test-root -t 'C,,' -i "$d/ca.crt"
done
python3 tests/e2e/prepare.py --instance "$E2E_INSTANCE" --ca-file "$d/ca.crt" --output "$d/seed"
initdb -D "$area/data" -U postgres -A trust --data-checksums --no-locale -E UTF8 >/dev/null
pg_ctl -D "$area/data" -l "$d/log/postgres" -o "-h '' -k $d -c max_connections=48 $db_options" -w start
createdb recon
if [[ $mode != browser ]]; then
    python3 - "$d/seed/bootstrap.json" <<'SEED'
import sys,json
from pathlib import Path
p=Path(sys.argv[1])
data=json.loads(p.read_text())
data["users"]=[u for u in data["users"] if "RECIPIENT" not in u["roles"]]
p.write_text(json.dumps(data))
SEED
fi
OWNER_PASSWORD=$(openssl rand -hex 24) APP_PASSWORD=$(openssl rand -hex 24) \
READ_PASSWORD=$(openssl rand -hex 24) BACKUP_PASSWORD=$(openssl rand -hex 24) bash deploy/images/init-db.sh >/dev/null
export RECON_DSN="host=$d dbname=recon user=recon_owner sslmode=disable"
bin/recon migrate --init
bin/recon migrate
gate_snapshot() { psql -XAtq -v ON_ERROR_STOP=1 -d recon -f db/activation.sql; }
prior=$(gate_snapshot)
bin/recon bootstrap --config "$d/seed/bootstrap.json"
checked=$(gate_snapshot)
[[ $prior != "$checked" && $checked =~ ^[a-f0-9]{64}$ ]]
deadline=$(($(date +%s) + 120))
if bin/recon gate open "$prior" "$deadline" >"$d/gate-out" 2>"$d/gate-denial"; then exit 1; fi
grep -Fq '"code":"STALE_VERSION"' "$d/gate-denial" || block 'stale approval did not return the expected error'
[[ $(gate_snapshot) == "$checked" && $(psql -XAtq -d recon -c 'select frozen from system_gate') == t ]]
if bin/recon gate open "$checked" 1 >"$d/gate-out" 2>"$d/gate-denial"; then exit 1; fi
grep -Fq '"code":"FROZEN"' "$d/gate-denial" || block 'expired activation was not refused'
[[ $(gate_snapshot) == "$checked" && $(psql -XAtq -d recon -c 'select frozen from system_gate') == t ]]
bin/recon gate open "$checked" "$deadline" >/dev/null
echo 'stale activation rejected, rechecked scope state activated'

export RECON_DSN="host=$d dbname=recon user=recon_app sslmode=disable"
for spec in api:18081 worker:18082 dispatch:18083; do
    RECON_ADDR=127.0.0.1:${spec#*:} bin/recon "${spec%:*}" >"$d/log/${spec%:*}" 2>&1 &
    pids+=("$!")
    if [[ $spec == worker:* ]]; then worker_pid=$!; fi
done
if [[ $mode == browser ]]; then
    (while :; do bin/recon scan >>"$d/log/scan" 2>&1 || :; sleep 2; done) &
    pids+=("$!")
fi
export CATALINA_BASE=$d/tomcat
mkdir -p "$CATALINA_BASE"/{logs,temp,webapps,work}
cp -r "$CATALINA_HOME/conf" "$CATALINA_BASE/"
cp portal/target/ops.war "$CATALINA_BASE/webapps/"
cat >"$CATALINA_BASE/conf/server.xml" <<'XML'
<Server port="-1">
  <Service name="Catalina">
    <Connector address="127.0.0.1" port="18080" protocol="HTTP/1.1"/>
    <Engine name="Catalina" defaultHost="localhost">
      <Host name="localhost" appBase="webapps" unpackWARs="false" autoDeploy="false"/>
    </Engine>
  </Service>
</Server>
XML
RECON_API=http://127.0.0.1:18081 CATALINA_OPTS="-XX:TieredStopAtLevel=1 -Djava.awt.headless=true" \
    "$CATALINA_HOME/bin/catalina.sh" run >"$d/log/tomcat" 2>&1 &
pids+=("$!")
mkdir -m 0700 "$d/state/logs"
sed -e "s|@IP@:8080|127.0.0.1:18080|g;s|@TLS@|$d|g;s|@STATE@|$d/state|g" deploy/nginx/recon.conf >"$d/nginx.conf"
nginx -e stderr -c "$d/nginx.conf" -p "$d/state" -g 'daemon off;' >"$d/log/nginx" 2>&1 &
entry_pid=$!
pids+=("$entry_pid")
for ((i=0;i<120;i++)); do
    for pid in "${pids[@]}"; do kill -0 "$pid" 2>/dev/null || block "service failed to start"; done
    if curl -f -s --max-time 3 --cacert "$d/ca.crt" https://127.0.0.1:8443/ops/readyz >/dev/null; then break; fi
    sleep 0.5
done
((i<120)) || block "stack readiness"
# The first anonymous navigation must never have to trigger compilation.
[[ -n $(find "$CATALINA_BASE/work" -name index_jsp.class -print -quit) ]] || block "JSP not compiled at startup"
python3 -IB ops/portal_check.py portal/target/ops.war "$d/ca.crt"
if [[ $mode != browser ]]; then
    if [[ $mode == load ]]; then
        python3 -B -u tests/bench/live.py "${worker_pid:?}"
    else
        python3 -B -u tests/bench/published.py "${worker_pid:?}" "$mode"
    fi
    python3 tests/e2e/check_logs.py "$E2E_CONFIG" "$d/log" "$d/state" "$CATALINA_BASE/logs"
    exit
fi
# Use the release policy and a private state file. This non-root test process
# owns its Nginx master, so send the real reopen signal directly.
sed -e "s|/var/lib/recon/nginx|$d/state|g" -e '/^    su /d' \
    -e 's/0600 nginx nginx/0600/' \
    -e "s|/usr/bin/systemctl kill .*|/usr/bin/kill -USR1 $entry_pid|" \
    deploy/nginx/logrotate >"$d/rotate.conf"
entry_probe(){
    curl --noproxy '*' -fsS --max-time 5 --cacert "$d/ca.crt" \
         -H "X-Request-ID: $1" -o /dev/null https://127.0.0.1:8443/ops/readyz
}
entry_probe before_rotation
inode=$(stat -c %i "$d/state/logs/access.log")
logrotate -f -s "$d/rotate.state" "$d/rotate.conf"
[[ $(stat -c %i "$d/state/logs/access.log.1") == "$inode" && $(stat -c %i "$d/state/logs/access.log") != "$inode" ]]
[[ $(stat -c %a "$d/state/logs/access.log") == 600 ]]
for ((i=0;i<30;i++)); do
    entry_probe "after_rotation_$i"
    if grep -q " after_rotation_$i GET 200 200 " "$d/state/logs/access.log"; then break; fi
    sleep 0.1
done
((i<30))
[[ $(grep -hc ' before_rotation GET 200 200 ' "$d/state/logs/access.log.1") == 1 ]]
[[ $(grep -hEc ' after_rotation_[0-9]+ GET 200 200 ' "$d/state/logs/access.log"{,.1} | awk '{n+=$1} END {print n}') == $((i+1)) ]]
echo 'Nginx rotated, reopened access.log mode 0600 and retained all TLS probes'
RECON_STACK_PRIVACY=1 HOME="$d/home" XDG_DATA_HOME="$d/home/.local/share" XDG_CONFIG_HOME="$d/home/.config" python3 tests/e2e/portal.py
counts=$(psql -XAtq -v ON_ERROR_STOP=1 -c "SELECT (SELECT count(*) FROM report), (SELECT count(*) FROM receipt), (SELECT count(*) FROM report WHERE state='CURRENT'), (SELECT count(*) FROM delivery_event WHERE action='DOWNLOAD'), (SELECT count(*) FROM case_work WHERE state='DISAPPEARED'), (SELECT count(*) FROM recon_case WHERE state='ASSIGNED'), (SELECT count(*) FROM case_event WHERE action='ASSIGN')")
[[ $counts == '2|2|1|2|2|1|1' ]] || { echo "unexpected database counts $counts"; exit 1; }
echo "PostgreSQL reports, receipts, current, downloads, disappeared cases, original assignments, assignment events = $counts"
# Verify the same inventory query that the signed onsite handover uses.
handover_batches() {
    psql -XAtq -v ON_ERROR_STOP=1 -v batch_one="$1" -v batch_two="$2" -v mode="$3" \
        -v release="$4" -v completed="$5" -f deploy/backup/handover.sql
}
release=$(bin/recon version)
completed=$(date +%s.%N)
complete=$(handover_batches 1 2 TEST "$release" "$completed")
duplicate=$(handover_batches 1 1 TEST "$release" "$completed")
wrong_mode=$(handover_batches 1 2 PRODUCTION "$release" "$completed")
wrong_version=$(handover_batches 1 2 TEST different-version "$completed")
premature=$(handover_batches 1 2 TEST "$release" 1)
[[ $complete == 2 && $duplicate == 1 && $wrong_mode == 0 && $wrong_version == 0 && $premature == 0 ]]
printf 'OBSERVED A26 {"synthetic":true,"test_batches":%d,"duplicate":%d,"wrong_mode":%d,"wrong_version":%d,"premature":%d}\n' \
    "$complete" "$duplicate" "$wrong_mode" "$wrong_version" "$premature"
echo "Handover SQL checked both deliveries and rejected duplicate, wrong mode, wrong version and premature records"
python3 tests/e2e/check_logs.py "$E2E_CONFIG" "$d/log" "$d/state" "$CATALINA_BASE/logs"
