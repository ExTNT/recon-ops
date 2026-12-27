"""Exercise the actual work-volume watermark inside the one disposable guest."""

import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

WORK = Path("/srv/recon/work")
INBOX = Path("/srv/recon/inbox")
DAY = "2026-12-21"
GIB = 1 << 30


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def output(*args):
    return subprocess.check_output(args, text=True, timeout=60).strip()


def sql(query):
    return output(
        "/usr/local/bin/k3s",
        "kubectl",
        "--kubeconfig=/etc/rancher/k3s/k3s.yaml",
        "--request-timeout=30s",
        "-n",
        "recon",
        "exec",
        "db-0",
        "--",
        "psql",
        "-XAtq",
        "-U",
        "postgres",
        "-d",
        "recon",
        "-v",
        "ON_ERROR_STOP=1",
        "-c",
        "BEGIN READ ONLY; " + query + "; COMMIT",
    )


def reservation(total, available, block):
    # Only the freshly formatted 17 GiB test disk. Never fill a filesystem.
    require(
        16 * GIB < total < 18 * GIB
        and block == 4096
        and total >= available >= total * 9 // 10,
        "not the empty test volume",
    )
    return available - (total * 13 // 100 // block) * block


def require_guest(instance):
    require(
        re.fullmatch("lab_check_[0-9a-f]{12}", instance)
        and os.geteuid() == 0
        and socket.gethostname() == "recon-check"
        and output("systemd-detect-virt") == "qemu",
        "requires disposable QEMU",
    )
    for marker in (
        "/var/lib/recon-lab-id",
        "/etc/recon/instance",
        WORK / ".recon-instance",
    ):
        require(Path(marker).read_text().strip() == instance, "instance mismatch")
    require(
        Path("/etc/recon/environment").read_text().strip() == "isolated"
        and WORK.resolve() == WORK
        and WORK.is_mount(),
        "isolated work mount required",
    )
    uuids = [
        line.split()[4]
        for line in Path("/root/lab-input/tls/volumes").read_text().splitlines()
        if line.split()[:4] == ["work", str(WORK), "RECON_WORK", "10001"]
    ]
    require(
        len(uuids) == 1
        and re.fullmatch("[0-9a-f-]{36}", uuids[0])
        and output("findmnt", "-nro", "UUID,FSTYPE", "--mountpoint", WORK).split()
        == [uuids[0], "ext4"],
        "foreign work disk",
    )
    require(
        sql("select instance_id,frozen from system_gate") == instance + "|f"
        and sql("select id,mode from scope") == "TEST01|TEST"
        and sql("select count(*) from batch where state in ('QUEUED','RUNNING')")
        == "0",
        "expected idle TEST01",
    )


def space(phase):
    v = os.statvfs(WORK)
    total, usable = v.f_blocks * v.f_frsize, v.f_bavail * v.f_frsize
    print(
        phase,
        "epoch",
        int(time.time()),
        "work bytes",
        total,
        "available",
        usable,
        "pct",
        round(100 * usable / total, 3),
        flush=True,
    )
    return total, usable, v.f_frsize


def history():
    return sql("""select r.id,c.digest,r.state,d.id,d.state,v.id
                  from report r join candidate c on c.id=r.candidate_id
                  join delivery d on d.report_id=r.id join receipt v on v.delivery_id=d.id
                  order by r.id""")


def exercise(instance, prepared):
    require_guest(instance)
    target = INBOX / "TEST01" / DAY
    require(
        prepared.resolve() == prepared
        and prepared.parent.parent == INBOX
        and prepared.parent.name.startswith(".qa-pending.")
        and prepared.name == DAY
        and prepared.is_dir()
        and target.parent.resolve() == target.parent
        and not target.is_symlink()
        and not target.exists(),
        "need a fresh synthetic date",
    )
    saved = history()
    require(
        len(saved.splitlines()) == 2 and "|CURRENT|" in saved,
        "expected both revision receipts",
    )
    where = "scope_id='TEST01' and business_date='2026-12-21'"
    require(
        sql("select count(*) from batch where " + where) == "0", "date already in use"
    )
    size = reservation(*space("initial"))
    # The kernel frees these extents when the fd closes even on an interrupted SSH session.
    with tempfile.TemporaryFile(dir=WORK) as held:
        os.posix_fallocate(held.fileno(), 0, size)
        total, usable, _ = space("reserved")
        require(
            12 * total < 100 * usable < 14 * total, "reservation outside test bounds"
        )
        prepared.rename(target)
        directory = os.open(target.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        started = time.monotonic()
        while time.monotonic() - started < 390:
            row = sql(f"""select b.state,a.state,a.error_code,
                   (select count(*) from candidate c where c.batch_id=b.id),
                   (select count(*) from alert where {where} and code='RESOURCE_LIMIT' and object_key='worker'),
                   (select count(*) from input_manifest where {where} and state='VALIDATED')
                   from batch b join attempt a on a.batch_id=b.id where b.scope_id='TEST01'
                   and b.business_date='2026-12-21' order by a.id limit 1""")
            if row and "|RUNNING|" not in row:
                require(
                    row == "QUEUED|FAILED|RESOURCE_LIMIT|0|1|2",
                    "failed protection: " + row,
                )
                print(
                    "first attempt, candidates, alerts, validated manifests",
                    row,
                    flush=True,
                )
                break
            time.sleep(3)
        else:
            raise SystemExit("disk guard timeout")
        require(
            history() == saved, "published report or receipt changed during low disk"
        )
    total, usable, _ = space("released")
    require(100 * usable >= 90 * total, "reservation not released")
    started = time.monotonic()
    while time.monotonic() - started < 300:
        if sql("select state from batch where " + where) == "REVIEW_PENDING":
            break
        time.sleep(4)
    else:
        raise SystemExit("automatic retry timeout")
    final = sql("""select a.fence_token,a.state,c.summary->>'result',c.summary->>'matched',c.summary->>'conserved'
                   from batch b join attempt a on a.batch_id=b.id left join candidate c on c.attempt_id=a.id
                   where b.scope_id='TEST01' and b.business_date='2026-12-21' order by a.id""")
    print(final, flush=True)
    require(
        final == "1|FAILED|||\n2|SUCCEEDED|MATCHED|1200|true"
        and history() == saved
        and sql("select count(*) from report") == "2"
        and sql("select count(*) from receipt") == "2",
        "retry or historical consistency",
    )
    print(
        "A21 isolated guest. Automatic retry, conservation, report digests and receipt IDs verified."
    )


if __name__ == "__main__":
    exercise(sys.argv[1], Path(sys.argv[2]))
