"""Create one disposable, rootless K3s node. Only the TEST harness uses this launcher."""

import fcntl
import os
import pwd
import re
import secrets
import shutil
import signal
import subprocess as sp
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

TOP = Path(__file__).resolve().parents[2]
FORWARD = Path("/proc/sys/net/ipv4/ip_forward")
SUDO = ["/usr/bin/sudo", "-n"]
MODES = ("test-k3s-check", "test-k3s-load")
HOST_PATH = "/usr/sbin:/usr/bin"


def check(value, reason):
    if not value:
        raise SystemExit("BLOCKED " + reason)


def workspace(top, account_home=None):
    # The pinned K3s release appends up to 60 bytes below this directory.
    # The filesystem name must also leave room for the trailing NUL.
    preferred = top / ".local"
    if len(os.fsencode(preferred)) <= 47:
        return preferred
    if account_home is None:
        # HOME is the transient work directory inside the test service.
        # Recompute the path from the real user in both user namespaces.
        uid = os.getuid()
        if uid == 0:
            uid = int(Path("/proc/self/uid_map").read_text().splitlines()[0].split()[1])
        check(uid > 0, "ordinary user required")
        account_home = Path(pwd.getpwuid(uid).pw_dir)
    fallback = account_home / ".recon-e2e"
    check(len(os.fsencode(fallback)) <= 47 and re.fullmatch(r"/[a-zA-Z0-9_./-]+", str(fallback)),
          "use a checkout path of at most 40 bytes for private K3s sockets")
    return fallback


def run(*args, timeout=30, **kw):
    return sp.run(args, check=True, timeout=timeout, **kw)


def output(*args):
    return run(*args, text=True, stdout=sp.PIPE).stdout.strip()


def unit(root):
    check(
        root.parent == workspace(TOP)
        and root.resolve() == root
        and re.fullmatch(r"native\.[a-zA-Z0-9_]{8}", root.name)
        and root.stat().st_uid == os.geteuid()
        and (root.stat().st_mode & 0o777) == 0o700,
        "unexpected private test directory",
    )
    return "recon-private-test-" + root.name.split(".")[1] + ".service"


def belongs(pid, service):
    proc = Path("/proc") / str(pid)
    return (
        pid > 1
        and proc.exists()
        and proc.stat().st_uid == os.getuid()
        and any(
            line.startswith("0::/") and service in line.split("/")
            for line in (proc / "cgroup").read_text().splitlines()
        )
    )


def environment(root):
    return {
        "PATH": HOST_PATH,
        "LANG": "C.UTF-8",
        "HOME": str(root),
        "XDG_RUNTIME_DIR": str(root / "rt"),
        "KUBECONFIG": str(root / "local.yaml"),
        "K3S_DATA_DIR": str(root / "data"),
        "GOMAXPROCS": "4",
    }


def serve():
    root = Path.cwd()
    check(os.getuid() != 0 and belongs(os.getpid(), unit(root)), "expected an unprivileged transient service")
    check(
        set(os.listdir("/sys/class/net")) == {"lo"}
        and not output("ip", "route")
        and not output("ip", "-6", "route", "show", "default"),
        "private loopback network required",
    )
    for _ in range(120):
        if FORWARD.read_text().strip() == "1":
            break
        time.sleep(0.1)
    else:
        raise SystemExit("private network unavailable")
    # Protect K3s startup diagnostics, which may contain its joining instructions.
    with (root / "start.log").open("xb") as log:
        os.dup2(log.fileno(), 1)
        os.dup2(log.fileno(), 2)
    env = environment(root)
    # Run the reaper separately from the K3s server. The pinned server's
    # rootless child consumes this socket after namespace creation.
    state = root / "data/rootless"
    env.update(_K3S_ROOTLESS_SOCK=str(state / "api.sock"))
    # Normal unpacked layer modes are necessary for non-root containers.
    # The outer directory is 0700. Kubeconfig is 0600.
    os.umask(0o022)
    cmd = [
        root / "rootlesskit",
        "--net=slirp4netns",
        "--disable-host-loopback",
        "--port-driver=builtin",
        "--pidns",
        "--utsns",
        "--ipcns",
        "--cgroupns",
        "--reaper=true",
        "--evacuate-cgroup2=k3s_evac",
        "--copy-up=/etc",
        "--copy-up=/var/run",
        "--copy-up=/run",
        "--copy-up=/var/lib",
        "--state-dir=" + str(state),
        root / "k3s",
        "server",
        "--rootless",
        "--data-dir",
        root / "data",
        "--node-name",
        "recon-bench",
        "--disable=traefik,servicelb,local-storage",
        "--disable-default-registry-endpoint",
        "--secrets-encryption",
        "--write-kubeconfig",
        env["KUBECONFIG"],
        "--write-kubeconfig-mode=600",
        "--private-registry",
        root / "registries.yaml",
        "--resolv-conf",
        root / "resolv.conf",
    ]
    os.execve(cmd[0], cmd, env)


