#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=ops/common.sh
source "$(dirname "$0")/common.sh"
[[ -n ${RECON_SHADOW_DIR:-} && -n ${RECON_SHADOW_INSTANCE:-} && -n ${RECON_SHADOW_TARGET:-} ]] || block 'A24 requires RECON_SHADOW_DIR, RECON_SHADOW_INSTANCE, RECON_SHADOW_TARGET and external approvals'
instance_id "$RECON_SHADOW_TARGET"
assert_instance "$RECON_SHADOW_INSTANCE"
dir=$RECON_SHADOW_DIR/$RECON_SHADOW_TARGET
[[ $(realpath -e "$dir") == "$dir" && -r $dir/baseline.sig ]] || block 'signed baseline required'
mode=${1:-first}
[[ $mode == first || $mode == prepare || $mode == five || $mode == activate ]] || block 'expected first|prepare|five|activate'
scope=$(python3 "$RELEASE_ROOT/ops/shadow.py" scope "$dir")
instance_id "$scope"
digest=$(sha256sum /srv/recon/current/recon | awk '{print $1}')
sql_admin "select json_build_object('scope_id',s.id,'mode',s.mode,'rule_id',s.rule_id,'config',r.config,
    'production_config',(select pr.config from scope live join rule_version pr on pr.id=live.rule_id
                          where live.id='$RECON_SHADOW_TARGET' and live.mode='PRODUCTION' and live.enabled),
    'delivered',exists(select from outbox o join report p on p.id=o.report_id where p.scope_id=s.id),
    'recipient',exists(select from role_grant where scope_id=s.id and role='RECIPIENT'),
    'candidates',coalesce((select json_agg(json_build_object('date',b.business_date,'rule',i.rule_id,
    'a',ma.digest,'b',mb.digest,'archive_a',ma.archive_key,'archive_b',mb.archive_key,'artifact',c.artifact,
    'digest',c.digest,'build',a.build,'db_ms',floor(extract(epoch from c.created_at-greatest(ma.created_at,mb.created_at))*1000)))
    from batch b join input_snapshot i on i.id=b.snapshot_id join input_manifest ma on ma.id=i.a
    join input_manifest mb on mb.id=i.b join candidate c on c.batch_id=b.id join attempt a on a.id=c.attempt_id
    join day_control d on d.scope_id=b.scope_id and d.business_date=b.business_date and d.target_revision=b.revision
    where b.scope_id=s.id and b.state in ('REVIEW_PENDING','PUBLISHED') and not d.frozen),'[]'::json))
    from scope s join rule_version r on r.id=s.rule_id where s.enabled and s.id='$scope'" |
    python3 "$RELEASE_ROOT/ops/shadow.py" "$dir" "$mode" "$RECON_SHADOW_INSTANCE" "$(cat /etc/recon/installed)" "$digest" "$scope"
