"""Rebuild a disposable TEST application across three mutually exclusive guests."""
import contextlib
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import time

from run import (SSH, TARGET, boot_args, guest_command, log, memory_backend, output, prepare, require, run,
                 send_inputs, service, tunnel, wait_boot)


LAB_ID = r"lab_check_[0-9a-f]{12}"
POINT = r"recon_[0-9]{8}T[0-9]{6}Z"
DIGEST = r"[a-f0-9]{64}"


def attach(disk, folder, name):
    """Attach only a previously created regular file, read-only even for guest root."""
    require(disk.is_file() and disk.resolve() == disk and disk.stat().st_uid == os.getuid()
            and name in ("source.raw","handoff.raw") and folder.resolve() == folder
            and not (folder/name).exists(), "unexpected prior volume")
    os.link(disk,folder/name)
    return ["-drive",f"if=virtio,file={name},format=raw,readonly=on,cache=none"]


def sign(root,action,old,new,version,backup,now,receipt=None):
    """Generate disposable test signatures on the harness side. No private key in a guest."""
    require(re.fullmatch(LAB_ID,old) and re.fullmatch(LAB_ID,new) and old != new
            and action in ("prepare-rebuild","rebuild") and re.fullmatch(POINT,backup)
            and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?",version),
            "non-lab change")
    change = "QA_PREPARE" if action == "prepare-rebuild" else "QA_REBUILD"
    fields = dict(test_only=True,approved=True,instance=new,source_instance=old,change=change,
                  old_writer_fenced=True,from_version=version,to_version=version,actions=[action],
                  backup=backup,reason="Isolated TEST01 only. No real signature or production authority.",
                  operator="QA_SYNTHETIC_OPERATOR",reviewer="QA_SYNTHETIC_REVIEW",
                  starts=(now-dt.timedelta(minutes=1)).isoformat(),expires=(now+dt.timedelta(hours=2)).isoformat())
    path = root/(change+".json")
    if action == "rebuild":
        require(receipt and re.fullmatch(POINT,receipt["point"]) and
                re.fullmatch(DIGEST,receipt["transfer"]) and re.fullmatch(DIGEST,receipt["book"]),
                "missing TEST inventory")
        fields.update(source_point=receipt["point"],transfer_sha256=receipt["transfer"],
                      post_point_reconciled=True)
        review = json.dumps(dict(source=old,target=new,**receipt,
                                 note="Isolated TEST01 only. Old guest powered off. Two ACKED. No later delivery."),
                            sort_keys=True).encode()
        fields["delivery_review_sha256"] = hashlib.sha256(review).hexdigest()
        with Path(str(path)+".review").open("xb") as f:
            f.write(review)
    return sign_record(root, path, fields, action=="prepare-rebuild")


def sign_record(root, path, fields, create):
    key = root/"test-only-review.key"
    if create:
        require(not key.exists(),"test signer already exists")
        run("openssl","genpkey","-algorithm","EC","-pkeyopt","ec_paramgen_curve:P-256","-out",key)
        run("openssl","pkey","-in",key,"-pubout","-out",root/"incident-review.pub")
    with path.open("x") as f:
        json.dump(fields,f,sort_keys=True)
    run("openssl","dgst","-sha256","-sign",key,"-out",str(path)+".sig",path)
    return path


def order(root, instance, version, point, now, action):
    require(re.fullmatch(LAB_ID,instance) and re.fullmatch(POINT,point) and
            re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+(?:-[A-Za-z0-9.-]+)?",version)
            and action in ("hold-evidence","release-evidence"),"not a lab preservation order")
    place = action == "hold-evidence"
    change = "QA_HOLD" if place else "QA_RELEASE"
    data = dict(instance=instance,change=change,actions=[action],scope_id="TEST01",hold_id="QA_HOLD",
                from_version=version,to_version=version,backup=point,approved=True,test_only=True,
                reason="Disposable TEST01 only. No real approval.",operator="QA_OPERATOR",reviewer="QA_REVIEW",
                starts=(now-dt.timedelta(minutes=1)).isoformat(),expires=(now+dt.timedelta(hours=1)).isoformat())
    return sign_record(root,root/(change+".json"),data,place)


def transmit(instance, folder, files):
    # Exact file sets prevent test keys or seed files from travelling with a review.
    routes = {
        ("recovery.key","incident-review.pub","QA_PREPARE.json","QA_PREPARE.json.sig"):
            ("recon-check","replacement"),
        ("incident-review.pub","QA_REBUILD.json","QA_REBUILD.json.sig","QA_REBUILD.json.review"):
            ("recon-new","replacement"),
        ("incident-review.pub","QA_HOLD.json","QA_HOLD.json.sig"):("recon-check","preservation"),
        ("incident-review.pub","QA_RELEASE.json","QA_RELEASE.json.sig"):("recon-new","preservation"),
    }
    require(re.fullmatch(LAB_ID,instance) and tuple(files) in routes and
            all((folder/f).is_file() and (folder/f).resolve()==folder/f for f in files),"refusing unrelated files")
    hostname,dest = routes[tuple(files)]
    command = (f'test "$(cat /var/lib/recon-lab-id)" = {instance} && test "$(hostname)" = {hostname} && '
               'test "$(systemd-detect-virt)" = qemu && test "$(sudo cat /etc/recon/environment)" = isolated && '
               f'sudo mkdir -m0700 /root/{dest} && sudo tar -xf - -C /root/{dest} --no-same-owner')
    data = subprocess.check_output(["tar","-cf","-","-C",folder,*files])
    run(*SSH,TARGET,command,input=data,timeout=90)


