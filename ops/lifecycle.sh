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
    sql_read "$(cat "$RELEASE_ROOT/deploy/backup/book.sql")" >"$1"
}
drain() {
    local id=$1 snapshots snapshot active i
    record_stage DRAIN_BEGIN "$id"
    if [[ $(sql_read 'select frozen from system_gate') != t ]]; then maintenance "$id" freeze; fi
    kn patch cronjob scan --type=merge -p '{"spec":{"suspend":true}}'
    kn get jobs -o custom-columns='NAME:.metadata.name,ACTIVE:.status.active,FAILED:.status.failed' >"$journal/jobs"
    kn scale deployment worker dispatch --replicas=0
    snapshots=$(mktemp "$journal/drain.XXXXXXXX")
    for ((i=0;i<90;i++)); do
        snapshot=$(kn get cronjobs,deployments,jobs,pods --request-timeout=15s -o json |
                   python3 -IB "$RELEASE_ROOT/ops/workloads.py") || block 'cannot verify workloads during drain'
        printf '%s\n' "$snapshot" >>"$snapshots"
        if [[ $snapshot == READY\ * ]]; then
            active=$(sql_read "select (select count(*) from attempt where state='RUNNING' and lease_until>clock_timestamp())
                   + (select count(*) from pending_download where outcome='IN_PROGRESS')") || block 'cannot verify outstanding work'
            [[ $active =~ ^[0-9]+$ ]] || block 'invalid outstanding work count'
            if [[ $active == 0 ]]; then break; fi
        fi
        sleep 2
    done
    (( i<90 )) || block 'jobs, leases or active downloads remain. inspect before retry'
    [[ $(sql_read "select count(*) from outbox where state='UNKNOWN'") == 0 ]] || block 'unknown delivery'
    [[ $(sql_read 'select count(*) from pending_download') == 0 ]] || block 'unresolved download. check review-download.sh --list'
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
    local id=$1 reviewed=$2 point=$3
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
    open_gate "$id" "$reviewed" "$change" "${action#--}" "$point"
    record_stage ACTIVE "$id"
}
