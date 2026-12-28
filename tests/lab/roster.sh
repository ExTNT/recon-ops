#!/usr/bin/env bash
# The original eight identities must survive each change. Only the forward
# migration exercise enrolls an extra person. Do not print names or hashes.
guest_roster_sql() {
    local phase=bootstrap identities=8 grants=8 extra=true
    case "$1" in
        rotate) phase=granted ;;
        revoked) phase=revoked ;;
        verify|rotation|handover|shutdown)
            case ${2:-} in
                '') ;;
                after-revocation) phase=revoked ;;
                *) return 2 ;;
            esac
            ;;
    esac
    # Older test media do not yet have principal.provision_mode. Only the
    # successfully migrated instance may take the two branches below.
    if [[ $phase != bootstrap ]]; then
        identities=9
        extra="not exists (select from principal where provision_mode is distinct from 'TEST')
            and exists (select from principal where username='qa_newhire' and person='qa_person' and enabled)
            and (select count(*) from audit_event where action='ENROLL' and actor='system'
                 and scope_id='TEST01' and detail->>'username'='qa_newhire' and detail->>'mode'='TEST')=1"
        if [[ $phase == granted ]]; then
            grants=9
            extra+=" and exists (select from role_grant where username='qa_newhire'
                        and scope_id='TEST01' and role='AUDITOR')
                and not exists (select from audit_event where action='ROTATE' and detail->>'username'='qa_newhire')
                and (select count(*) from session where username='qa_newhire' and not revoked
                     and expires_at>clock_timestamp())=1"
        else
            extra+=" and not exists (select from session where username='qa_newhire' and not revoked)
                and (select count(*) from audit_event where action='ROTATE' and actor='system'
                     and detail->>'username'='qa_newhire')=1"
        fi
    fi
    # All interpolated terms above are constants, never stage arguments.
    cat <<SQL
WITH seed(role) AS (VALUES ('ADMIN'),('OPS'),('HANDLER'),('REVIEWER'),
                           ('SOURCE_A'),('SOURCE_B'),('RECIPIENT'),('AUDITOR'))
SELECT (select count(*) from scope)=1
   AND exists(select from scope where id='TEST01' and mode='TEST')
   AND (select count(*) from principal)=$identities
   AND (select count(*) from role_grant)=$grants
   AND (select count(*) from seed s
         join principal p on p.username='e2e_'||lower(s.role) and p.person='staff_'||lower(s.role) and p.enabled
         join role_grant g on g.username=p.username and g.scope_id='TEST01' and g.role=s.role)=8
   AND ($extra) AS roster_ok
SQL
}
