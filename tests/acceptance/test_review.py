"""Operator forms are never signed or approved by a build or test runner."""
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from ops import acceptance as a
from ops import acceptance_review as review
from ops import evidence_bundle


class Review(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.request = self.root / "private"
        self.index = a.cases()
        self.row = self.index["A18"]
        self.trust = dict(version="1.0.0-test", release_sha256="a"*64, source_sha256="b"*64)
        self.enterContext(patch.object(a, "EVIDENCE", self.root / "ledger"))
        self.private = self.root / "test-only"
        self.public = self.root / "test-only.pub"
        self.enterContext(patch.dict(os.environ, {
            "RECON_ACCEPTANCE_REVIEW_KEY": str(self.public), "RECON_LAB_RECORD": "",
        }))
        subprocess.run(["openssl", "genpkey", "-algorithm", "EC", "-pkeyopt",
                        "ec_paramgen_curve:P-256", "-out", self.private], check=True, capture_output=True)
        subprocess.run(["openssl", "pkey", "-in", self.private, "-pubout", "-out", self.public],
                       check=True, capture_output=True)
        self.form = self.request / "result.json"
        review.prepare(self.row, self.request, self.trust)
        self.data = json.loads(self.form.read_bytes())

    def observed(self):
        attachment = self.request / "受控记录.txt"
        attachment.write_text("unit-test only")
        self.data.update(status="PASS", started_at="2026-01-10T13:00:00+08:00", elapsed_ms=1250,
                         observed={"private": "NOT_FOR_EXPORT"}, operator="test-op", reviewer="test-auditor",
                         evidence=[{"file": attachment.name, "sha256": a.digest(attachment)}])

    def endorse(self):
        self.form.write_text(a.dump(self.data))
        subprocess.run(["openssl", "dgst", "-sha256", "-sign", self.private,
                        "-out", self.request / "review.sig", self.form], check=True, capture_output=True)

    def submit(self):
        return review.submit(self.row, self.request, self.trust)

    def test_blank_form_is_private_and_cannot_be_counted(self):
        self.assertEqual(self.data["status"], "NOT_RUN")
        self.assertIsNone(self.data["reviewer"])
        self.assertEqual(self.request.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.form.stat().st_mode & 0o777, 0o600)
        self.assertFalse(a.EVIDENCE.exists())
        with self.assertRaises(FileExistsError):
            review.prepare(self.row, self.request, self.trust)
        for row, target in ((self.index["A10"], self.root / "wrong"),
                            (self.row, a.EVIDENCE), (self.row, Path("relative"))):
            with self.assertRaises(ValueError):
                review.prepare(row, target, self.trust)
        self.endorse()
        with self.assertRaises(ValueError):
            self.submit()

    def test_endorsed_original_bytes_archive_once_without_publishing_private_notes(self):
        self.observed()
        self.endorse()
        target = self.submit()
        self.assertEqual(target.read_bytes(), self.form.read_bytes())
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.form.write_text("changed source")
        records = list(a.verified_records(self.index))
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0][1], self.data)
        snapshot = evidence_bundle.snapshot(self.index, self.trust)
        for item in snapshot.values():
            self.assertNotIn(b"NOT_FOR_EXPORT", item)
            self.assertNotIn(b"test-auditor", item)
        with self.assertRaises(ValueError):
            evidence_bundle.snapshot(self.index, self.trust | dict(release_sha256="d"*64))
        self.endorse()
        with self.assertRaisesRegex(ValueError, "重复"):
            self.submit()
        self.assertEqual(len(list(a.EVIDENCE.iterdir())), 1)

    def test_wrong_identity_or_media_is_rejected_before_publication(self):
        self.observed()
        original = self.data.copy()
        future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        for changes in ({"reviewer": "TEST-OP"}, {"started_at": future}, {"started_at": "2026-01-01"},
                        {"elapsed_ms": True}, {"observed": {}}, {"build_digest": "c"*64},
                        {"source_digest": "b"*63}, {"version": "1.0.1"}, {"environment": "postgres"},
                        {"expected": "altered"}, {"status": "NOT_RUN"}, {"blocker": "open"},
                        {"review_schema": "unknown"}, {"case_id": "A20"}, {"input_sha256": "malformed"}):
            self.data = original | changes
            self.endorse()
            with self.subTest(fields=list(changes)), self.assertRaises(ValueError):
                self.submit()
        self.assertEqual(list(a.EVIDENCE.glob("*")), [])

    def test_untrusted_material_never_enters_the_ledger(self):
        self.observed()
        self.endorse()
        extra = self.request / ".raw.key"
        extra.write_text("not part of this review")
        with self.assertRaises(ValueError):
            self.submit()
        extra.unlink()
        item = self.data["evidence"][0]
        path = self.request / item["file"]
        elsewhere = self.root / "other"
        path.rename(elsewhere)
        path.symlink_to(elsewhere)
        with self.assertRaises(ValueError):
            self.submit()
        path.unlink()
        os.mkfifo(path)
        with self.assertRaises(ValueError):
            self.submit()
        path.unlink()
        elsewhere.rename(path)
        path.write_text("tampered attachment")
        with self.assertRaises(ValueError):
            self.submit()
        path.write_text("unit-test only")
        self.form.write_bytes(self.form.read_bytes() + b" ")
        with self.assertRaises(ValueError):
            self.submit()
        for name in ("../other", "/tmp/other", "review.sig", "result.json", "x\\y", "x\ny"):
            item["file"] = name
            self.endorse()
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.submit()
        self.assertEqual(list(a.EVIDENCE.glob("*")), [])

    def test_failed_review_preserves_the_signature_as_well(self):
        self.observed()
        self.data.update(status="FAIL", blocker="outstanding finding")
        self.endorse()
        target = self.submit()
        self.assertEqual(a.checked(self.row, target)["status"], "FAIL")
        (target.parent / "review.sig").unlink()
        with self.assertRaisesRegex(ValueError, "签名"):
            list(a.verified_records(self.index))

    def test_concurrent_import_has_one_new_run(self):
        self.observed()
        self.endorse()
        with ThreadPoolExecutor(max_workers=2) as executor:
            work = [executor.submit(self.submit) for _ in range(2)]
        self.assertEqual(sum(job.exception() is None for job in work), 1)
        self.assertEqual(sum("重复" in str(job.exception()) for job in work), 1)
        self.assertEqual(len(list(a.verified_records(self.index))), 1)

    def test_extracted_sources_never_use_an_unrelated_parent_repository(self):
        with patch.object(a, "ROOT", self.root), patch("subprocess.run") as invocation:
            self.assertIsNone(a.commit())
            invocation.assert_not_called()
