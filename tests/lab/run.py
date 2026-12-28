"""Run the release on disposable, offline virtual disks. No host block device is accepted."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import importlib.util
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import signal
import subprocess as sp
import sys
import tempfile
import time


LAB = Path(__file__).resolve().parent
TOP = LAB.parents[1]
BASE_SHA = "28680fe5b371a5a82ebf43a31926e086a168e59949d03969c5093e7071f90b7f"
TOOLS = ("age-keygen blkid certutil curl genisoimage ip make mkfs.ext4 openssl qemu-img "
         "qemu-system-x86_64 ssh ssh-keygen tar").split()
VOLUMES = {"inbox": 0, "uploads": 10001, "archive": 10001, "reports": 10001,
           "work": 10001, "pgdata": 999, "backup": 0}


def require(condition, message):
    if not condition:
        raise SystemExit("BLOCKED " + message)


def log(*values):
    print(datetime.now(timezone.utc).isoformat(timespec="seconds"), *values, flush=True)


@contextmanager
def timed(stage):
    # Measure from the host so a guest clock correction or reboot cannot
    # shorten a change. Never log SSH arguments, input or output here.
    log("Starting guest stage",stage)
    started=time.monotonic_ns()
    yield
    elapsed=(time.monotonic_ns()-started)//1_000_000
    log("Guest stage",stage,"completed in",elapsed,"ms")


def run(*args, **options):
    options.setdefault("check", True)
    return sp.run(args, **options)


def output(*args):
    return sp.check_output(args, text=True).strip()


def volumes(table):
    result = []
    for line in table.splitlines():
        vol, mount, label, uid, size = line.split()
        require(vol in VOLUMES and uid == str(VOLUMES[vol]), "volume name or owner")
        expected = "/mnt/recon-backup" if vol == "backup" else "/srv/recon/" + vol
        require(mount == expected and label == "RECON_" + vol.upper(), "volume path or label")
        require(re.fullmatch("[1-9][0-9]?Gi", size), "volume size")
        result.append((vol, mount, label, uid, int(size[:-2])))
    require([v[0] for v in result] == list(VOLUMES), "seven ordered filesystems required")
    return result


def resources(profile):
    require(profile in ("compact", "standard"), "unknown resource profile")
    return (8, 16384) if profile == "standard" else (4, 8448)


def check_files(version, base, pkg, parent, profile="compact"):
    resources(profile)
    require(os.getuid() != 0 and os.geteuid() != 0, "unprivileged runner required")
    require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(-[a-zA-Z0-9.-]+)?", version), "version")
    require(parent.is_dir() and not parent.is_relative_to(TOP) and "," not in str(parent),
            "choose a scratch directory outside the repository")
    free_gib = 41 if profile == "standard" else 25
    require(shutil.disk_usage(parent).free >= free_gib << 30, f"{free_gib} GiB scratch space required")
    require(base.is_file() and not base.is_symlink(), "regular Fedora 44 cloud image required")
    require(pkg.is_dir() and pkg.name == "recon-ops-" + version + "-linux-amd64", "release path")
    for tool in TOOLS:
        require(shutil.which(tool), "missing " + tool)
    require(importlib.util.find_spec("playwright"), "Python Playwright required")
    with base.open("rb") as f:
        require(hashlib.file_digest(f, "sha256").hexdigest() == BASE_SHA, "Fedora 44 digest")
    log("Fedora 44 Generic x86_64", BASE_SHA)
    run(sys.executable, "-B", TOP/"ops/release.py", "verify", pkg, version)
    return volumes((pkg/"deploy/storage/volumes.tsv").read_text())


def prepare(instance, base, pkg, layout, hostname="recon-check"):
    require(hostname in ("recon-check","recon-new"), "unexpected host name")
    # Create an empty overlay. Firmware, boot disk, optical drives and data
    # files all live in one newly created private directory.
    run("cp", "--reflink=auto", base, "base.qcow2")
    with open("base.qcow2", "rb") as f:
        require(hashlib.file_digest(f, "sha256").hexdigest() == BASE_SHA, "base changed")
    run("qemu-img", "create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", "base.qcow2",
        "system.qcow2", "64G")
    for key in ["client", "host"]:
        run("ssh-keygen", "-q", "-N", "", "-t", "ed25519", "-C", "recon-check", "-f", key)
    Path("known").write_text("[127.0.0.1]:22440 " + Path("host.pub").read_text())
    Path("user-data").write_text((LAB/"cloud-init.yaml").read_text()
                                 .replace("hostname: recon-check", "hostname: "+hostname)
                                 .replace("@CLIENT@", Path("client.pub").read_text().strip())
                                 .replace("@HOST@", Path("host.pub").read_text().strip())
                                 .replace("@KEY@", "\n    ".join(Path("host").read_text().splitlines()))
                                 .replace("@INSTANCE@", instance))
    Path("meta-data").write_text(f"instance-id: {instance}\nlocal-hostname: {hostname}\n")
    run("genisoimage", "-q", "-o", "cloud.iso", "-V", "cidata", "-J", "-R", "user-data", "meta-data")
    run("genisoimage", "-q", "-l", "-iso-level", "3", "-R", "-V", "RECON", "-o", "release.iso",
        "-graft-points", pkg.name + "=" + str(pkg))
    Path("tls").mkdir()
    run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=lab-ca",
        "-days", "4", "-addext", "basicConstraints=critical,CA:true", "-addext",
        "keyUsage=critical,keyCertSign,cRLSign", "-keyout", "ca.key", "-out", "tls/ca.crt",
        stderr=sp.DEVNULL)
    run("openssl", "req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=localhost",
        "-keyout", "tls/portal.key", "-out", "request", stderr=sp.DEVNULL)
    Path("extensions").write_text("basicConstraints=critical,CA:false\n"
                                  "subjectAltName=IP:127.0.0.1\nextendedKeyUsage=serverAuth\n")
    run("openssl", "x509", "-req", "-in", "request", "-CA", "tls/ca.crt", "-CAkey", "ca.key",
        "-CAcreateserial", "-days", "3", "-out", "tls/portal.crt", "-extfile", "extensions")
    # Leave a full day remaining when the installer checks the certificate,
    # even after provisioning and booting the isolated guest.
    run("openssl", "x509", "-noout", "-checkend", "90000", "-in", "tls/portal.crt")
    run("openssl", "verify", "-CAfile", "tls/ca.crt", "-verify_ip", "127.0.0.1", "tls/portal.crt")
    run("age-keygen", "-o", "recovery.key", stderr=sp.DEVNULL)
    Path("tls/recovery.age").write_text(output("age-keygen", "-y", "recovery.key") + "\n")
    disks = []
    with Path("tls/volumes").open("x") as vf:
        for name, mount, label, uid, size in layout:
            path = Path(name + ".raw")
            with path.open("xb") as f:
                f.truncate((size + size//2 + 2) << 30)
            require(path.is_file() and not path.is_symlink(), "sparse file only")
            run("mkfs.ext4", "-q", "-m", "1", "-L", label, "-O", "quota,project", "-E",
                "lazy_itable_init=1,lazy_journal_init=1", path)
            uuid = output("blkid", "-s", "UUID", "-o", "value", path)
            require(re.fullmatch(r"[a-f0-9-]{36}", uuid), "filesystem UUID")
            print(name, mount, label, uid, uuid, file=vf)
            disks += ["-drive", f"if=virtio,file={path},format=raw,cache=none,aio=native,discard=unmap"]
    return disks


SSH = ["ssh", "-F", "/dev/null", "-p", "22440", "-i", "client", "-o", "UserKnownHostsFile=known",
       "-o", "GlobalKnownHostsFile=/dev/null", "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes",
       "-o", "IdentitiesOnly=yes", "-o", "HostKeyAlgorithms=ssh-ed25519", "-o", "ConnectTimeout=8",
       "-o", "ServerAliveInterval=45", "-o", "ExitOnForwardFailure=yes"]
TARGET = "labuser@127.0.0.1"


@contextmanager
def service(*args):
    proc = sp.Popen(args)
    try:
        yield proc
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=25)
            except sp.TimeoutExpired:
                proc.kill()
                proc.wait()


def memory_backend(profile, mode=None):
    resources(profile)
    if mode is None:
        mode = os.environ.get("RECON_LAB_RAM", "auto")
    require(mode in ("auto", "anonymous"), "RECON_LAB_RAM must be auto or anonymous")
    return "file" if profile == "standard" and mode == "auto" else "anonymous"


def boot_args(disks, profile="compact", mode=None):
    cpus, memory = resources(profile)
    machine = "q35"
    extra = []
    if memory_backend(profile, mode) == "file":
        # A private file mapping lets the host reclaim guest cache pages.
        # QEMU opens an anonymous file in the temporary ram directory.
        machine += ",memory-backend=guestmem"
        extra = ["-object", f"memory-backend-file,id=guestmem,size={memory}M,mem-path=ram,share=on"]
    return ["qemu-system-x86_64", "-name", "recon-check", "-nodefaults", "-no-user-config",
            *extra, "-machine", machine, "-accel", "tcg,thread=multi,tb-size=768", "-cpu", "max", "-smp", str(cpus),
            "-m", str(memory), "-display", "none", "-serial", "file:serial", "-monitor", "none",
            "-netdev", "user,id=lab,hostfwd=tcp:127.0.0.1:22440-:22",
            "-device", "virtio-net-pci,netdev=lab", "-device", "virtio-rng-pci",
            "-drive", "file=system.qcow2,if=virtio,format=qcow2,cache=writeback,discard=unmap",
            "-drive", "file=cloud.iso,media=cdrom,format=raw,readonly=on",
            "-device", "virtio-scsi-pci,id=scsi0",
            "-drive", "file=release.iso,id=release,if=none,media=cdrom,format=raw,readonly=on",
            "-device", "scsi-cd,bus=scsi0.0,drive=release,id=cd0", *disks]


def wait_boot(vm, instance, rebooted=False, hostname="recon-check"):
    require(hostname in ("recon-check","recon-new"), "unexpected host name")
    until = time.monotonic() + 480
    while time.monotonic() < until:
        require(vm.poll() is None, "guest stopped before becoming ready")
        cmd = (f'test "$(cat /var/lib/recon-lab-id)" = {instance} && test "$(hostname)" = {hostname} && '
               'test "$(systemd-detect-virt)" = qemu && '
               'test "$(timedatectl show -p NTPSynchronized --value)" = yes')
        if rebooted:
            cmd += ' && test "$(cat /proc/sys/kernel/random/boot_id)" != "$(sudo cat /root/lab-input/prior-boot)"'
        if sp.call([*SSH, TARGET, cmd], stdout=sp.DEVNULL, stderr=sp.DEVNULL) == 0:
            return
        time.sleep(4)
    raise SystemExit("BLOCKED guest failed to boot, SSH identity mismatch or clock not synchronized")


def identities(instance):
    home = Path.cwd()/"browser"
    home.mkdir()
    run(sys.executable, "-B", TOP/"tests/e2e/prepare.py", "--instance", instance,
        "--ca-file", "tls/ca.crt", "--output", "seed")
    for sub in (".pki/nssdb", ".local/share/pki/nssdb"):
        dest = home/sub
        dest.mkdir(parents=True)
        run("certutil", "-d", "sql:" + str(dest), "-N", "--empty-password")
        run("certutil", "-d", "sql:" + str(dest), "-A", "-n", "recon-check",
            "-t", "C,,", "-i", "tls/ca.crt")
    return dict(os.environ, HOME=str(home), E2E_INSTANCE=instance, RECON_LAB_VERIFY_POINT="1",
                E2E_CONFIG=str(Path.cwd()/"seed/e2e.json"), XDG_DATA_HOME=str(home/".local/share"),
                XDG_CONFIG_HOME=str(home/".config"))


def send_inputs(instance, bootstrap=True):
    # No password, host key, CA signing key or recovery private key is put
    # into command-line arguments. Only the TLS server key and synthetic
    # bootstrap travel to the guest in this private SSH stream.
    hostname = "recon-check" if bootstrap else "recon-new"
    command = (f'test "$(cat /var/lib/recon-lab-id)" = {instance} && '
               f'test "$(systemd-detect-virt)" = qemu && test "$(hostname)" = {hostname} && '
               'sudo test ! -e /etc/recon/instance && sudo mkdir -m 0700 /root/lab-input && '
               'sudo tar -xf - -C /root/lab-input --no-same-owner')
    shutil.copyfile(LAB/"pressure.py", "pressure.py")
    shutil.copyfile(TOP/"ops/tests/monitoring.py", "monitoring.py")
    shutil.copyfile(LAB/"upgrade.sh","upgrade.sh")
    shutil.copyfile(LAB/"accounts.sh","accounts.sh")
    shutil.copyfile(LAB/"roster.sh","roster.sh")
    shutil.copyfile(LAB/"diagnostics.py","diagnostics.py")
    shutil.copyfile(LAB/"pod_logs.py","pod_logs.py")
    paths = ["tls", "pressure.py", "monitoring.py", "upgrade.sh", "accounts.sh", "roster.sh",
             "diagnostics.py", "pod_logs.py"]
    if bootstrap:
        paths.append("seed/bootstrap.json")
    data = sp.check_output(["tar", "-cf", "-", *paths])
    run(*SSH, TARGET, command, input=data, timeout=90)


def guest_command(instance, version, profile, script="guest.sh"):
    payload = (LAB/script).read_bytes()

    def guest(stage, *extra, **opts):
        args = shlex.join(["sudo", "bash", "-se", "--", instance, version, stage, profile, *extra])
        return run(*SSH, TARGET, args, input=payload, timeout=3600, **opts)
    return guest


@contextmanager
def tunnel():
    with service(*SSH, "-N", "-L", "127.0.0.1:8443:127.0.0.1:8443", TARGET):
        run("curl", "--noproxy", "*", "--cacert", "tls/ca.crt", "--retry-connrefused",
            "--retry", "6", "--max-time", "25", "-fsS", "https://127.0.0.1:8443/ops/readyz")
        yield


def exercise(instance, version, pkg, disks, action, profile, next_version=None):
    env = identities(instance)
    guest = guest_command(instance,version,profile)
    record = None
    cpus, memory = resources(profile)
    backend = memory_backend(profile)
    if backend == "file":
        Path("ram").mkdir(mode=0o700)
    log(f"Guest TCG {cpus} vCPU {memory} MiB host memory {backend}")
    log(f"Starting disposable QEMU guest, {profile}, {cpus} vCPU, {memory} MiB, no KVM")
    with service(*boot_args(disks, profile)) as vm:
        wait_boot(vm, instance)
        log("Guest SSH host key matched, clock synchronized")
        send_inputs(instance)
        with timed("install"):
            guest("install")
        with timed("activate"):
            guest("activate")
        try:
            with timed("browser"), tunnel():
                log("Running the shipped browser suite")
                run("make", "-C", pkg, "test-e2e", env=env, timeout=1500)
        except (sp.CalledProcessError,sp.TimeoutExpired):
            log("Browser failed. Sampling bounded guest status and timings before shutdown.")
            guest("browser-failure",check=False)
            raise
        with timed("verification"):
            guest("verify")
            Path("logs").mkdir()
            with open("logs/services", "xb") as logs:
                guest("logs", stdout=logs)
            run(sys.executable, "-B", pkg/"tests/e2e/check_logs.py", "seed/e2e.json", "logs")
        with timed("reinstall"):
            guest("reinstall")
        if profile == "standard":
            log("Checking standard API scrape, loss alert, resolution and queue depth")
            with timed("monitor"):
                guest("monitor")
        if action == "test-lab-reboot":
            from reboot import recovery_test
            with timed("reboot"):
                recovery_test(instance, guest, lambda: wait_boot(vm, instance, True), tunnel, log)
            log("Checking work disk watermark and automatic retry")
            with timed("pressure"):
                guest("pressure")
        if action == "test-lab-migrate":
            from upgrade import migrate
            guest = migrate(instance,version,next_version,profile)
        if action == "test-lab-upgrade":
            from upgrade import cycle
            guest = cycle(instance,version,next_version,profile)
        guest("rotation")
        guest("handover")
        if action == "test-lab-rebuild":
            from replacement import checkpoint
            record = checkpoint(instance,version,profile)
        guest("shutdown")
        require(vm.wait(150) == 0, "unclean QEMU shutdown")
    log("PASS isolated TEST only. Cold install, browser, privacy, network policy and reinstall.")
    return record


def main(mode, version, image, release, scratch, action, profile, previous_dir):
    os.umask(0o077)
    require(action in {"test-lab", "test-lab-media", "test-lab-reboot", "test-lab-rebuild", "test-lab-upgrade", "test-lab-migrate"}, "action")
    require(mode in {"check", "isolated"}, "mode")
    memory_backend(profile)
    base = Path(image).absolute()
    pkg, parent = Path(release).resolve(), Path(scratch).resolve()
    layout = check_files(version, base, pkg, parent, profile)
    next_version, next_package = None, None
    if action in ("test-lab-upgrade","test-lab-migrate"):
        from upgrade import compatible
        require(previous_dir,"set RECON_LAB_PREVIOUS to a compatible prior release")
        prior = Path(previous_dir).resolve(strict=True)
        prior_version = (prior/"version").read_text().strip()
        require(layout == check_files(prior_version,base,prior,parent,profile), "different volume layout")
        compatible(prior,pkg,forward=action=="test-lab-migrate")
        if action=="test-lab-migrate":
            require(shutil.which("age") and (pkg/"db/migrations/015_evidence_hold.sql").is_file(),
                    "age and a target release with migration 015 required")
        next_version, next_package = version,pkg
        version, pkg = prior_version, prior
    if action == "test-lab-rebuild":
        free = 76 if profile == "standard" else 60
        require(shutil.disk_usage(parent).free >= free << 30, f"{free} GiB scratch for three guests")
        require(all((pkg/"ops"/f).is_file() for f in ("rebuild.sh","evidence-hold.sh")),
                "select a release with replacement and preservation support")
    if mode == "check":
        return
    require(tuple(line.split()[1] for line in output("ip", "-o", "link").splitlines()) == ("lo:",),
            "private loopback network required")
    require(not output("ip", "route") and not output("ip", "-6", "route", "show", "default"),
            "external route present")
    run("ip", "-br", "address")
    log("Only loopback, no external route")
    for key in ("PLAYWRIGHT_BROWSERS_PATH", "E2E_CHROMIUM"):
        if not os.environ.get(key):
            os.environ.pop(key, None)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    instance = "lab_check_" + secrets.token_hex(6)
    with tempfile.TemporaryDirectory(dir=parent, prefix="recon-offline-") as directory:
        os.chdir(directory)
        try:
            disks = prepare(instance, base, pkg, layout)
            require(any("0100007F:007B" in row for row in Path("/proc/net/udp").read_text().splitlines()),
                    "missing loopback NTP service")
            if action != "test-lab-media":
                if next_package:
                    from upgrade import change_media
                    disks += change_media(next_package)
                record = exercise(instance, version, pkg, disks, action, profile, next_version)
                if record:
                    from replacement import replace
                    with timed("replacement"):
                        replace(instance,version,profile,record,base,pkg,layout)
            else:
                identities(instance)
                log("Prepared private media, TLS identities, seven empty disks and isolated NTP. No guest booted.")
        finally:
            os.chdir(parent)


if __name__ == "__main__":
    require(len(sys.argv) == 9, "use make test-lab")
    main(*sys.argv[1:])
