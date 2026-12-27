"""Release review material contains only typed summaries and references."""

import contextlib
import gzip
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ops import acceptance as a
from ops import evidence_bundle as bundle


class EvidenceBundle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.archive = self.root / "review.tar.gz"
        self.trust = {
            "version": "1.0.0-test",
            "release_sha256": "a" * 64,
            "source_sha256": "b" * 64,
        }
        self.index = a.cases()
        self.enterContext(patch.object(a, "ROOT", self.root))
        self.enterContext(patch.object(a, "EVIDENCE", self.root / "evidence"))
        self.enterContext(patch.dict(os.environ, {"RECON_LAB_RECORD": ""}))

    def attempt(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(a.execute(self.index["A18"]), 3)
        return max(a.EVIDENCE.glob("*/A18/result.json"))

    def test_complete_history_is_sanitized_and_reproducible(self):
        first = self.attempt()
        result = json.loads(first.read_bytes())
        result["observed"] = {"private": "MUST_NOT_APPEAR"}
        result["reviewer"] = "MUST_NOT_APPEAR"
        first.write_text(a.dump(result))
        (first.parent / "MUST_NOT_APPEAR.key").write_bytes(b"private")
        second = self.attempt()
        snapshot = bundle.snapshot(self.index, self.trust)
        for data in snapshot.values():
            self.assertNotIn(b"MUST_NOT_APPEAR", data)
        rows = json.loads(snapshot["history.json"])
        self.assertEqual(len(rows), 2)
        self.assertEqual([r["status"] for r in rows], ["BLOCKED"] * 2)
        self.assertEqual(rows[0]["result_sha256"], a.digest(first))
        self.assertEqual(
            json.loads(snapshot["report.json"])["cases"][17]["run"],
            second.parent.parent.name,
        )
        bundle.write(self.archive, snapshot)
        bundle.verify(self.archive, self.index, self.trust)
        other = self.root / "second.tar.gz"
        bundle.write(other, bundle.snapshot(self.index, self.trust))
        self.assertEqual(other.read_bytes(), self.archive.read_bytes())

    def test_offline_handout_and_archive_must_match(self):
        self.attempt()
        snapshot = bundle.snapshot(self.index, self.trust)
        prefix = bundle.sha(snapshot["manifest.json"])[:16]
        file = self.root / f"recon-evidence-1.0.0-test-{prefix}.tar.gz"
        published = self.root / "acceptance-results.md"
        bundle.write(file, snapshot)
        published.write_bytes(snapshot["results.md"])
        bundle.verify(file, self.index, self.trust, published)
        other = file.with_name("recon-evidence-1.0.0-test-0000000000000000.tar.gz")
        bundle.write(other, snapshot)
        with self.assertRaises(ValueError):
            bundle.verify(other, self.index, self.trust, published)
        published.write_bytes(snapshot["results.md"] + b"PASS\n")
        with self.assertRaises(ValueError):
            bundle.verify(file, self.index, self.trust, published)

    def test_rejects_wrong_release_counts_identity_and_edited_summary(self):
        self.attempt()
        snapshot = bundle.snapshot(self.index, self.trust)
        bundle.write(self.archive, snapshot)
        with self.assertRaises(ValueError):
            bundle.verify(
                self.archive, self.index, self.trust | {"source_sha256": "c" * 64}
            )
        for key in ("history.json", "report.json", "results.md", "registry.json"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                edited = self.root / (key + ".tar.gz")
                bundle.write(edited, snapshot | {key: snapshot[key] + b" "})
                bundle.verify(edited, self.index, self.trust)
        with self.assertRaises(ValueError):
            bundle.check_summary(
                json.loads(snapshot["history.json"]),
                json.loads(snapshot["report.json"]) | {"counts": {"PASS": 26}},
                self.index,
            )
        with self.assertRaises(ValueError):
            bundle.check_summary([], json.loads(snapshot["report.json"]), self.index)

    def test_alias_or_free_text_id_cannot_be_archived(self):
        member = self.attempt()
        root = member.parent.parent
        root.rename(root.with_name("PRIVATE_SITE_ACCOUNT"))
        with self.assertRaises(ValueError):
            bundle.snapshot(self.index, self.trust)

    def test_rejects_hidden_trailers_and_resigned_inconsistent_markdown(self):
        self.attempt()
        snapshot = bundle.snapshot(self.index, self.trust)
        data = bundle.packed(snapshot)
        for corrupted in (
            data + gzip.compress(b"unexpected second member"),
            gzip.compress(gzip.decompress(data) + b"unexpected trailing bytes"),
            data[:-1],
        ):
            with self.subTest(length=len(corrupted)), self.assertRaises(ValueError):
                self.archive.write_bytes(corrupted)
                bundle.verify(self.archive, self.index, self.trust)
        edited = self.root / "forged.tar.gz"
        snapshot["results.md"] = snapshot["results.md"].replace(b"BLOCKED", b"PASS")
        snapshot["manifest.json"] = bundle.manifest(self.trust, snapshot)
        bundle.write(edited, snapshot)
        with self.assertRaises(ValueError):
            bundle.verify(edited, self.index, self.trust)

    def test_never_replaces_a_previous_archive(self):
        snapshot = bundle.snapshot(self.index, self.trust)
        bundle.write(self.archive, snapshot)
        before = self.archive.read_bytes()
        self.attempt()
        with self.assertRaises(FileExistsError):
            bundle.write(self.archive, bundle.snapshot(self.index, self.trust))
        self.assertEqual(before, self.archive.read_bytes())

    def test_reporting_never_writes_through_a_link(self):
        marker = self.root / "must_survive"
        marker.write_bytes(b"not evidence")
        output = self.root / "index.md"
        output.symlink_to(marker)
        with self.assertRaises(ValueError):
            a.publish_summary(output, "replacement", 0o644)
        self.assertEqual(marker.read_bytes(), b"not evidence")
