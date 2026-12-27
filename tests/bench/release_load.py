"""Run the shipped images in a rootless, loopback-only test network on native Linux."""

import hashlib
import json
import os
import re
import secrets
import subprocess as sp
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import yaml
from live import SCOPE, TOP, Session, approve_calendar

# The bench and installed qualification runners share one measurement path.
sys.path.insert(0, str(TOP / "ops"))
import qualification_review
import qualify
from release import require

FLAGS = ["--pull", "never", "--read-only", "--security-opt", "no-new-privileges", "--cap-drop", "ALL"]
LOCAL = TOP / ".local"
STORE = LOCAL / "benchmark-images"
POD = [
    "podman",
    "--runtime",
    "runc",
    "--root",
    str(STORE / "storage"),
    "--runroot",
    str(STORE / "runtime"),
    "--events-backend=file",
]


def execute(*args, timeout=180, **opts):
    return sp.run(args, check=True, timeout=timeout, **opts)


def output(*args, timeout=180):
    return sp.check_output(args, text=True, timeout=timeout).strip()


def log(*values):
    print(datetime.now(UTC).isoformat(timespec="seconds"), *values, flush=True)


def launch(mode, release):
    require(os.getuid() != 0 and os.geteuid() != 0, "must run as an ordinary user")
    require(release.is_dir() and not release.is_symlink(), "regular release directory required")
    version = (release / "version").read_text().strip()
    require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(-[a-zA-Z0-9.-]+)?", version), "version")
    require(release.name == "recon-ops-" + version + "-linux-amd64", "unexpected package name")
    execute(sys.executable, "-B", TOP / "ops/release.py", "verify", release, version)
    for directory in [LOCAL, STORE]:
        directory.mkdir(exist_ok=True)
        st = directory.lstat()
        require(
            directory == directory.resolve() and st.st_uid == os.getuid() and not st.st_mode & 0o022,
            "untrusted private storage",
        )
    require(not any(c in str(TOP) for c in " \t\n:,"), "use a simple checkout path")
    require(os.statvfs(LOCAL).f_bavail * os.statvfs(LOCAL).f_frsize >= (30 << 30), "30 GiB free required")
    require(output(*POD, "info", "--format", "{{.Host.Security.Rootless}}") == "true", "rootless Podman required")
    locked = json.loads((release / "images.lock.json").read_text())
    for image in ("engine", "db", "portal"):
        ref = f"localhost/recon/{image}:{version}"
        execute(*POD, "load", "--quiet", "-i", release / (image + ".tar"))
        actual = output(*POD, "image", "inspect", ref, "--format", "{{.ID}}")
        require(locked[ref] == "sha256:" + actual, "mismatched container image")
        log(ref, actual)
    execute(*POD, "unshare", sys.executable, "-uB", __file__, "workspace", mode, release, timeout=21600)


def containers(release, instance):
    version = (release / "version").read_text().strip()
    rendered = output(sys.executable, "-B", release / "ops/render.py", "compact", "bench-node", instance, version)
    result = {}
    for doc in yaml.safe_load_all(rendered):
        if doc["kind"] not in ("Job", "Deployment", "StatefulSet", "CronJob"):
            continue
        spec = doc["spec"]
        if doc["kind"] == "CronJob":
            require(spec["schedule"] == "*/2 * * * *", "scan cadence changed")
            spec = spec["jobTemplate"]["spec"]
        (c,) = spec["template"]["spec"]["containers"]
        require(
            c["imagePullPolicy"] == "Never" and c["securityContext"]["readOnlyRootFilesystem"], "container policy"
        )
        result[c["name"]] = c
    require(
        set(result) == {"api", "worker", "db", "migrate", "portal", "scan", "dispatch"}, "compact workload set"
    )
    return result