# Enable forwarding only in systemd's temporary, loopback-only network.
# No arguments to this script are sourced from the package or kubeconfig.
ISOLATED_NETWORK = """
set -euo pipefail
export PATH=/usr/sbin:/usr/bin
[[ $(readlink /proc/self/ns/net) != "$1" && $(readlink /proc/self/ns/net) != "$(readlink /proc/1/ns/net)" &&
   $(ip -o link show |wc -l) == 1 && $(ip -o link show lo) == *LOOPBACK* &&
   -z $(ip route) && -z $(ip -6 route show default) ]] || exit 3
echo 1 > /proc/sys/net/ipv4/ip_forward
"""


def prepare(root, package):
    (root / "rt").mkdir()
    reaper = shutil.which("rootlesskit")
    check(
        reaper and output(reaper, "--version") == "rootlesskit version 2.3.6",
        "install RootlessKit 2.3.6 on the test host",
    )
    shutil.copyfile(reaper, root / "rootlesskit")
    (root / "rootlesskit").chmod(0o700)
    images = root / "data/agent/images"
    images.mkdir(parents=True)
    archive = "k3s-airgap-images-amd64.tar.zst"
    shutil.copyfile(package / archive, images / archive)
    shutil.copyfile(package / "deploy/k3s/registries.yaml", root / "registries.yaml")
    shutil.copyfile(package / "k3s", root / "k3s")
    (root / "k3s").chmod(0o700)
    (root / "resolv.conf").write_text("nameserver 192.0.2.1\noptions timeout:1 attempts:1\n")


def start(root, service, lifetime):
    hook = f"{sys.executable} -B {Path(__file__).resolve()} result"
    args = [
        "PrivateNetwork=yes",
        "PrivateTmp=yes",
        "Delegate=yes",
        "MemoryMax=8G",
        "MemorySwapMax=0",
        "CPUQuota=400%",
        "TimeoutStopSec=70s",
        "KillMode=mixed",
        "TimeoutStopFailureMode=kill",
        "LimitCORE=0",
        f"RuntimeMaxSec={lifetime}s",
        "ExecStopPost=" + hook,
    ]
    run(
        *SUDO,
        "/usr/bin/systemd-run",
        "--quiet",
        "--collect",
        "--unit=" + service,
        "--uid=" + str(os.getuid()),
        "--gid=" + str(os.getgid()),
        "--service-type=exec",
        "--working-directory=" + str(root),
        "--expand-environment=no",
        *(f"--property={v}" for v in args),
        "--",
        sys.executable,
        "-uB",
        Path(__file__).resolve(),
        "serve",
    )


def result():
    # systemctl stop can return zero after a timeout. Retain systemd's
    # service result before the transient unit is collected.
    root = Path.cwd()
    check(os.getuid() != 0 and belongs(os.getpid(), unit(root)), "unexpected service result context")
    result = os.environ["SERVICE_RESULT"]
    check(re.fullmatch("[a-z-]+", result), "unexpected service result")
    with (root / "result").open("x") as file:
        file.write(result)


