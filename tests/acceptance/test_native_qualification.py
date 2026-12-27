"""Exercise binding of the real compact workload specification to the load reviewer."""

import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from ops import load_record
from ops import qualification_review as review


class NativeQualification(unittest.TestCase):
    def test_unix_socket_length_bound_before_private_service(self):
        from tests.bench import native_cluster
        home = Path("/home/qa")
        limit = Path("/") / ("a" * 39)
        self.assertEqual(native_cluster.workspace(limit, home), limit / ".local")
        for name in ("b" * 40, "a" * 94):
            path = native_cluster.workspace(Path("/") / name, home)
            self.assertEqual(path, home / ".recon-e2e")
        with self.assertRaises(SystemExit):
            native_cluster.workspace(Path("/") / ("b" * 80), Path("/") / ("c" * 54))

    def test_manifest_and_cgroup_contract(self):
        root = Path(__file__).resolve().parents[2]
        meta = {
            "version": "1.0.0-test",
            "profile": "compact",
            "journal_version": 2,
            "images": {
                f"localhost/recon/{img}:1.0.0-test": "sha256:" + char * 64
                for img, char in zip(["db", "engine", "portal"], "abc")
            },
        }
        expected = review.native_limits(root, meta)
        self.assertEqual(expected["node_limits"], {"cpus": 4, "max_bytes": 8 << 30, "swap_max_bytes": 0})
        self.assertEqual(set(expected["workloads"]), {"api", "dispatch", "worker", "db", "portal"})
        self.assertEqual(expected["workloads"]["worker"]["uid"], 10001)
        self.assertEqual(expected["workloads"]["db"]["uid"], 999)
        self.assertEqual(expected["workloads"]["worker"]["max_bytes"], 1536 << 20)
        self.assertEqual(
            expected["workloads"]["db"]["image"], meta["images"]["localhost/recon/db:1.0.0-test"]
        )
        meta["cgroup_v2"] = expected
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            review.check_native(root, meta, path, True)
            with self.assertRaises(ValueError):
                review.check_native(root, meta, path, False)
            verified = {
                "portal_candidates": 5,
                "pgbackrest": "full+diff",
                "outbox": 0,
                "final_cgroup_v2": expected,
                "pgdata_state": "shut down",
                "service_result": "success",
                "scan_schedule": "*/2 * * * *",
                "workload_restarts": 0,
            }
            review.qualify.save_result(path / "verified.json", verified)
            review.check_native(root, meta, path, False)
            for keys, value in [
                (("node_limits", "cpus"), 5),
                (("node_limits", "max_bytes"), 16 << 30),
                (("node_limits", "swap_max_bytes"), False),
                (("kubelet",), "other"),
                (("workloads", "api", "image"), expected["workloads"]["db"]["image"]),
                (("workloads", "worker", "max_bytes"), 2 << 30),
                (("workloads", "db", "uid"), 0),
                (("workloads", "portal", "cpus"), 4),
                (("workloads", "dispatch"), None),
            ]:
                with self.subTest(keys=keys):
                    change = deepcopy(expected)
                    target = change
                    for key in keys[:-1]:
                        target = target[key]
                    target[keys[-1]] = value
                    with self.assertRaises(ValueError):
                        review.check_native(root, dict(meta, cgroup_v2=change), path, False)
                    (path / "verified.json").unlink()
                    review.qualify.save_result(path / "verified.json", dict(verified, final_cgroup_v2=change))
                    with self.assertRaises(ValueError):
                        review.check_native(root, meta, path, False)
            for key, value in [
                ("scan_schedule", "* * * * *"),
                ("workload_restarts", True),
                ("pgdata_state", "in production"),
                ("service_result", "timeout"),
                ("portal_candidates", 4),
                ("pgbackrest", "full"),
                ("outbox", False),
            ]:
                with self.subTest(key=key), self.assertRaises(ValueError):
                    (path / "verified.json").unlink()
                    review.qualify.save_result(path / "verified.json", dict(verified, **{key: value}))
                    review.check_native(root, meta, path, False)
        self.assertEqual(load_record.ENV["rootless-k3s-native-loopback"], "make test-k3s-load")
