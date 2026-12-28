#!/usr/bin/env bash
# shellcheck shell=bash
set -euo pipefail
umask 077
export LC_ALL=C PYTHONDONTWRITEBYTECODE=1
RELEASE_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
export RELEASE_ROOT
block() { echo "BLOCKED $*" >&2; exit 3; }
instance_id() { [[ $1 =~ ^[A-Za-z0-9_-]{3,64}$ ]] || block 'invalid instance'; }
release_id() { [[ $1 =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[a-zA-Z0-9.-]+)?$ ]] || block 'invalid release id'; }
verify_k3s_binary() {
    local binary=$1 actual
    [[ -f $binary && ! -L $binary && -x $binary ]] || block 'K3s binary is not executable. Check the offline package and mount flags.'
    actual=$("$binary" --version 9>&- | awk 'NR==1{print $3}') || block 'cannot run K3s binary'
    [[ $actual == v1.34.13+k3s1 ]] || block 'K3s version'
}
require_root() { [[ $EUID == 0 ]] || block 'root on dedicated host required'; }
require_change() {
    local -a flags=()
    if [[ ${1:-} == --begin ]]; then flags+=(--begin); shift; fi
    [[ $1 =~ ^[A-Za-z0-9_-]{3,64}$ && -s /etc/recon/changes/$1.json ]] || block 'approved change required'
    python3 "$RELEASE_ROOT/ops/change.py" "${flags[@]}" /etc/recon/changes/"$1".json "$2" "$3" "${4:-}" "${5:-}"
}
lock_instance() {
    exec 9>/run/recon-ops.lock
    flock -n 9 || block 'another operation in progress'
    if [[ -e /etc/recon/rebuilding || -L /etc/recon/rebuilding ]]; then
        [[ ${1:-} == rebuild ]] || block 'unfinished replacement. keep the writer frozen'
    fi
}
kubectl_request() {
    local seconds=$1
    shift
    /usr/local/bin/k3s kubectl --kubeconfig=/etc/rancher/k3s/k3s.yaml --request-timeout="${seconds}s" "$@" 7>&- 8>&- 9>&-
}
kc() { kubectl_request 90 "$@"; }
kn() { kc -n recon "$@"; }
# A cold pod may spend time creating its sandbox before its first probe.
# ops/tests/check-deploy.py checks these bounds against both rendered profiles.
rollout_seconds() {
    case $1 in
        deployment/api|deployment/portal|deployment/worker|deployment/dispatch) echo 180 ;;
        statefulset/db) echo 1260 ;;
        deployment/prometheus|deployment/alertmanager) echo 120 ;;
        *) block 'unexpected rollout target' ;;
    esac
}
wait_rollout() {
    local resource=$1 seconds
    seconds=$(rollout_seconds "$resource") || return 3
    # The watch must not be cut off by the shorter default HTTP request limit.
    # Keep kubectl's own rollout deadline and fail closed on any error.
    kubectl_request "$((seconds+10))" -n recon rollout status "$resource" --timeout="${seconds}s" ||
        block "rollout failed: $resource. Inspect pods and events before retrying"
}
# A schema backfill can outlive a single kubectl request. Poll the same
# Job UID and respect its deadline. Never switch the application on failure.
wait_migration() {
    local job=$1 first='' now flags record deadline=$((SECONDS + 1830))
    [[ $job =~ ^job([.]batch)?/migrate-[a-z0-9-]+$ ]] || block 'unexpected migration job'
    while (( SECONDS < deadline )); do
        record=$(kn get "$job" --request-timeout=15s -o 'jsonpath={.metadata.uid}{"|"}{range .status.conditions[?(@.status=="True")]}{.type}{" "}{end}') ||
            block "cannot read migration status for $job. Inspect it before retrying"
        IFS='|' read -r now flags <<<"$record"
        [[ $now =~ ^[a-f0-9-]{36}$ ]] || block 'invalid migration UID'
        if [[ -z $first ]]; then first=$now; fi
        [[ $now == "$first" ]] || block 'migration job replaced'
        if [[ " $flags " == *" Failed "* || " $flags " == *" FailureTarget "* ]]; then
            block "$job failed. Inspect the Job and migration ledger before retrying"
        fi
        if [[ " $flags " == *" Complete "* ]]; then
            echo "$job completed UID $now"
            return 0
        fi
        sleep 4
    done
    block "$job not complete within 1830s. Check the migration ledger and keep output frozen"
}
assert_instance() {
    local id=$1 volumes=${2:-all}
    [[ $volumes == all || $volumes == primary ]] || block "unexpected volume selection"
    require_root
    instance_id "$id"
    [[ ! -L /etc/recon && -s /etc/recon/instance && $(cat /etc/recon/instance) == "$id" ]] || block 'instance mismatch'
    "$RELEASE_ROOT/ops/check-volumes.sh" "$id" "$volumes"
    [[ $(kc get ns recon -o jsonpath='{.metadata.uid}') == "$(cat /etc/recon/namespace-uid)" ]] || block 'cluster mismatch'
    [[ $(sql_read "select instance_id from system_gate") == "$id" ]] || block "database mismatch"
    [[ $(kn get configmap runtime -o jsonpath='{.data.RECON_INSTANCE}') == "$id" ]] || block 'runtime mismatch'
}
sql_read() { kn exec db-0 -- psql -XAtq -U recon_read -d recon -v ON_ERROR_STOP=1 -c "$1"; }
sql_admin() { kn exec db-0 -- psql -XAtq -U postgres -d recon -v ON_ERROR_STOP=1 -c "$1"; }
activation_snapshot() {
    local state
    state=$(sql_admin "$(cat "$RELEASE_ROOT/db/activation.sql")")
    [[ $state =~ ^[a-f0-9]{64}$ ]] || block 'missing activation state'
    printf '%s\n' "$state"
}
open_gate() {
    local instance=$1 reviewed=$2 ticket=$3 operation=$4 point=${5:-} deadline
    [[ $ticket =~ ^[A-Za-z0-9_-]{3,64}$ ]] || block 'approved change required'
    deadline=$(python3 "$RELEASE_ROOT/ops/change.py" --gate-until "/etc/recon/changes/$ticket.json" \
        "$instance" "$operation" "$(cat /etc/recon/installed)" "$point") || block 'activation window or verified point expired'
    maintenance "$instance" open "$reviewed" "$deadline"
}
maintenance() {
    local created name uid id=$1
    shift
    created=$(python3 "$RELEASE_ROOT/ops/render.py" compact recon-node "$id" "$(cat "$RELEASE_ROOT/version")" --stage migration |
              python3 "$RELEASE_ROOT/ops/maintenance.py" "$@" |
              kn create -f - -o 'jsonpath={.metadata.name}{"|"}{.metadata.uid}') ||
        block 'maintenance creation unconfirmed. Inspect Jobs and the audit before retrying'
    IFS='|' read -r name uid <<<"$created"
    [[ $name == "maintenance-$1-"* && $name =~ ^[a-z0-9-]{1,63}$ && $uid =~ ^[a-f0-9-]{36}$ ]] ||
        block 'invalid maintenance identity. Inspect Jobs and the audit'
    if [[ $1 =~ ^(bootstrap|enroll|rotate)$ && $name != "$2" ]]; then
        block 'unexpected credential Job. Inspect Jobs and the audit'
    fi
    echo "job.batch/$name UID $uid"
    if ! python3 -IB "$RELEASE_ROOT/ops/maintenance_status.py" wait "$name" "$uid" 7>&- 8>&- 9>&-; then
        block "inspect job.batch/$name UID $uid and database audit before retrying"
    fi
    echo "job.batch/$name condition met"
    kn logs "job.batch/$name" || block "job.batch/$name completed but logs unavailable. Inspect audit before retrying"
}
finish_credential() {
    local result=$1 secret=$2 uid=$3
    trap - EXIT
    if ! python3 -IB "$RELEASE_ROOT/ops/maintenance_status.py" remove "$secret" "$uid" 7>&- 8>&- 9>&-; then
        block "verify cleanup of Secret $secret UID $uid and inspect database audit before retrying"
    fi
    exit "$result"
}
# A stalled pod must never be able to mount the next person's credentials.
# The subshell confines the cleanup trap to this specific maintenance job.
credential_job() (
    local id=$1 operation=$2 key=$3 input=$4 secret suffix secret_uid
    shift 4
    [[ $operation =~ ^(bootstrap|enroll|rotate)$ ]] || block 'account operation'
    suffix=$(openssl rand -hex 16)
    secret=maintenance-$operation-$suffix
    secret_uid=$(kn create secret generic "$secret" --from-file="$key=$input" -o 'jsonpath={.metadata.uid}' 2>/dev/null) ||
        block "creation of Secret $secret unconfirmed. Check this object before retrying"
    [[ $secret_uid =~ ^[a-f0-9-]{36}$ ]] || block "missing UID for Secret $secret. Inspect it before retrying"
    trap 'finish_credential "$?" "$secret" "$secret_uid"' EXIT
    echo "secret/$secret UID $secret_uid"
    maintenance "$id" "$operation" "$secret" "$@"
)
import_images() {
    local dir=$1 tag expected actual f
    for f in "$dir"/{engine,db,portal,prometheus,alertmanager}.tar; do
        /usr/local/bin/k3s ctr images import "$f" 9>&-
    done
    local pins
    pins=$(python3 -c 'import json,sys; [print(k,v) for k,v in json.load(open(sys.argv[1])).items()]' "$dir/images.lock.json")
    [[ -n $pins ]] || block "image pins missing"
    while read -r tag expected; do
        actual=$(/usr/local/bin/k3s crictl inspecti "$tag" 9>&- | python3 -c 'import json,sys;print(json.load(sys.stdin)["status"]["id"])')
        [[ $actual == "$expected" ]] || block "image $tag expected $expected"
    done <<<"$pins"
}
stage() {
    local stage_name=$1
    : "${profile:?}" "${node:?}" "${instance:?}" "${version:?}"
    shift
    python3 "$RELEASE_ROOT/ops/render.py" "$profile" "$node" "$instance" "$version" --stage "$stage_name" "$@" | kn apply --validate=strict -f -
}
wait_ready() {
    wait_rollout deployment/api
    wait_rollout deployment/portal
    if [[ $profile == standard ]]; then
        wait_rollout deployment/prometheus
        wait_rollout deployment/alertmanager
    fi
    kn get svc api -o jsonpath='{.spec.clusterIP}' >/etc/recon-metrics-ip
    chmod 0644 /etc/recon-metrics-ip
    "$RELEASE_ROOT/ops/render-nginx.sh" --apply "$1"
    "$RELEASE_ROOT/ops/verify.sh" --wait
    python3 "$RELEASE_ROOT/ops/runtime.py" frozen
}
install_units() {
    install -m 0644 "$RELEASE_ROOT"/deploy/systemd/recon-* /etc/systemd/system/
    install -m 0644 "$RELEASE_ROOT/deploy/nginx/logrotate" /etc/logrotate.d/recon-nginx
    systemctl daemon-reload
    systemctl enable recon-nginx.service recon-watchdog.timer recon-backup.timer recon-recover.service
    if [[ -f $RELEASE_ROOT/deploy/systemd/recon-logrotate.timer ]]; then
        systemctl enable recon-logrotate.timer
    elif [[ -f /etc/systemd/system/recon-logrotate.timer ]]; then
        # A compatible old package may only support the distribution policy.
        systemctl disable --now recon-logrotate.timer
    fi
}
# Include only executable test sources and public synthetic inputs. No local browser profiles or credentials.
stage_e2e() {
    local root=$1 side sample
    mkdir -p "$root"/tests/{e2e,golden} "$root"/tests/fixtures/{offset,multicurrency}/{A,B}
    cp "$RELEASE_ROOT"/{Makefile,portal.mk,ops.mk} "$root/"
    cp "$RELEASE_ROOT"/tests/e2e/{prepare,portal,check_logs}.py "$root/tests/e2e/"
    # Recompute the public A09–A11 summary when checking the evidence offline.
    cp "$RELEASE_ROOT"/tests/golden/offset.json "$root/tests/golden/"
    for sample in offset multicurrency; do
        for side in A B; do
            cp "$RELEASE_ROOT/tests/fixtures/$sample/$side"/{manifest.json,trades-001.csv} "$root/tests/fixtures/$sample/$side/"
        done
    done
}
