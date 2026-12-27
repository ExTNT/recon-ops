#!/usr/bin/env bash
# No default write mode. Bind the verb, explicit instance and approved change.
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "$0")/common.sh"
[[ $# == 1 && ( $1 == restore || $1 == cutover ) ]] || block 'drill restore|cutover'
if [[ -z ${RECON_DRILL_APPLY:-} ]]; then
    if [[ $1 == cutover ]]; then exec "$RELEASE_ROOT/ops/cutover.sh"; fi
    block 'restore preflight only. Use an isolated recovery host and set RECON_DRILL_APPLY=restore with the approved source, point, key and change.'
fi
[[ $RECON_DRILL_APPLY == "$1" && -n ${RECON_ISOLATED_INSTANCE:-} && -n ${RECON_DRILL_CHANGE:-} ]] ||
    block "need RECON_DRILL_APPLY=$1, RECON_ISOLATED_INSTANCE, RECON_DRILL_CHANGE"
if [[ $1 == cutover ]]; then
    exec "$RELEASE_ROOT/ops/cutover.sh" --drill "$RECON_ISOLATED_INSTANCE" "$RECON_DRILL_CHANGE"
fi
[[ -n ${RECON_RESTORE_SOURCE:-} && -n ${RECON_RESTORE_POINT:-} && -n ${RECON_RESTORE_KEY:-} ]] ||
    block 'RECON_DRILL requires RECON_RESTORE_SOURCE, RECON_RESTORE_POINT, RECON_RESTORE_KEY'
exec "$RELEASE_ROOT/ops/restore-isolated.sh" --restore "$RECON_RESTORE_SOURCE" "$RECON_ISOLATED_INSTANCE" \
    "$RECON_RESTORE_POINT" "$RECON_RESTORE_KEY" "$RECON_DRILL_CHANGE"