class Stack:
    def __init__(self, release, root, work, instance):
        self.release, self.root, self.work, self.instance = release, root, work, instance
        self.spec = containers(release, instance)
        self.db = None
        self.ids = {}

    def prepare(self, database_host="127.0.0.1"):
        require(database_host in ("127.0.0.1","db"), "expected loopback or the private database service")
        for line in (self.release / "deploy/storage/volumes.tsv").read_text().splitlines():
            name, _, _, owner, _ = line.split()
            require(re.fullmatch("[a-z]+", name) and owner in {"0", "10001", "999"}, "volume metadata")
            path = self.root / name
            path.mkdir()
            (path / ".recon-instance").write_text(self.instance + "\n")
            (path / ".recon-instance").chmod(0o444)
            if name == "pgdata":
                (path / ".allow-init").write_text(self.instance + "\n")
                os.chown(path / ".allow-init", 999, 999)
            if name == "backup":
                (path / "pg").mkdir()
                os.chown(path / "pg", 999, 999)
            path.chmod(0o755 if name in ("inbox", "backup") else 0o700)
            os.chown(path, int(owner), int(owner))
        (self.root / "current").symlink_to(self.release, target_is_directory=True)
        passwords = {k: secrets.token_hex(32) for k in ["POSTGRES", "OWNER", "APP", "READ", "BACKUP"]}
        (self.work / "db.env").write_text("".join(f"{k}_PASSWORD={v}\n" for k, v in passwords.items()))
        for name in ["OWNER", "APP"]:
            (self.work / (name + ".env")).write_text(
                f"RECON_DSN=postgresql://recon_{name.lower()}:{passwords[name]}@{database_host}:5432/recon?sslmode=disable\n"
            )
        w = self.work
        execute(
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "2",
            "-subj",
            "/CN=isolated-root",
            "-addext",
            "basicConstraints=critical,CA:true",
            "-addext",
            "keyUsage=critical,keyCertSign,cRLSign",
            "-keyout",
            w / "ca.key",
            "-out",
            w / "ca.crt",
            stderr=sp.DEVNULL,
        )
        execute(
            "openssl",
            "req",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-subj",
            "/CN=localhost",
            "-keyout",
            w / "portal.key",
            "-out",
            w / "request",
            stderr=sp.DEVNULL,
        )
        (w / "extensions").write_text(
            "basicConstraints=critical,CA:false\nsubjectAltName=IP:127.0.0.1\nextendedKeyUsage=serverAuth\n"
        )
        execute(
            "openssl",
            "x509",
            "-req",
            "-in",
            w / "request",
            "-CA",
            w / "ca.crt",
            "-CAkey",
            w / "ca.key",
            "-CAcreateserial",
            "-days",
            "1",
            "-out",
            w / "portal.crt",
            "-extfile",
            w / "extensions",
        )
        execute(
            sys.executable,
            "-B",
            self.release / "tests/e2e/prepare.py",
            "--instance",
            self.instance,
            "--ca-file",
            w / "ca.crt",
            "--output",
            w / "seed",
        )
        for file in ("bootstrap.json", "e2e.json"):
            p = w / "seed" / file
            data = json.loads(p.read_text())
            require(data["scope_id"] == SCOPE and data["mode"] == "TEST", "invalid synthetic seed")
            data["users"] = [u for u in data["users"] if "RECIPIENT" not in u["roles"]]
            p.write_text(json.dumps(data))
        os.chown(w / "seed/bootstrap.json", 10001, 10001)

    def command(self, name, *, job=False, extra=(), args=None):
        spec = self.spec[name]
        limit = spec["resources"]["limits"]
        require(re.fullmatch("[0-9]+Mi", limit["memory"]), "unexpected memory units")
        mem = limit["memory"][:-2] + "m"
        cmd = [
            *POD,
            "run",
            "--rm" if job else "-d",
            *FLAGS,
            "--memory",
            mem,
            "--memory-swap",
            mem,
            "--cpus",
            limit["cpu"],
            "--network",
            "none" if name == "db" else "container:" + self.db,
        ]
        for volume in spec["volumeMounts"]:
            path = volume["mountPath"]
            if name == "db" and path == "/var/run/postgresql":
                path = "/run/postgresql"  # /var/run is a symlink inside the Debian image
            if path == "/mnt/recon-backup" or path.startswith("/srv/recon/"):
                src = self.root / volume["name"]
                mode = "ro" if volume.get("readOnly", False) else "rw"
                cmd += ["-v", f"{src}:{path}:{mode},z"]
            else:
                cmd += ["--tmpfs", f"{path}:mode=1777,size=128m"]
        if name == "portal":
            cmd += ["-e", "RECON_API=http://127.0.0.1:18081"]
        else:
            role = {"db": "db", "migrate": "OWNER"}.get(name, "APP")
            cmd += ["--env-file", self.work / (role + ".env"), "-e", "RECON_INSTANCE=" + self.instance]
            if name != "db":
                port = {"api": 18081, "worker": 18082, "dispatch": 18083}.get(name, 18084)
                cmd += ["-e", "RECON_PROFILE=compact", "-e", f"RECON_ADDR=127.0.0.1:{port}"]
        return [*cmd, *extra, spec["image"], *(spec.get("args", []) if args is None else args)]

    def start(self, name):
        cid = output(*self.command(name))
        require(re.fullmatch("[0-9a-f]{64}", cid), "expected a single container id")
        self.ids[name] = cid
        log("started", name)
        return cid

    def job(self, name, **opts):
        execute(*self.command(name, job=True, **opts), timeout=600, stdout=sp.DEVNULL)

    def init_db(self):
        self.db = self.start("db")
        for _ in range(90):
            if (
                sp.run(
                    [*POD, "exec", self.db, "pg_isready", "-h", "127.0.0.1", "-U", "postgres", "-d", "recon"],
                    timeout=10,
                    check=False,
                    stdout=sp.DEVNULL,
                    stderr=sp.DEVNULL,
                ).returncode
                == 0
            ):
                break
            require(
                output(*POD, "inspect", self.db, "--format", "{{.State.Running}}") == "true",
                "database process stopped before ready",
            )
            time.sleep(1)
        else:
            raise SystemExit("database did not start")
        require(
            self.sql(
                "select datcollate,datctype,pg_encoding_to_char(encoding) from pg_database "
                "where datname=current_database()"
            )
            == "C|C|UTF8",
            "database encoding",
        )
        self.backup("stanza-create")
        self.backup("check")
        self.job("migrate")
        self.job("migrate", args=["migrate"])
        seed = self.work / "seed/bootstrap.json"
        self.job(
            "migrate",
            extra=["-v", f"{seed}:/accounts/bootstrap.json:ro,z"],
            args=["bootstrap", "--config", "/accounts/bootstrap.json"],
        )
        self.verify_identity()
        digest = self.sql((self.release / "db/activation.sql").read_text())
        require(re.fullmatch("[0-9a-f]{64}", digest), "gate fingerprint")
        # This lifetime is only for the isolated TEST fixture. The installed
        # maintenance flow derives the gate deadline from the reviewed change.
        self.job("migrate", args=["gate", "open", digest, str(int(time.time()) + 120)])
        log("isolated TEST database", self.sql("show server_version"), "migrated, bootstrapped and activated")

    def sql(self, statement, *, verify=False):
        return output(
            *POD,
            "exec",
            self.db,
            "psql",
            "-XAtq",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "postgres",
            "-d",
            "recon",
            "-c",
            statement,
            timeout=330 if verify else 120,
        )

    def verify_identity(self):
        require(
            re.fullmatch(r"bench_[a-f0-9]{16}", self.instance)
            and self.sql("select instance_id from system_gate") == self.instance
            and self.sql("select id,mode from scope") == SCOPE + "|TEST"
            and self.sql(
                "select count(distinct username),count(*) filter(where role='RECIPIENT') from role_grant"
            )
            == "7|0"
            and self.sql("select count(*) from batch") == "0",
            "fresh isolated TEST database required",
        )

    def backup(self, *args):
        execute(*POD, "exec", self.db, "pgbackrest", "--stanza=recon", *args, timeout=1200, stdout=sp.DEVNULL)

    def cleanup(self):
        errors = []
        for cid in reversed(self.ids.values()):
            if sp.run(
                [*POD, "rm", "--force", "--time", "10", cid], timeout=90, check=False, stdout=sp.DEVNULL
            ).returncode:
                errors.append(cid)
        require(not errors, "failed to remove private containers " + str(errors))


