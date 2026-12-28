"""Native Linux TEST cluster using rootless K3s inside a private network.

The node, client credentials, image store, mounts, volumes and TLS CA are
disposable. No installed node or user Kubernetes context is accepted.
"""

import hashlib
import ipaddress
import json
import os
import re
import runpy
import secrets
import subprocess as sp
import sys
import tempfile
import time
import uuid
from pathlib import Path

import yaml
from native_cluster import workspace
from release_load import (
    SCOPE,
    TOP,
    Stack,
    approve_calendar,
    execute,
    log,
    output,
    proxy,
    qualify,
    require,
    verify_portal,
)
import maintenance_status


def isolation(home):
    require(
        home.resolve() == home
        and home.parent == workspace(TOP)
        and re.fullmatch(r"native\.[A-Za-z0-9_]{8}", home.name)
        and home.stat().st_mode & 0o077 == 0
        and home.stat().st_uid == 0,
        "private test directory required",
    )
    mapping = [tuple(map(int, line.split())) for line in Path("/proc/self/uid_map").read_text().splitlines()]
    require(
        os.getuid() == 0
        and len(mapping) >= 2
        and mapping[0][0] == 0
        and mapping[0][1] > 0
        and mapping[0][2] == 1
        and all(host > 0 for _, host, _ in mapping),
        "dedicated unprivileged user namespace required",
    )
    require(
        Path(os.environ["KUBECONFIG"]) == home / "local.yaml"
        and Path(os.environ["XDG_RUNTIME_DIR"]) == home / "rt"
        and not (home / "local.yaml").is_symlink()
        and (home / "local.yaml").stat().st_mode & 0o077 == 0,
        "private client configuration required",
    )
    require(
        yaml.safe_load((home / "local.yaml").read_bytes())["clusters"][0]["cluster"]["server"]
        == "https://127.0.0.1:6443",
        "local API required",
    )
    require("tap0" in Path("/proc/net/dev").read_text(), "rootless network required")