def result(guest,stage,*args):
    response = guest(stage,*args,stdout=subprocess.PIPE,check=False)
    print(response.stdout.decode(errors="replace"),end="",flush=True)
    response.check_returncode()
    rows = [line.split() for line in response.stdout.decode().splitlines() if line.startswith("WITNESS ")]
    require(len(rows)==1,"missing or ambiguous guest witness")
    return rows[0][1:]


def preservation(folder,instance,version,profile,action):
    point=output(*SSH, TARGET, "sudo cat /mnt/recon-backup/latest")
    signed=order(folder,instance,version,point,dt.datetime.now(dt.timezone.utc),action)
    transmit(instance,folder,["incident-review.pub",signed.name,signed.name+".sig"])
    guest_command(instance,version,profile)(action)


def checkpoint(old,version,profile):
    folder=Path.cwd()/"source-orders"
    folder.mkdir(mode=0o700)
    preservation(folder,old,version,profile,"hold-evidence")
    guest = guest_command(old,version,profile,"replacement.sh")
    point,book,system,epoch,creds,deliveries = result(guest,"checkpoint")
    require(re.fullmatch(POINT,point) and all(re.fullmatch(DIGEST,x) for x in (book,creds,deliveries))
            and system.isdecimal() and epoch.isdecimal(),"primary evidence")
    return dict(point=point,book=book,system=system,epoch=int(epoch),creds=creds,deliveries=deliveries)


def disk_id(path):
    value=output("blkid","-s","UUID","-o","value",path)
    require(re.fullmatch(r"[a-f0-9-]{36}",value),"volume ID")
    return value


def replace(old,version,profile,record,base,pkg,layout):
    from reboot import configure, candidates
    parent=Path.cwd()
    new="lab_check_"+secrets.token_hex(6)
    started=time.monotonic()
    lag=round(time.time()-record["epoch"])
    require(0 <= lag <= 900, "primary checkpoint age at shutdown")
    log("Source no longer running. Point age at shutdown",lag,"s. Starting recovery-only host.")
    keys=json.loads((parent/"seed/e2e.json").read_bytes())
    require(keys["instance"]==old and keys["mode"]=="TEST" and keys["scope_id"]=="TEST01"
            and keys["environment"]=="isolated" and keys["confirm"]=="RUN-ISOLATED-E2E","TEST credentials")
    restore=parent/"restore"
    restore.mkdir(mode=0o700)
    with contextlib.chdir(restore):
        drives=prepare(new,base,pkg,[row for row in layout if row[0]=="work"])
        drives+=attach(parent/"backup.raw",restore,"source.raw")
        handoff=restore/"handoff.raw"
        with handoff.open("xb") as f:
            f.truncate(8 << 30)
        run("mkfs.ext4","-q","-m","1","-L","RECON_HANDOFF",handoff)
        drives+=["-drive","if=virtio,file=handoff.raw,format=raw,cache=none,discard=unmap"]
        uuids=[disk_id(f) for f in ("source.raw","work.raw","handoff.raw")]
        require(len(set(uuids))==3,"duplicate disk id")
        approval=sign(parent,"prepare-rebuild",old,new,version,record["point"],dt.datetime.now(dt.timezone.utc))
        guest=guest_command(new,version,profile,"replacement.sh")
        with service(*boot_args(drives,"compact")) as vm:
            wait_boot(vm,new)
            transmit(new,parent,["recovery.key","incident-review.pub",approval.name,approval.name+".sig"])
            digest,book=result(guest,"restore",old,record["point"],*uuids)
            require(re.fullmatch(DIGEST,digest) and book==record["book"],"restored book differs")
            guest("shutdown")
            require(vm.wait(150)==0,"unclean isolation shutdown")
        log("Standby stopped, exact book recovered. Preparing fresh installation.")
    target=parent/"target"
    target.mkdir(mode=0o700)
    with contextlib.chdir(target):
        drives=prepare(new,base,pkg,layout,"recon-new")
        drives+=attach(handoff,target,"handoff.raw")
        if memory_backend(profile)=="file":
            Path("ram").mkdir(mode=0o700)
        guest=guest_command(new,version,profile)
        stage=guest_command(new,version,profile,"replacement.sh")
        with service(*boot_args(drives,profile)) as vm:
            wait_boot(vm,new,hostname="recon-new")
            send_inputs(new,bootstrap=False)
            guest("install")
            point,system,credentials=result(stage,"vacant",uuids[-1])
            require(system.isdecimal() and system!=record["system"] and re.fullmatch(DIGEST,credentials)
                    and credentials!=record["creds"],"old credentials or cluster on replacement")
            approval=sign(parent,"rebuild",old,new,version,point,dt.datetime.now(dt.timezone.utc),
                          dict(transfer=digest,point=record["point"],book=book,delivery_digest=record["deliveries"]))
            transmit(new,parent,["incident-review.pub",approval.name,approval.name+".sig",approval.name+".review"])
            guest("bind")
            after,system2,credentials2,deliveries=result(stage,"bound")
            require(after==book and system==system2 and credentials==credentials2 and
                    deliveries==record["deliveries"],"replacement continuity mismatch")
            preservation(parent,new,version,profile,"release-evidence")
            guest("reopen")
            keys["ca_file"]=str(target/"tls/ca.crt")
            keys["instance"]=new
            with tunnel():
                configure(keys,new)
                guest("next-batches")
                candidates(keys,new)
            guest("verify")
            guest("shutdown")
            require(vm.wait(150)==0,"unclean replacement shutdown")
    elapsed=round(time.monotonic()-started,2)
    require(elapsed<=14400,"replacement exceeded 4 hours")
    log("PASS three TEST guests, frozen replacement, independent new backup, two batches, two historical receipts.",
        "Source point age",lag,"s, elapsed through final shutdown",elapsed,"s. Guest storage shares one host.")
