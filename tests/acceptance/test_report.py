"""Regression tests for fail-closed evidence validation, without field actions."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from ops import acceptance


class Evidence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.row = acceptance.cases()["A10"]
        self.case("A10")

    def case(self, identifier):
        self.root = Path(self.tmp.name)/identifier
        self.root.mkdir()
        self.file = self.root/"result.json"

    def test_automatic_source_uses_the_release_inventory_and_rejects_changes(self):
        with patch.object(acceptance, "ROOT", self.root), patch.object(
                acceptance.release, "SOURCE_INPUTS", ("Makefile", "vendor")):
            (self.root/"Makefile").write_text("verify:\n")
            vendor = self.root/"vendor"
            vendor.mkdir()
            (vendor/"modules.txt").write_text("test\n")
            manifest = self.root/"SOURCE.sha256"
            manifest.write_text(acceptance.release.source_manifest(self.root))
            original = acceptance.source_digest()
            self.assertEqual(original, acceptance.digest(manifest))
            acceptance.check_source(original)
            (self.root/"README.md").write_text("new review\n")
            acceptance.check_source(original)
            for file in (vendor/"modules.txt", self.root/"Makefile"):
                before = file.read_bytes()
                file.write_bytes(before+b"changed\n")
                with self.assertRaisesRegex(ValueError, "源码"):
                    acceptance.check_source(original)
                file.write_bytes(before)
            (vendor/"alias").symlink_to("modules.txt")
            with self.assertRaises(ValueError):
                acceptance.source_digest()

    def test_manual_checklist_is_blocked(self):
        result = {}
        acceptance.acquire(acceptance.cases()["A25"], self.root, result)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertTrue((self.root/"checklist.md").is_file())
        self.assertNotIn("command", result)

    def test_disallow_other_commands(self):
        for command in ["make drill-cutover", "make test-core install", "bash ops/install.sh"]:
            with self.assertRaises(ValueError):
                acceptance.runner({**self.row, "runner":command})

    def test_no_pass_without_evidence(self):
        self.file.write_text(acceptance.dump({
            "status":"PASS", "case_id":"A10", "task_ids":self.row["task_ids"]
        }))
        with self.assertRaisesRegex(ValueError,"实际结果"):
            acceptance.checked(self.row, self.file)

    def test_digest_and_authorship(self):
        self.case("A26")
        signed = acceptance.cases()["A26"]
        artifact = self.root/"notes"
        artifact.write_text("test-only")
        r = dict(status="PASS", case_id="A26", task_ids=signed["task_ids"],
                 started_at="2026-01-01T00:00:00Z", observed={"result":"test"},
                 evidence=[{"file":"notes", "sha256":acceptance.digest(artifact)}])
        self.file.write_text(acceptance.dump(r))
        with self.assertRaisesRegex(ValueError,"复核人"):
            acceptance.checked(signed, self.file)
        r["reviewer"] = "test-reviewer"
        self.file.write_text(acceptance.dump(r))
        artifact.write_text("changed")
        with self.assertRaisesRegex(ValueError,"摘要"):
            acceptance.checked(signed, self.file)

    def test_manual_pass_requires_detached_review(self):
        self.case("A17")
        signed=acceptance.cases()["A17"]
        notes=self.root/"notes"
        notes.write_text("test-only signature verification")
        r=dict(status="PASS",case_id="A17",task_ids=signed["task_ids"],environment="operator",
               started_at="2026-01-01T00:00:00Z",observed={"test":"signature"},
               operator="test-operator",reviewer="test-reviewer",
               evidence=[{"file":"notes","sha256":acceptance.digest(notes)}])
        self.file.write_text(acceptance.dump(r))
        with self.assertRaisesRegex(ValueError,"签名"):
            acceptance.checked(signed,self.file)
        private=self.root/'private'
        public=self.root/'trusted.pub'
        subprocess.run(['openssl','genpkey','-algorithm','EC','-pkeyopt','ec_paramgen_curve:P-256',
                        '-out',private],check=True,capture_output=True)
        subprocess.run(['openssl','pkey','-in',private,'-pubout','-out',public],check=True,capture_output=True)
        subprocess.run(['openssl','dgst','-sha256','-sign',private,
                        '-out',self.root/'review.sig',self.file],check=True,capture_output=True)
        self.assertEqual(acceptance.checked(signed,self.file,public)['case_id'],'A17')
        notes.rename(self.root/'technical.json')
        r['evidence'][0]['file']='technical.json'
        self.file.write_text(acceptance.dump(r))
        subprocess.run(['openssl','dgst','-sha256','-sign',private,
                        '-out',self.root/'review.sig',self.file],check=True,capture_output=True)
        with self.assertRaisesRegex(ValueError,'独立'):
            acceptance.checked(signed,self.file,public)
        (self.root/'technical.json').rename(notes)
        r['evidence'][0]['file']='notes'
        self.file.write_text(acceptance.dump(r))
        subprocess.run(['openssl','dgst','-sha256','-sign',private,
                        '-out',self.root/'review.sig',self.file],check=True,capture_output=True)
        r["observed"]={"test":"changed after review"}
        self.file.write_text(acceptance.dump(r))
        with self.assertRaisesRegex(ValueError,"签名"):
            acceptance.checked(signed,self.file,public)

    def test_concurrency_rejects_single_backend(self):
        self.case("A08")
        row = acceptance.cases()["A08"]
        self.file.write_text(acceptance.dump({
            "status":"PASS", "case_id":"A08", "task_ids":row["task_ids"],
            "environment":"postgres-standalone"
        }))
        with self.assertRaisesRegex(ValueError, "多连接"):
            acceptance.checked(row, self.file)

    def test_newest_observation_uses_execution_time(self):
        past=dict(started_at="2026-12-27T22:59:00+08:00")
        later=dict(started_at="2026-12-27T15:00:00Z")
        self.assertGreater(acceptance.run_order(later,"a"),acceptance.run_order(past,"z"))
        for wrong in (None, 42, "", "2026-05-20", "2026-05-20T18:00:00"):
            with self.assertRaises(ValueError):
                acceptance.run_order(dict(started_at=wrong),"run")

    def test_summary_excludes_unreviewed_raw_notes(self):
        raw=dict(case_id="A24",environment="DO NOT EXPOSE",observed={"review":"DO NOT EXPOSE"},
                 status="BLOCKED",technical={"case":"A24","environment":"isolated-shadow",
                                               "status":"PASS","observed":{"valid_days":5,"differences":10,"dispatched":0}})
        rec=acceptance.summary(acceptance.cases()["A24"],raw,"run")
        self.assertNotIn("DO NOT EXPOSE",str(rec))
        self.assertIn("合成",rec['measurement'])
        self.assertEqual(rec['status'],'BLOCKED')
        self.assertEqual(rec['environment'],'operator')