class Cluster(Stack):
    def __init__(self, release, home):
        isolation(home)
        self.home = home
        self.version = (release / "version").read_text().strip()
        self.local = home / "k3s"
        self.sock = home / "rt/k3s/containerd/containerd.sock"
        self.cli = [self.local, "kubectl", "--kubeconfig", home / "local.yaml", "-n", "recon"]
        self.cri = [
            self.local,
            "crictl",
            "--runtime-endpoint",
            "unix://" + str(self.sock),
            "--image-endpoint",
            "unix://" + str(self.sock),
        ]
        require(
            self.sock.is_socket() and self.local.is_file() and self.local.resolve() == self.local,
            "missing private runtime",
        )
        super().__init__(release, home / "volumes", home / "test-input", "bench_" + secrets.token_hex(8))
        self.images = json.loads((release / "images.lock.json").read_bytes())

    def call(self, *args, timeout=120, data=None):
        proc = execute(
            *self.cli,
            "--request-timeout=" + str(timeout) + "s",
            *args,
            timeout=timeout + 15,
            input=data,
            stdout=sp.PIPE,
            text=True,
        )
        return proc.stdout.strip()

    def sql(self, statement, *, verify=False):
        return self.call(
            "exec",
            "db-0",
            "--",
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

    def backup(self, *args):
        self.call("exec", "db-0", "--", "pgbackrest", "--stanza=recon", *args, timeout=1200)

    def platform(self):
        for _ in range(90):
            row = sp.run(
                [*self.cli, "--request-timeout=4s", "get", "node", "-o", "json"],
                timeout=12,
                stdout=sp.PIPE,
                stderr=sp.DEVNULL,
                check=False,
            )
            if not row.returncode and (nodes := json.loads(row.stdout)["items"]):
                break
            time.sleep(1)
        else:
            raise SystemExit("K3s failed to register its node")
        require(len(nodes) == 1 and nodes[0]["metadata"]["name"] == "recon-bench", "unexpected node")
        self.call("wait", "node/recon-bench", "--for=condition=Ready", "--timeout=90s")
        require(
            not self.call("get", "namespace", "recon", "--ignore-not-found", "-o", "name"),
            "requires a fresh cluster",
        )
        for dep in ("coredns", "metrics-server"):
            self.call("wait", "-n", "kube-system", "deployment/" + dep, "--for=create", "--timeout=90s")
            self.call("rollout", "status", "-n", "kube-system", "deployment/" + dep, "--timeout=90s")
        self.root.mkdir(mode=0o700)
        self.work.mkdir(mode=0o700)
        self.prepare("db")
        for img in ("engine", "db", "portal"):
            ref = "localhost/recon/" + img + ":" + self.version
            execute(
                self.local,
                "ctr",
                "--address",
                self.sock,
                "--namespace",
                "k8s.io",
                "images",
                "import",
                self.release / (img + ".tar"),
                stdout=sp.DEVNULL,
                timeout=300,
            )
            require(
                json.loads(output(*self.cri, "inspecti", ref))["status"]["id"] == self.images[ref],
                "incorrect CRI image ID",
            )
            log("verified", ref, self.images[ref])
        docs = self.render("platform")
        volumes = {
            line.split()[1]: line.split()[0]
            for line in (self.release / "deploy/storage/volumes.tsv").read_text().splitlines()
        }
        for doc in docs:
            if doc["kind"] == "PersistentVolume":
                local = doc["spec"]["local"]
                path = self.root / volumes.pop(local["path"])
                require(
                    path.resolve() == path
                    and (path / ".recon-instance").read_text().strip() == self.instance,
                    "wrong volume",
                )
                local["path"] = str(path)
        require(not volumes, "not all local PVs are bound")
        self.apply(docs)
        for name, env in (("database", "db"), ("migration", "OWNER"), ("application", "APP")):
            self.call(
                "create", "secret", "generic", name, "--from-env-file=" + str(self.work / (env + ".env"))
            )

    def render(self, stage, *args):
        text = output(
            sys.executable,
            "-B",
            self.release / "ops/render.py",
            "compact",
            "recon-bench",
            self.instance,
            self.version,
            "--stage",
            stage,
            *args,
        )
        return list(yaml.safe_load_all(text))

    def apply(self, docs):
        self.call("apply", "--validate=strict", "-f", "-", data=yaml.safe_dump_all(docs, sort_keys=False))

    def job_manifest(self, job):
        name = self.call(
            "create", "--validate=strict", "-f", "-", "-o", "name", data=yaml.safe_dump(job, sort_keys=False)
        )
        require(name.startswith("job.batch/"), "job name")
        for _ in range(180):
            row = json.loads(self.call("get", name, "-o", "json"))
            conditions = row.get("status", {}).get("conditions", [])
            require(
                not any(c["type"] == "Failed" and c["status"] == "True" for c in conditions), "failed " + name
            )
            if any(c["type"] == "Complete" and c["status"] == "True" for c in conditions):
                log("completed", name)
                return
            time.sleep(1)
        raise SystemExit("timeout waiting for " + name)

    def maintenance(self, *args):
        (base,) = self.render("migration")
        task = execute(
            sys.executable,
            "-B",
            self.release / "ops/maintenance.py",
            *args,
            input=yaml.safe_dump(base),
            stdout=sp.PIPE,
            text=True,
        )
        record = self.call("create", "--validate=strict", "-f", "-", "-o",
                           'jsonpath={.metadata.name}{"|"}{.metadata.uid}', data=task.stdout)
        name, uid = record.split("|")
        require(name.startswith("maintenance-" + args[0] + "-"), "Job identity")
        maintenance_status.wait_complete(self.cli, name, uid)
        if args[0] == "bootstrap":
            try:
                maintenance_status.wait_complete(self.cli, name, str(uuid.uuid4()))
            except ValueError as error:
                require(str(error) == "maintenance Job UID changed", "unexpected Job refusal")
            else:
                raise SystemExit("accepted another maintenance Job UID")
            log("TEST maintenance completion bound to original Job UID, wrong UID refused")
        log("completed", "job.batch/" + name)

    def check_cleanup(self, secret, uid):
        """The server must reject a conditional delete targeting a different UID."""
        try:
            maintenance_status.remove_secret(self.cli, secret, str(uuid.uuid4()))
        except ValueError as error:
            require(str(error) == "temporary Secret UID changed", "unexpected Secret refusal")
        else:
            raise SystemExit("removed Secret without matching UID")
        require(self.call("get", "secret", secret, "-o", "jsonpath={.metadata.uid}") == uid,
                "original Secret lost after wrong UID")
        log("TEST Secret preserved on UID mismatch")

    def check_private_logs(self, keys):
        collect = runpy.run_path(str(TOP / "tests/lab/pod_logs.py"))["collect"]
        check = runpy.run_path(str(TOP / "tests/e2e/check_logs.py"))["check_logs"]
        with tempfile.TemporaryDirectory(dir=self.work) as folder:
            path = Path(folder) / "services"
            with path.open("xb") as sink:
                collect(self.cli, sink)
            check(keys, [path.parent])
        log("TEST all-container log collection and privacy inspection completed")

    def check_drain(self):
        """Exercise a real suspended Job before enabling the disposable TEST writer."""
        import runtime

        def inspect():
            raw = self.call("get", "cronjobs,deployments,jobs,pods", "-o", "json")
            output = execute(
                sys.executable, "-IB", TOP / "ops/workloads.py", input=raw, text=True, stdout=sp.PIPE
            ).stdout
            state, detail = output.split(" ", 1)
            summary = json.loads(detail)
            require(state in ("READY", "WAIT") and summary["pending"] is (state == "WAIT"), "drain record")
            return summary

        def wait_empty():
            for _ in range(40):
                if not inspect()["pending"]:
                    return
                time.sleep(1)
            raise SystemExit("TEST drain still pending")

        wait_empty()
        name = "scan-before-release"
        text = self.call("create", "job", name, "--from=cronjob/scan", "--dry-run=client", "-o", "json")
        spec = json.loads(text)
        spec["spec"]["suspend"] = True
        job = json.loads(self.call("create", "-f", "-", "-o", "json", data=json.dumps(spec)))
        uid = job["metadata"]["uid"]
        require(job["spec"]["suspend"] is True and job["metadata"]["name"] == name, "TEST Job identity")
        expected = next(doc for doc in self.render("application") if doc["kind"] == "CronJob")
        pins = json.loads((self.release / "images.lock.json").read_bytes())
        runtime.check_container(runtime.template(job), runtime.template(expected), "scan", pins)
        summary = inspect()
        require(summary["pending"] and summary["jobs"].get(uid) == "Pending" and summary["pods"] == 0,
                "Job with no Pod must block drain")
        require(not self.call("get", "pods", "-l", "job-name=" + name, "-o", "name"), "unexpected TEST Pod")
        # Exercise the same resource query used by the installed runtime check.
        # The drain command above has its own, narrower inventory.
        live = runtime.read_inventory(self.cli)
        _, pending = runtime.running_work(live, "observe")
        require([entry["metadata"]["uid"] for entry in pending] == [uid], "suspended Job absent from runtime")
        for phase in ("frozen", "prepared"):
            try:
                runtime.running_work(live, phase)
            except SystemExit as exc:
                require(str(exc) == "BLOCKED unfinished Jobs during change", "unexpected runtime rejection")
            else:
                raise SystemExit("suspended TEST Job escaped runtime checks")
        self.call("delete", "job/" + name, "--cascade=foreground", "--timeout=60s")
        wait_empty()
        after = runtime.read_inventory(self.cli)
        for phase in ("frozen", "prepared"):
            runtime.running_work(after, phase)
        log("TEST runtime observed the suspended Job UID, frozen and prepared refused, then cleared after deletion")
        log("TEST drain READY, suspended scan Job with zero Pods WAIT, removed TEST Job READY")

    def deploy(self):
        self.platform()
        self.apply(self.render("database"))
        self.call("rollout", "status", "statefulset/db", "--timeout=90s")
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
        (job,) = self.render("migration")
        self.job_manifest(job)
        self.maintenance("freeze")
        self.apply(self.render("application"))
        for name in ("api", "portal"):
            self.call("rollout", "status", "deployment/" + name, "--timeout=160s", timeout=180)
        secret = "maintenance-bootstrap-" + secrets.token_hex(16)
        uid = self.call(
            "create",
            "secret",
            "generic",
            secret,
            "--from-file=bootstrap.json=" + str(self.work / "seed/bootstrap.json"),
            "-o", "jsonpath={.metadata.uid}",
        )
        try:
            self.maintenance("bootstrap", secret)
            self.check_cleanup(secret, uid)
        finally:
            maintenance_status.remove_secret(self.cli, secret, uid)
        require(not self.call("get", "secret", secret, "--ignore-not-found", "-o", "name"),
                "temporary Secret still present")
        log("TEST temporary Secret removed with matching UID, absence confirmed")
        self.verify_identity()
        self.backup("--type=full", "backup")
        self.check_drain()
        digest = self.sql((self.release / "db/activation.sql").read_text())
        require(re.fullmatch("[0-9a-f]{64}", digest), "activation fingerprint")
        self.call("scale", "deployment", "worker", "dispatch", "--replicas=1")
        for name in ("worker", "dispatch"):
            self.call("rollout", "status", "deployment/" + name, "--timeout=80s")
        self.maintenance("open", digest, str(int(time.time()) + 120))
        log("TEST writer active, database", self.sql("show server_version"))

    def runtime(self):
        # The private mount points /sys/fs/cgroup at the delegated tree.
        # Resolve each workload via the runtime and the process's own group.
        group = Path("/sys/fs/cgroup")
        check_events(group)
        limits = resources(group)
        nodes = json.loads(self.call("get", "node", "-o", "json"))["items"]
        require(len(nodes) == 1 and nodes[0]["metadata"]["name"] == "recon-bench", "another node joined")
        version = nodes[0]["status"]["nodeInfo"]["kubeletVersion"]
        require(version in output(self.home / "k3s", "--version").split(), "kubelet version mismatch")
        workloads = {}
        pids = {}
        for row in json.loads(output(*self.cri, "ps", "-o", "json"))["containers"]:
            if row["labels"].get("io.kubernetes.pod.namespace") != "recon":
                continue
            name = row["metadata"]["name"]
            if name not in ("worker", "db", "api", "portal", "dispatch"):
                continue
            ref = self.spec[name]["image"]
            cid = row["id"]
            require(
                re.fullmatch("[0-9a-f]{64}", cid)
                and name not in workloads
                and row["metadata"]["attempt"] == 0
                and row["imageRef"] == self.images[ref]
                and row["image"]["userSpecifiedImage"] == ref,
                "runtime identity mismatch",
            )
            inspection = json.loads(output(*self.cri, "inspect", cid))
            proc = Path("/proc") / str(int(inspection["info"]["pid"]))
            uid = int(re.search(r"^Uid:\s+(\d+)", (proc / "status").read_text(), re.MULTILINE)[1])
            line = (proc / "cgroup").read_text().strip()
            require(
                uid == (999 if name == "db" else 10001)
                and line.startswith("0::/")
                and line.endswith("/" + cid)
                and ".." not in line
                and line.count("/kubepods/") == 1,
                "unexpected container cgroup or UID",
            )
            cg = group / "kubepods" / line.split("/kubepods/")[1]
            require(cg.resolve() == cg and cg.is_dir(), "missing cgroup")
            check_events(cg)
            config = resources(cg)
            expected = self.spec[name]["resources"]["limits"]
            require(
                config["cpus"] == int(expected["cpu"])
                and config["max_bytes"] == int(expected["memory"][:-2]) * (1 << 20),
                "cgroup limit mismatch",
            )
            workloads[name] = dict(config, uid=uid, image=row["imageRef"])
            pids[name] = (proc, cid)
        require(set(workloads) == {"worker", "db", "api", "portal", "dispatch"}, "incomplete workload set")
        return {"node_limits": limits, "kubelet": version, "workloads": workloads}, pids

    def pressure(self, keys, days, info, pids):
        require(
            info["node_limits"]["cpus"] == 4 and info["node_limits"]["max_bytes"] == 8 << 30,
            "compact whole-cluster budget",
        )
        out = Path(os.environ["RECON_K3S_OUTPUT"])
        require(
            out.resolve() == out
            and out.parent == TOP / "evidence"
            and re.fullmatch(r"k3s-load-\d{8}T\d{6}Z", out.name)
            and out.stat().st_uid == 0
            and not any(out.iterdir()),
            "fresh TEST measurement directory required",
        )
        log("evidence", out)
        meta = {
            "environment": "rootless-k3s-native-loopback",
            "profile": "compact",
            "journal_version": 2,
            "version": self.version,
            "images": self.images,
            "pg_version": self.sql("show server_version"),
            "release_checksums_sha256": hashlib.sha256((self.release / "CHECKSUMS").read_bytes()).hexdigest(),
            "cgroup_v2": info,
        }
        qualify.save_result(out / "release.json", meta)

        # Only the shipped two-minute CronJob drives ingestion after setup.
        def sample():
            return qualify.sample(self.root, self.work / "ca.crt", pids["worker"][0])

        qualify.main(
            SCOPE,
            ",".join(days),
            out,
            self.release / "recon-load",
            root=self.root,
            sql=self.sql,
            resources=sample,
        )
        verify_portal(self, keys, days, out)
        self.backup("check")
        self.backup("--type=diff", "backup")
        require(self.sql("select failed_count from pg_stat_archiver") == "0", "archive failures")
        final, live = self.runtime()
        require(final == info and live == pids, "workload replaced or changed during qualification")
        require(
            self.call("get", "cronjob", "scan", "-o", "jsonpath={.spec.suspend}") == "false"
            and self.call("get", "cronjob", "scan", "-o", "jsonpath={.spec.schedule}") == "*/2 * * * *",
            "scheduled scan stopped or changed",
        )
        qualify.save_result(
            self.home / "pending.json",
            {
                "portal_candidates": len(days),
                "pgbackrest": "full+diff",
                "outbox": 0,
                "final_cgroup_v2": final,
                "scan_schedule": "*/2 * * * *",
                "workload_restarts": 0,
            },
        )

    def drain(self):
        self.call("delete", "cronjob/scan", "--cascade=foreground", "--timeout=100s")
        self.maintenance("freeze")
        # Shut down clients before the StatefulSet so that connections do not
        # keep the database open. No volume or production controller is deleted.
        for kind, names in (("deployment", ["worker", "dispatch", "api", "portal"]), ("statefulset", ["db"])):
            self.call("scale", kind, *names, "--replicas=0")
            selector = "app in (" + ",".join(names) + ")"
            for _ in range(100):
                if not self.call("get", "pods", "-l", selector, "-o", "name"):
                    break
                time.sleep(1)
            else:
                raise SystemExit("TEST pod shutdown timeout")
        # Read the database control file from a short-lived, read-only Job.
        # An absent postmaster.pid alone cannot demonstrate a clean shutdown.
        (spec,) = [
            item["spec"]["template"]["spec"]
            for item in self.render("database")
            if item["kind"] == "StatefulSet" and item["metadata"]["name"] == "db"
        ]
        (container,) = spec["containers"]
        for field in ("envFrom", "livenessProbe", "readinessProbe", "startupProbe", "args"):
            del container[field]
        container["command"] = ["pg_controldata", "/srv/recon/pgdata/data"]
        container["env"] = [{"name": "LC_ALL", "value": "C"}]
        (volume,) = [v for v in spec["volumes"] if v["name"] == "pgdata"]
        volume["persistentVolumeClaim"]["readOnly"] = True
        spec["volumes"] = [volume]
        container["volumeMounts"] = [{"name": "pgdata", "mountPath": "/srv/recon/pgdata", "readOnly": True}]
        spec["restartPolicy"] = "Never"
        self.job_manifest(
            {
                "apiVersion": "batch/v1",
                "kind": "Job",
                "metadata": {"name": "db-state"},
                "spec": {"backoffLimit": 0, "template": {"spec": spec}},
            }
        )
        state = self.call("logs", "job/db-state")
        require(
            re.search(r"^Database cluster state:\s+shut down\s*$", state, re.MULTILINE),
            "unclean TEST database shutdown",
        )
        log(
            "Scan schedule removed, writers frozen, clients stopped, read-only pg_controldata confirmed shut down"
        )

    def run(self, mode):
        self.deploy()
        try:
            self.exercise(mode)
        finally:
            self.drain()

    def exercise(self, mode):
        keys = json.loads((self.work / "seed/e2e.json").read_text())
        require(
            keys["instance"] == self.instance
            and keys["mode"] == "TEST"
            and keys["environment"] == "isolated"
            and keys["scope_id"] == SCOPE,
            "unrecognized test configuration",
        )
        ip = self.call("get", "service", "portal", "-o", "jsonpath={.spec.clusterIP}")
        require(
            ipaddress.ip_address(ip) in ipaddress.ip_network("10.43.0.0/16"),
            "unexpected portal service network",
        )
        with proxy(self, ip):
            qualify.perf_catalog(self.sql)
            days, _ = approve_calendar(keys, self.instance, len(qualify.PLAN))
            self.call("create", "job", "scan-load-first", "--from=cronjob/scan")
            self.call("wait", "job/scan-load-first", "--for=condition=complete", "--timeout=100s")
            require(self.sql("select count(*) from expected_delivery") == "10", "missing expected deliveries")
            self.call("patch", "cronjob", "scan", "--type=merge", "-p", '{"spec":{"suspend":false}}')
            info, pids = self.runtime()
            log("Private cluster limits", json.dumps(info, sort_keys=True))
            rss, _, ready, page = qualify.sample(self.root, self.work / "ca.crt", pids["worker"][0])
            require(rss > 0 and ready > 0 and page > 0, "unavailable workload samples")
            log(
                "Verified runtime images, TLS via Nginx and ClusterIP, approved calendar, 10 expected deliveries,",
                "backup and worker RSS",
                rss,
            )
            if mode == "test-k3s-load":
                self.pressure(keys, days, info, pids)
            self.check_private_logs(keys)


def check_events(group):
    events = dict(line.split() for line in (group / "memory.events").read_text().splitlines())
    require(events["oom"] == events["oom_kill"] == "0", "out-of-memory events in cluster")


def resources(group):
    quota, period = map(int, (group / "cpu.max").read_text().split())
    swap = int((group / "memory.swap.max").read_text())
    require(
        quota > 0 and period > 0 and quota % period == 0 and swap == 0,
        "nonintegral CPU limit or swap enabled",
    )
    return {
        "cpus": quota // period,
        "max_bytes": int((group / "memory.max").read_text()),
        "swap_max_bytes": swap,
    }


if __name__ == "__main__":
    os.umask(0o077)
    require(
        len(sys.argv) == 3 and sys.argv[2] in ("test-k3s-check", "test-k3s-load"), "use a test-k3s target"
    )
    Cluster(Path(sys.argv[1]).resolve(), Path.home()).run(sys.argv[2])
