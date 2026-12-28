"""Check the actual Make dependency graph and the evidence reuse rules."""
import fcntl
import os
import re
import subprocess
import sys
import unittest

from ops import acceptance as a
from ops.tests import plan


class AutoGroup(unittest.TestCase):
    def setUp(self):
        self.index = a.cases()

    def test_plan_resolves_only_declared_prerequisites(self):
        graph = ("first: second\nfirst: third\nsecond third: db\ndb:\n\tcommand\n"
                 "cycle: other\nother: cycle\nmissing: db unknown\nempty:\n"
                 "masked: db\nmasked: unknown\n.PHONY: ignored\n")
        self.assertEqual(plan.recipe_targets(graph), {"first","second","third","db"})

    def test_database_targets_share_the_integration_run(self):
        targets = list(dict.fromkeys(a.runner(row)[1] for row in self.index.values()
                                     if row["environment"] == "postgres"))
        text = subprocess.check_output(["make", "-n", *targets], cwd=a.ROOT, text=True)
        queries = re.findall(r"^bash ops/test-db[.]sh ([a-z-]+)$", text, re.M)
        common = [name for name in queries if name in
                  ("db", "scan", "ingest", "fault", "publish", "lease", "cases", "delivery", "auth")]
        self.assertEqual(common, ["db"])
        for key in ("worker-pause", "space-bytes", "space-inodes", "sql", "download", "upgrade"):
            self.assertEqual(queries.count(key), 1, key)
        self.assertIn("TestPublicationCrash", text)
        self.assertIn("./internal/ingest", text)

    def test_only_group_approved_checks(self):
        self.assertEqual(a.group_command(self.index, ["A01", "A02", "A07", "A08"]),
                         ["make", "-j1", "test-scan", "test-lease"])
        self.assertEqual(a.group_command(self.index, ["A09", "A10", "A11"]),
                         ["make", "-j1", "test-core"])
        for bad in ([], ["A01", "A01"], ["A10", "A09"], ["A01", "A10"],
                    ["A25"], ["A00"], ["A01", 2], "A02"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                a.group_command(self.index, bad)

    def test_measurements_required_to_skip(self):
        source = a.source_digest()
        case = "A01"
        row = self.index[case]
        # Empty or stale metadata cannot suppress even a single test.
        for change in ({"status":"FAIL"}, {"status":"BLOCKED"}, {"source_digest":"0" * 64}, {}):
            result = dict(source_digest=source, status="PASS", started_at="2026-01-01T00:00:00Z")
            result.update(change)
            self.assertIn(case, a.pending_auto(self.index, [(case, result, "prior", "")], source))
        self.assertNotIn("A25", a.pending_auto(self.index, [], source))
        self.assertEqual(row["runner"], "make test-scan")

    def test_job_group_cannot_verify_a_different_runner(self):
        data = dict(batch_cases=["A01","A02"], command="make -j1 test-scan")
        a.verify_command(self.index["A02"],data)
        with self.assertRaises(ValueError):
            a.verify_command(self.index["A06"],data)
        with self.assertRaises(ValueError):
            a.verify_command(self.index["A01"],dict(data,command="make -j1 test-scan test-fault"))
        with self.assertRaises(ValueError):
            a.verify_command(self.index["A01"],dict(data,batch_cases=["A01","A18"]))
        a.verify_command(self.index["A01"],dict(command="make test-scan"))

    def test_second_writer_stops_before_running_checks(self):
        a.EVIDENCE.mkdir(exist_ok=True, mode=0o700)
        fd = os.open(a.EVIDENCE, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                self.skipTest("acceptance in progress")
            proc = subprocess.run([sys.executable, "-B", "ops/acceptance.py", "auto"],
                                  cwd=a.ROOT, timeout=5, text=True, capture_output=True)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("已有验收执行中", proc.stderr)
            self.assertNotIn("构建源码", proc.stdout)
        finally:
            os.close(fd)


if __name__ == "__main__":
    unittest.main()