def stop(root, service):
    if output("systemctl", "show", "-p", "ActiveState", "--value", service) != "inactive":
        run(*SUDO, "/usr/bin/systemctl", "stop", service, timeout=150)
    for _ in range(50):
        if output("systemctl", "show", "-p", "ActiveState", "--value", service) == "inactive":
            break
        time.sleep(0.1)
    if not (root / "result").is_file():
        return "unknown"
    outcome = (root / "result").read_text()
    return outcome if re.fullmatch("[a-z-]+", outcome) else "unknown"


def connect(root, service):
    parent = int(output("systemctl", "show", service, "-p", "MainPID", "--value"))
    check(belongs(parent, service), "wrong service or UID")
    host = os.readlink("/proc/self/ns/net")
    before = FORWARD.read_text()
    run(
        *SUDO,
        "/usr/bin/nsenter",
        f"--net=/proc/{parent}/ns/net",
        "--",
        "/bin/bash",
        "--noprofile",
        "--norc",
        "-ec",
        ISOLATED_NETWORK,
        "_",
        host,
    )
    check(FORWARD.read_text() == before, "host forwarding changed")
    print("Private loopback-only service. Host forwarding unchanged.", flush=True)
    pidfile = root / "data/rootless/child_pid"
    for _ in range(240):
        check(belongs(parent, service), "test server stopped at startup")
        if (
            (root / "local.yaml").is_file()
            and (root / "rt/k3s/containerd/containerd.sock").is_socket()
            and pidfile.is_file()
        ):
            pid = int(pidfile.read_text())
            proc = Path("/proc") / str(pid)
            check(
                belongs(pid, service)
                and (proc / "uid_map").read_text().splitlines()[0].split() == ["0", str(os.getuid()), "1"]
                and all(
                    os.readlink(proc / "ns" / key) != os.readlink("/proc/self/ns/" + key)
                    for key in ("net", "user", "mnt", "pid")
                ),
                "unexpected rootless process",
            )
            return pid
        time.sleep(0.5)
    raise SystemExit("timeout starting private runtime")


def dispose(root, identity):
    # Use the same subordinate IDs that populated containerd and local PVs.
    # There is no host root here. Accept only the original private directory.
    mapping = Path("/proc/self/uid_map").read_text().splitlines()
    check(
        os.geteuid() == 0
        and len(mapping) >= 2
        and int(mapping[0].split()[1]) > 0
        and mapping[0].split()[2] == "1"
        and all(int(line.split()[1]) > 0 for line in mapping),
        "cleanup requires an unprivileged user namespace",
    )
    service = unit(root)
    check(
        not (Path("/sys/fs/cgroup/system.slice") / service).exists()
        and not any(
            str(root) in line.split()[4] for line in Path("/proc/self/mountinfo").read_text().splitlines()
        ),
        "refusing to clean a mounted or running cluster",
    )
    stat = root.lstat()
    check(
        f"{stat.st_dev}.{stat.st_ino}" == identity and shutil.rmtree.avoids_symlink_attacks,
        "private directory identity changed",
    )
    shutil.rmtree(root)


def cleanup(root, identity):
    check(
        output("systemctl", "show", "-p", "ActiveState", "--value", unit(root)) == "inactive",
        "refusing to clean an active cluster",
    )
    run(
        "/usr/bin/unshare",
        "--user",
        "--map-root-user",
        "--map-auto",
        sys.executable,
        "-B",
        Path(__file__).resolve(),
        "dispose",
        root,
        identity,
        timeout=150,
    )


