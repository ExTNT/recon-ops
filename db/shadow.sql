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
    where b.scope_id=s.id and not d.frozen
      and (b.state='REVIEW_PENDING' or (b.state='PUBLISHED' and exists(
        select from report p where p.id=d.current_report_id and p.candidate_id=c.id and p.state='CURRENT')))
      and ma.state='VALIDATED' and mb.state='VALIDATED'
      -- The upload transaction (or inbox scan) can already have recorded
      -- a correction even when the new manifest has not been registered.
      and not exists(select from pending_input n where n.scope_id=b.scope_id and n.business_date=b.business_date
        and n.source_version>case when n.source='A' then ma.source_version else mb.source_version end)
      and not exists(select from input_manifest n where n.scope_id=b.scope_id and n.business_date=b.business_date
        and (n.error_code is null or n.error_code not in ('VERSION_CONFLICT','INVALID_CORRECTION','STALE_VERSION'))
        and n.source_version>case when n.source='A' then ma.source_version else mb.source_version end)),'[]'::json))
    from scope s join rule_version r on r.id=s.rule_id where s.enabled and s.id=:'shadow_scope';