def pid_of(cid):
    require(re.fullmatch("[0-9a-f]{64}", cid), "bad container id")
    pid = output(*POD, "inspect", cid, "--format", "{{.State.Pid}}")
    require(pid.isdigit() and int(pid) > 1, "expected running container")
    return Path("/proc") / pid


def check_container(cid, spec):
    proc = pid_of(cid)
    (line,) = (proc / "cgroup").read_text().splitlines()
    require(line.startswith("0::/") and ".." not in line, "cgroup v2 required")
    cg = Path("/sys/fs/cgroup") / line[4:]
    require(cid in cg.name, "private cgroup required")
    quota, period = map(int, (cg / "cpu.max").read_text().split())
    memory = int((cg / "memory.max").read_text())
    swap = int((cg / "memory.swap.max").read_text())
    limit = spec["resources"]["limits"]
    require(
        quota == int(limit["cpu"]) * period and memory == int(limit["memory"][:-2]) * (1 << 20) and swap == 0,
        "actual cgroup limits disagree with compact profile",
    )
    uid = int(re.search(r"^Uid:\s+(\d+)", (proc / "status").read_text(), re.MULTILINE)[1])
    require(uid == (999 if spec["name"] == "db" else 10001), "unexpected container UID")
    require(
        output(*POD, "inspect", cid, "--format", "{{.Config.Image}}") == spec["image"], "unexpected running image"
    )
    events = dict(row.split() for row in (cg / "memory.events").read_text().splitlines())
    require(events["oom"] == events["oom_kill"] == "0", "container ran out of memory")
    return {"cpus": quota / period, "max_bytes": memory, "swap_max_bytes": swap, "uid": uid}