def check_host(mode, package):
    check(
        mode in MODES and os.getuid() != 0 and os.geteuid() == os.getuid(),
        "ordinary user and test mode required",
    )
    check(
        re.fullmatch(r"[/a-zA-Z0-9._-]+", str(TOP)) and Path("/sys/fs/cgroup/cgroup.controllers").exists(),
        "simple checkout path on a cgroup v2 Linux host required",
    )
    check(package.is_dir() and package == package.resolve(), "regular release directory required")
    version = (package / "version").read_text().strip()
    check(
        re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(-[a-zA-Z0-9.-]+)?", version)
        and package.name == "recon-ops-" + version + "-linux-amd64",
        "release name or version",
    )
    run(sys.executable, "-B", TOP / "ops/release.py", "verify", package, version, timeout=480)
    local = workspace(TOP)
    if local != TOP / ".local":
        check(local.parent.resolve() == local.parent and local.parent.stat().st_uid == os.getuid() and
              not local.parent.stat().st_mode & 0o022, "untrusted user home")
        print("Using a private directory under the account home to shorten K3s socket paths", flush=True)
    local.mkdir(mode=0o700, exist_ok=True)
    check(
        local.resolve() == local and local.is_dir() and local.stat().st_uid == os.getuid()
        and not local.stat().st_mode & (0o022 if local == TOP / ".local" else 0o077),
        "untrusted workspace",
    )
    check(shutil.disk_usage(local).free >= 30 << 30, "30 GiB free required")
    check(
        not Path("/etc/rancher/k3s/k3s.yaml").exists()
        and not Path("/etc/systemd/system/k3s.service").exists(),
        "use a dedicated test host",
    )
    if mode == "test-k3s-load":
        check(
            sp.run(["pgrep", "-x", "qemu-system-x86"], stdout=sp.DEVNULL, check=False).returncode == 1,
            "stop other guest workloads before measuring",
        )
    run("/usr/bin/unshare", "--user", "--map-root-user", "--map-auto", "/usr/bin/true")


def launch(mode, package):
    check_host(mode, package)
    local = workspace(TOP)
    with os.fdopen(
        os.open(local / "native.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "rb+"
    ) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        root = local / ("native." + secrets.token_hex(4))
        root.mkdir(mode=0o700)
        identity = f"{root.stat().st_dev}.{root.stat().st_ino}"
        service = unit(root)
        limit = 10800 if mode == "test-k3s-load" else 1200
        started = False
        pending = None
        evidence = TOP / "evidence" / datetime.now(UTC).strftime("k3s-load-%Y%m%dT%H%M%SZ")
        try:
            prepare(root, package)
            start(root, service, limit + 300)
            started = True
            pid = connect(root, service)
            env = environment(root)
            env["PATH"] = str(Path(sys.executable).parent) + ":" + HOST_PATH
            if mode == "test-k3s-load":
                from release_load import qualification_review, qualify

                check(evidence.resolve() == evidence, "linked evidence path")
                evidence.mkdir(parents=True)
                env["RECON_K3S_OUTPUT"] = str(evidence)
            run(
                "/usr/bin/nsenter",
                "--target=" + str(pid),
                "--user",
                "--mount",
                "--pid",
                "--net",
                "--",
                sys.executable,
                "-uB",
                TOP / "tests/bench/cluster.py",
                package,
                mode,
                cwd=TOP,
                env=env,
                timeout=limit,
            )
            if mode == "test-k3s-load":
                pending = qualification_review.read_json(root / "pending.json")
        finally:
            for sig in (signal.SIGTERM, signal.SIGINT):
                signal.signal(sig, signal.SIG_IGN)
            try:
                if started:
                    outcome = stop(root, service)
                    print("Temporary service result", outcome, flush=True)
            finally:
                cleanup(root, identity)
            print("Stopped and removed temporary TEST cluster.", flush=True)
        check(outcome == "success", "test service failed to stop cleanly")
        if pending is not None:
            pending.update(pgdata_state="shut down", service_result=outcome)
            qualify.save_result(evidence / "verified.json", pending)
            qualify.enforce_budget(qualification_review.review(evidence, package))
            print("Read-back verified for five journals, package, portal results and controlled shutdown")


def interrupted(sig, _):
    raise SystemExit(128 + sig)


if __name__ == "__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM, interrupted)
    if sys.argv[1:] == ["serve"]:
        serve()
    elif sys.argv[1:] == ["result"]:
        result()
    elif len(sys.argv) == 4 and sys.argv[1] == "dispose":
        dispose(Path(sys.argv[2]), sys.argv[3])
    else:
        check(len(sys.argv) == 3, "specify test mode and release")
        launch(sys.argv[1], Path(sys.argv[2]).absolute())
