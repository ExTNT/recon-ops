"""Forward-only migrations and schema-preserving application rollback in TEST."""
import hashlib
import json
from pathlib import Path

from run import require, guest_command, log, run, tunnel, timed


def compatible(old, new, forward=False):
    def schema(pkg):
        return [(p.name,hashlib.sha256(p.read_bytes()).hexdigest())
                for p in sorted((pkg/'db/migrations').glob('*.sql'))]
    require((old/'version').read_text().strip() != (new/'version').read_text().strip(),
            "two different release identities required")
    before, after = schema(old), schema(new)
    require(before and before==after[:len(before)], "a release must not discard or change a migration")
    if forward:
        require(len(before)<len(after),"forward exercise requires an additional migration")
    else:
        require(before==after,"rollback requires identical schema")


def change_media(pkg):
    run("genisoimage", "-q", "-l", "-iso-level", "3", "-R", "-V", "RECON_NEXT", "-o", "next.iso",
        "-graft-points", pkg.name + "=" + str(pkg))
    return ["-drive","file=next.iso,id=next,if=none,media=cdrom,format=raw,readonly=on",
            "-device","scsi-cd,bus=scsi0.0,scsi-id=1,drive=next,id=cd1"]


def pending(instance, submit):
    from reboot import Session
    keys=json.loads(Path("seed/e2e.json").read_bytes())
    require(keys['instance']==instance and keys['mode']=='TEST' and keys['scope_id']=='TEST01'
            and keys['environment']=='isolated' and keys['confirm']=='RUN-ISOLATED-E2E',"isolated roster")
    with tunnel():
        op=Session(keys,'OPS')
        summary=op.get('dashboard?scope_id=TEST01')
        require(summary['instance_id']==instance and summary['mode']=='TEST','wrong target')
        query='replay-requests?scope_id=TEST01'
        reason="TEST01 rollback compatibility check on private media"
        if submit:
            require(not op.get(query)['items'],'unexpected pending request')
            data=dict(mode='CORRECTION',scope_id='TEST01',business_date='2026-12-18')
            preview=op.get('replay-previews',data)
            require(preview['expected_current_report_id']==2,'unexpected current revision')
            created=op.get('replay-requests',dict(**data,preview_id=preview['id'],
                           snapshot_id=preview['snapshot_id'],expected_current_report_id=2,reason=reason))
            require(created['state']=='PENDING','pending request not created')
        rows=Session(keys,'REVIEWER').get(query)['items']
        require(len(rows)==1 and rows[0]['state']=='PENDING' and rows[0]['expected_current_report_id']==2
                and rows[0]['reason']==reason, "lost pending request or changed revision")
        receipts=Session(keys,'RECIPIENT').get('receipts?scope_id=TEST01')['items']
        require(len(receipts)==2 and len({r['report_id'] for r in receipts})==2, "missing or duplicate receipt")
        digest=hashlib.sha256(json.dumps([rows,receipts],sort_keys=True).encode()).hexdigest()
        log("HTTPS independent REVIEWER and RECIPIENT read one PENDING replay and two receipts",digest)
        return digest


def migrate(instance,version,next_version,profile):
    from accounts import check_account
    original=pending(instance,True)
    with timed("QA_FORWARD"):
        guest_command(instance,version,profile)("change","upgrade",next_version,"QA_FORWARD")
    guest=guest_command(instance,next_version,profile)
    with timed("QA_MIGRATED"):
        guest("change","activate",next_version,"QA_MIGRATED")
    require(original==pending(instance,False),"migration changed pending request or receipts")
    check_account(instance,guest)
    require(original==pending(instance,False),"access change altered pending request or receipts")

    def after_revocation(stage):
        require(stage in ("verify","rotation","handover","shutdown"),"unexpected post-enrollment step")
        return guest(stage,"after-revocation")

    after_revocation("verify")
    log("PASS forward-only TEST migration",version,next_version,
        "published cases, roles, encrypted enrollment, password rotation, revocation and receipts verified")
    return after_revocation


def cycle(instance,version,next_version,profile):
    def step(current, action, destination, tag):
        guest=guest_command(instance,current,profile)
        with timed(tag):
            guest('change',action,destination,tag)
    step(version,"upgrade",next_version,"QA_UPGRADE")
    step(next_version,"activate",next_version,"QA_OPEN_NEXT")
    original=pending(instance,True)
    step(next_version,"rollback",version,"QA_ROLLBACK")
    step(version,"activate",version,"QA_BACK")
    require(original==pending(instance,False),"rollback changed pending replay or receipts")
    step(version,"upgrade",next_version,"QA_REAPPLY")
    step(next_version,"activate",next_version,"QA_RETURN")
    require(original==pending(instance,False),"re-upgrade altered pending replay or receipts")
    step(next_version,"drill",next_version,"QA_CUTOVER")
    require(original==pending(instance,False),"drain changed pending replay or receipts")
    log("PASS TEST release cycle",version,next_version,version,next_version,
        "same migrations, credentials, ledger and pending request, drain and resume")
    return guest_command(instance,next_version,profile)
