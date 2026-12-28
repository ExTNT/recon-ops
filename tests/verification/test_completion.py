"""Release comparison tests. No business data is generated."""
import unittest

import completion as c


class Completion(unittest.TestCase):
    def test_review_only_does_not_convert_source_status(self):
        changed = {"tests/lab/guest.sh", "tests/lab/test_roster.py"}
        for case in ("A01", "A03", "A07", "A21"):
            self.assertTrue(c.unaffected(case, "OTHER_SOURCE", changed))
        for status in ("FAILED", "UNMEASURED", "CURRENT_SOURCE"):
            self.assertFalse(c.unaffected("A01", status, changed))
        for case in ("A09", "A10", "A17", "A18", "A20", "A25"):
            self.assertFalse(c.unaffected(case, "OTHER_SOURCE", changed))

    def test_any_other_change_forbids_reuse(self):
        for path in ("ops/test-db.sh", "Makefile", "internal/ingest/run.go", "db/tables.sql",
                     "tests/integration/workflow_test.go", "tests/lab/unreviewed.py",
                     "tests/fixtures/offset/A.csv", "vendor/code.go", "tests/lab/../test.go"):
            self.assertFalse(c.unaffected("A08", "OTHER_SOURCE", {"tests/lab/roster.sh", path}))
        self.assertFalse(c.unaffected("A08", "OTHER_SOURCE", set()))

    def test_content_add_delete_and_mode(self):
        a = {"old": ("100644", "a"), "mode": ("100644", "a"),
             "edit": ("100755", "b"), "same": ("100755", "a")}
        b = {"new": ("100644", "a"), "mode": ("100755", "a"),
             "edit": ("100755", "a"), "same": ("100755", "a")}
        self.assertEqual(c.delta(a, b), {"mode", "old", "new", "edit"})

    def test_pair_needs_both_media_and_measured_pass(self):
        for case in ("A19", "A25"):
            self.assertFalse(c.measured(case, "PASS", "CURRENT"))
            self.assertTrue(c.measured(case, "PASS", "CURRENT_AND_ROLLBACK"))
            for status in (None, "FAIL", "NOT_RUN", "BLOCKED"):
                self.assertFalse(c.measured(case, status, "CURRENT_AND_ROLLBACK"))
        self.assertFalse(c.measured("A18", "PASS", "OTHER_MEDIA"))
        self.assertTrue(c.measured("A22", "PASS", "CURRENT"))

    def test_reject_stale_local_proof(self):
        values = {"go_sha256": "a" * 64, "war_sha256": "b" * 64}
        self.assertTrue(c.same_artifacts("A17", values, values))
        self.assertFalse(c.same_artifacts("A17", {}, {}))
        self.assertFalse(c.same_artifacts("A17", values, {**values, "war_sha256": "d" * 64}))
        self.assertFalse(c.same_artifacts("A26", values, values))


if __name__ == "__main__":
    unittest.main()