def workspace(mode, release):
    with (
        tempfile.TemporaryDirectory(dir=LOCAL, prefix="benchmark.") as root,
        tempfile.TemporaryDirectory(dir="/tmp", prefix="recon-benchmark.") as work,
    ):
        stack = Stack(release, Path(root), Path(work), "bench_" + secrets.token_hex(8))
        try:
            stack.prepare()
            stack.init_db()
            worker = stack.start("worker")
            for name in ("api", "dispatch", "portal"):
                stack.start(name)
            require(len(stack.ids) == 5, "persistent services")
            state = {name: check_container(cid, stack.spec[name]) for name, cid in stack.ids.items()}
            qualify.save_result(stack.work / "limits.json", state)
            log("cgroup v2 limits and process identities verified")
            net = pid_of(stack.db) / "ns/net"
            execute(
                "nsenter",
                f"--net={net}",
                sys.executable,
                "-uB",
                __file__,
                "observe",
                mode,
                release,
                root,
                work,
                stack.instance,
                stack.db,
                worker,
                timeout=21000,
            )
            require(
                {name: check_container(cid, stack.spec[name]) for name, cid in stack.ids.items()} == state,
                "container limits changed",
            )
        finally:
            stack.cleanup()


@contextmanager
def proxy(stack, upstream="127.0.0.1"):
    require(upstream=="127.0.0.1" or re.fullmatch(r"10\.43\.\d{1,3}\.\d{1,3}",upstream),
            "expected loopback or portal ClusterIP")
    state = stack.work / "state"
    state.mkdir()
    (state / "logs").mkdir(mode=0o700)
    conf = stack.work / "nginx.conf"
    template = (stack.release / "deploy/nginx/recon.conf").read_text()
    conf.write_text(
        template.replace("@IP@", upstream).replace("@TLS@", str(stack.work)).replace("@STATE@", str(state))
    )
    with sp.Popen(["nginx", "-p", stack.work, "-c", conf, "-e", "stderr", "-g", "daemon off;"]) as server:
        try:
            for _ in range(90):
                require(server.poll() is None, "private nginx stopped")
                if (
                    sp.run(
                        [
                            "curl",
                            "--noproxy",
                            "*",
                            "-fs",
                            "--max-time",
                            "5",
                            "--cacert",
                            stack.work / "ca.crt",
                            "https://127.0.0.1:8443/ops/readyz",
                        ],
                        stdout=sp.DEVNULL,
                        timeout=8,
                        check=False,
                    ).returncode
                    == 0
                ):
                    break
                time.sleep(1)
            else:
                raise SystemExit("portal did not become ready")
            yield
        finally:
            server.terminate()
            try:
                server.wait(8)
            except sp.TimeoutExpired:
                server.kill()


@contextmanager
def scanner(stack):
    stop = threading.Event()
    failed = threading.Event()

    def loop():
        clean = False
        try:
            while not stop.wait(120 - (time.time() % 120)):
                stack.job("scan")
            clean = True
        finally:
            if not clean:
                failed.set()

    scheduled = threading.Thread(target=loop, daemon=True)
    scheduled.start()
    try:
        yield failed
    finally:
        stop.set()
        scheduled.join(610)
        require(not scheduled.is_alive() and not failed.is_set(), "scan failed")


