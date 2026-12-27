-- One consistent snapshot for the shadow ledger and production policy.
SELECT json_build_object('scope_id',s.id,'mode',s.mode,'rule_id',s.rule_id,'config',r.config,
    'production_config',(select pr.config from scope live join rule_version pr on pr.id=live.rule_id
                          where live.id=:'target_scope' and live.mode='PRODUCTION' and live.enabled),
    'delivered',exists(select from outbox o join report p on p.id=o.report_id where p.scope_id=s.id),
    'recipient',exists(select from role_grant where scope_id=s.id and role='RECIPIENT'),
    'candidates',coalesce((select json_agg(json_build_object('date',b.business_date,'rule',i.rule_id,
    'a',ma.digest,'b',mb.digest,'archive_a',ma.archive_key,'archive_b',mb.archive_key,'artifact',c.artifact,
    'digest',c.digest,'build',a.build,'db_ms',floor(extract(epoch from c.created_at-greatest(ma.created_at,mb.created_at))*1000)))
    from batch b join input_snapshot i on i.id=b.snapshot_id join input_manifest ma on ma.id=i.a
    join input_manifest mb on mb.id=i.b join candidate c on c.batch_id=b.id join attempt a on a.id=c.attempt_id
    join day_control d on d.scope_id=b.scope_id and d.business_date=b.business_date and d.target_revision=b.revision
    where b.scope_id=s.id and b.state in ('REVIEW_PENDING','PUBLISHED') and not d.frozen),'[]'::json))
    from scope s join rule_version r on r.id=s.rule_id where s.enabled and s.id=:'shadow_scope';
