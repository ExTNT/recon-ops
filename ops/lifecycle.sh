#!/usr/bin/env bash
# shellcheck shell=bash
# Defined after common.sh. A change journal is per approval, never a substitute for observing running state.
# shellcheck source=ops/common.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
record_stage() { printf '%s %s %s\n' "$(date -u +%FT%TZ)" "$1" "$2" | tee -a "${journal:?}/stages"; }
journal_open() {
    journal=/var/lib/recon/changes/$1
    install -d -m 0700 "$journal"
    if [[ -e $journal/approval ]]; then
        cmp "/etc/recon/changes/$1.json" "$journal/approval" || block 'approval changed'
    else
        cp "/etc/recon/changes/$1.json" "$journal/approval"
    fi
}
book() {
    sql_read "SELECT 'report',id::text,state FROM report
        UNION ALL SELECT 'receipt',id::text,delivery_id::text FROM receipt
        UNION ALL SELECT 'delivery',id::text,state FROM delivery
        UNION ALL SELECT 'outbox',id::text,state FROM outbox
        UNION ALL SELECT 'current',scope_id||':'||business_date,coalesce(current_report_id::text,'-') FROM day_control
        ORDER BY 1,2,3" >"$1"
}
drain() {
    local id=$1
    record_stage DRAIN_BEGIN "$id"
    if [[ $(sql_read 'select frozen from system_gate') != t ]]; then maintenance "$id" freeze; fi
    kn patch cronjob scan --type=merge -p '{"spec":{"suspend":true}}'
    kn get jobs -o custom-columns='NAME:.metadata.name,ACTIVE:.status.active,FAILED:.status.failed' >"$journal/jobs"
    kn scale deployment worker dispatch --replicas=0
    for ((i=0;i<90;i++)); do
        if [[ -z $(kn get pods -l 'app in (worker,dispatch,scan)' --field-selector=status.phase!=Succeeded,status.phase!=Failed -o name) &&
              $(sql_read "select count(*) from attempt where state='RUNNING' and lease_until>clock_timestamp()") == 0 ]]; then break; fi
        sleep 2
    done
    (( i<90 )) || block 'jobs or valid attempts remain. inspect jobs before retry'
    [[ $(sql_read "select count(*) from outbox where state='UNKNOWN'") == 0 ]] || block 'unknown delivery'
    if [[ -f $journal/before ]]; then
        book "$journal/resumed"
        cmp "$journal/before" "$journal/resumed" || block 'reconcile interrupted change'
    else
        book "$journal/.before"
        mv "$journal/.before" "$journal/before"
    fi
    record_stage DRAINED "$id"
}
resume_writer() {
    local id=$1
    [[ $(cat /etc/recon/output-owner) == "$id" ]] || block 'no exclusive output authorisation'
    [[ $(sql_read 'select frozen from system_gate') == t ]] || block 'not frozen'
    "$RELEASE_ROOT/ops/recover-boot.sh" --check
    "$RELEASE_ROOT/ops/verify.sh"
    book "$journal/after"
    if [[ -f $journal/before ]]; then cmp "$journal/before" "$journal/after" || block 'changed official or receipt records'; fi
    : "${action:?}"
    require_change "${change:?}" "$id" "${action#--}" "$(cat /etc/recon/installed)"
    [[ $(cat /etc/recon/output-owner) == "$id" ]] || block 'output ownership changed'
    kn scale deployment worker dispatch --replicas=1
    kn rollout status deployment/worker --timeout=80s
    kn rollout status deployment/dispatch --timeout=80s
    python3 "$RELEASE_ROOT/ops/runtime.py" prepared
    kn patch cronjob scan --type=merge -p '{"spec":{"suspend":false}}'
    python3 "$RELEASE_ROOT/ops/runtime.py" active
    require_change "$change" "$id" "${action#--}" "$(cat /etc/recon/installed)"
    [[ $(cat /etc/recon/output-owner) == "$id" ]] || block 'output ownership changed'
    record_stage READY_FROZEN "$id"
    maintenance "$id" open
    record_stage ACTIVE "$id"
}