def run_load(stack, worker, keys, days):
    out = TOP / "evidence" / datetime.now(UTC).strftime("release-load-%Y%m%dT%H%M%SZ")
    out.mkdir(parents=True)
    log("evidence", out)
    qualify.save_result(
        out / "release.json",
        {
            "environment": "rootless-podman-native-loopback",
            "journal_version": 2,
            "version": (stack.release / "version").read_text().strip(),
            "images": json.loads((stack.release / "images.lock.json").read_text()),
            "limits": {k: v["resources"]["limits"] for k, v in stack.spec.items()},
            "cgroup_v2": json.loads((stack.work / "limits.json").read_text()),
            "release_checksums_sha256": hashlib.sha256((stack.release / "CHECKSUMS").read_bytes()).hexdigest(),
            "pg_version": stack.sql("show server_version"),
        },
    )
    with scanner(stack) as failed:

        def resources():
            require(not failed.is_set(), "scheduled scan failed")
            return qualify.sample(stack.root, stack.work / "ca.crt", worker)

        qualify.main(
            SCOPE,
            ",".join(days),
            out,
            stack.release / "recon-load",
            root=stack.root,
            sql=stack.sql,
            resources=resources,
        )
    verify_portal(stack, keys, days, out)
    stack.backup("check")
    stack.backup("--type=diff", "backup")
    require(stack.sql("select failed_count from pg_stat_archiver") == "0", "archive failures")
    qualify.save_result(
        out / "verified.json", {"portal_candidates": len(days), "pgbackrest": "full+diff", "outbox": 0}
    )
    qualify.enforce_budget(qualification_review.review(out, stack.release))
    log("Read-back verified for the five measurement journals, package and portal results")


def verify_portal(stack, keys, days, out):
    reviewer = Session(keys, "REVIEWER")
    digests = set()
    for day in days:
        (batch,) = reviewer.get(f"batches?scope_id={SCOPE}&business_date={day}")["items"]
        require(batch["state"] == "REVIEW_PENDING", "unexpected portal state")
        candidate = reviewer.get(f"candidates/{batch['candidate_id']}?scope_id={SCOPE}")
        result = json.loads((out / (day + ".json")).read_text())
        require(
            all(result[k] == v for k, v in candidate["summary"].items())
            and result["different"] == candidate["summary"]["different"]
            and stack.sql(f"select digest from candidate where batch_id={int(batch['id'])}")
            == candidate["digest"],
            "candidate result mismatch",
        )
        digests.add(candidate["digest"])
    require(len(digests) == len(days) and stack.sql("select count(*) from outbox") == "0", "unintended output")


def observe(mode, release, root, work, instance, db, worker_id):
    r, w = Path(root), Path(work)
    require(
        r.parent == LOCAL
        and w.parent == Path("/tmp")
        and r.name.startswith("benchmark.")
        and w.name.startswith("recon-benchmark.")
        and r.resolve() == r
        and w.resolve() == w,
        "private directories only",
    )
    require(
        os.path.samefile("/proc/self/ns/net", pid_of(db) / "ns/net")
        and output(*POD, "inspect", db, "--format", "{{.HostConfig.NetworkMode}}") == "none"
        and [row.split(":")[0].strip() for row in Path("/proc/net/dev").read_text().splitlines()[2:]] == ["lo"],
        "loopback-only network required",
    )
    stack = Stack(release, r, w, instance)
    stack.db = db
    stack.verify_identity()
    worker = pid_of(worker_id)
    keys = json.loads((w / "seed/e2e.json").read_text())
    require(
        keys["instance"] == instance
        and keys["mode"] == "TEST"
        and keys["environment"] == "isolated"
        and keys["scope_id"] == SCOPE,
        "unexpected portal credentials",
    )
    with proxy(stack):
        qualify.perf_catalog(stack.sql)
        days, _ = approve_calendar(keys, instance, len(qualify.PLAN))
        stack.job("scan")
        require(stack.sql("select count(*) from expected_delivery") == "10", "expected deliveries missing")
        stack.backup("--type=full", "backup")
        rss, _, ready, page = qualify.sample(r, w / "ca.crt", worker)
        require(rss > 0 and ready > 0 and page > 0, "sampling unavailable")
        log("HTTPS, accounts, approved calendar, scan, backup and worker sampling passed")
        if mode == "test-release-load":
            run_load(stack, worker, keys, days)


def main(action, mode, release, *args):
    os.umask(0o077)
    require(mode in ("test-release-load", "test-release-check"), "test mode")
    package = Path(release).absolute()
    if action == "launch":
        return launch(mode, package)
    uid = Path("/proc/self/uid_map").read_text().splitlines()[0].split()
    require(
        os.getuid() == 0 and uid[0] == "0" and int(uid[1]) > 0 and uid[2] == "1",
        "must run inside rootless Podman",
    )
    if action == "workspace":
        return workspace(mode, package)
    require(action == "observe" and len(args) == 5, "unknown command")
    observe(mode, package, *args)


if __name__ == "__main__":
    main(*sys.argv[1:])
