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

    def test_report_cannot_carry_unmeasured_or_extra_fields(self):
        self.attempt()
        files=bundle.snapshot(self.index,self.trust)
        item=json.loads(files['report.json'])['cases'][17]
        for fields in (dict(measurement='unmeasured'),dict(measurements={'private':'x'})):
            report=json.loads(files['report.json'])
            report['cases'][17]=item|fields
            with self.subTest(fields=list(fields)),self.assertRaises(ValueError):
                bundle.check_summary(json.loads(files['history.json']),report,self.index)

    def test_only_latest_measured_automatic_run_matches_the_source(self):
        current = self.trust["source_sha256"]
        history = [dict(case="A08", run="earlier", status="PASS", source_digest=current),
                   dict(case="A08", run="selected", status="PASS", source_digest="d"*64),
                   dict(case="A09", run="measured", status="PASS", source_digest=current),
                   dict(case="A10", run="legacy", status="PASS"),
                   dict(case="A12", run="failed", status="FAIL", source_digest=current),
                   dict(case="A14", run="no-values", status="PASS", source_digest=current),
                   dict(case="A19", run="review", status="PASS", source_digest=current)]
        report = {"cases": [dict(id=row["case"], run=row["run"], status=row["status"],
                                 measurements={"rows":1}) for row in history[1:]]}
        report["cases"].append(dict(id="A01", run=None, status="NOT_RUN"))
        del report["cases"][4]["measurements"]
        self.assertEqual(bundle.source_checks(history, report, current), dict(
            A01="UNMEASURED", A08="OTHER_SOURCE", A09="CURRENT_SOURCE",
            A10="UNMEASURED", A12="FAILED", A14="UNMEASURED"))
        with self.assertRaises(ValueError):
            bundle.source_checks(history, report, "")

    def test_pair_identity_and_latest_exercise(self):
        current=self.trust['release_sha256']
        fallback='c'*64
        run='20261227T203237.000000Z-01234567'
        data=dict(status='BLOCKED',started_at='2026-12-27T20:32:37+00:00',
                  technical=dict(status='PASS',release_sha256=current,prior_sha256=fallback))
        entry=bundle.public_row('A19',data,run,'0'*64)
        self.assertEqual(entry['tested_prior_sha256'],fallback)
        fresh=bundle.public_row('A18',data|{'technical':dict(status='PASS',release_sha256=current)},run,'0'*64)
        report={'cases':[dict(id='A18',run=run),dict(id='A19',run=run),dict(id='A20',run=None)]}
        other=entry|dict(tested_prior_sha256='d'*64,run='20261225T103237.000000Z-01234567')
        pair=bundle.release_checks([entry,other,fresh],report,current,fallback)
        self.assertEqual(pair['A18'],'CURRENT')
        self.assertEqual(pair['A19'],'CURRENT_AND_ROLLBACK')
        self.assertEqual(pair['A20'],'UNMEASURED')
        self.assertEqual(bundle.release_checks([entry,fresh],report,current,'e'*64)['A19'],'OTHER_MEDIA')
        changed=bundle.release_checks([entry,fresh],report,'f'*64,fallback)
        self.assertEqual(changed['A18'],'OTHER_MEDIA')
        self.assertEqual(changed['A19'],'OTHER_MEDIA')
        report['cases'][1]['run']=other['run']
        self.assertEqual(bundle.release_checks([entry,other,fresh],report,current,fallback)['A19'],'OTHER_MEDIA')
        failed=entry|dict(technical_status='FAIL',run=other['run'])
        self.assertEqual(bundle.release_checks([entry,failed,fresh],report,current,fallback)['A19'],'FAILED')

    def test_recompute_local_summary_and_check_postgres_types(self):
        local=a.acceptance_core.measurements('A10',a.acceptance_core.expected_observation('A10'))
        row=dict(status='PASS',technical=None,measurement=None,id='A10',measurements=local)
        bundle.check_observations(row)
        for update in (dict(conserved=1),dict(private='x'),dict(deltas_minor=[0,0])):
            with self.assertRaises(ValueError):
                bundle.check_observations(row|dict(measurements=local|update))
        db=dict(a.acceptance_pg.EXPECTED['A01'])
        row.update(id='A01',measurements=db)
        bundle.check_observations(row)
        for update in (dict(closed_day_due=False),dict(private='x'),dict(capacity=[])):
            with self.assertRaises(ValueError):
                bundle.check_observations(row|dict(measurements=db|update))

    def test_pair_proof_needs_two_distinct_media(self):
        self.attempt()
        files=bundle.snapshot(self.index,self.trust)
        history=json.loads(files['history.json'])
        report=json.loads(files['report.json'])
        run=history[0]["run"]
        report["cases"][17].update(status="NOT_RUN",run=None)
        report["cases"][18].update(technical="PASS",status="BLOCKED",run=run,
                                   measurement="隔离客机 compact · 1.0.0-test · 上一版 1.0.0-prior")
        entry=history[0]|dict(case='A19',technical_status='PASS',tested_release_sha256='a'*64)
        for change in ({},dict(tested_prior_sha256='a'*64),dict(tested_prior_sha256='short')):
            with self.assertRaises(ValueError):
                bundle.check_summary([entry|change],report,self.index)
        bundle.check_summary([entry|dict(tested_prior_sha256='c'*64)],report,self.index)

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

    def test_unresolved_records_keep_verifiable_attachments(self):
        path = self.attempt()
        data = json.loads(path.read_bytes())
        (path.parent / "checklist.md").write_text("changed after review")
        for status in ("BLOCKED", "FAIL", "NOT_RUN"):
            path.write_text(a.dump(data | {"status": status}))
            with self.subTest(status=status), self.assertRaisesRegex(ValueError, "摘要"):
                bundle.snapshot(self.index, self.trust)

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
