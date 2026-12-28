"""Automated records and operator decisions must stay distinct."""
import json
import unittest
from ops import technical


class Technical(unittest.TestCase):
    def setUp(self):
        self.result=dict(revisions=2,receipts=2,first='DIFF',second='MATCHED',audited_views=12,
                         browser='156.0.123.3',stale_approval_guarded=True,resumed=False,
                         privacy=dict(gateway_json=130,report_parts=8,cookie_checks=10,
                                      log_files=9,log_lines=455,api_logout_checked=True,
                                      unauthorized_download_denied=True))

    def test_shared_stack_target_is_limited_to_security_and_handover(self):
        for name in technical.STACK_CASES:
            self.assertEqual(technical.command(name, stack=True), ["make","handover-local","test-stack"])
        for name in ("A18", "A24", "A01"):
            with self.assertRaises(ValueError):
                technical.command(name, stack=True)
        with self.assertRaises(ValueError):
            technical.command("A17", stack=1)
        with self.assertRaises(ValueError):
            technical.run_checks(("A17", "A24"))

    def test_browser_measurements(self):
        self.assertEqual(technical.browser(self.result)['privacy']['gateway_json'],130)
        live=self.result|{"privacy":self.result["privacy"]|{"receipt_reloads":2}}
        self.assertEqual(technical.browser(live)["privacy"]["receipt_reloads"],2)
        for invalid in (False,1,3,2.0):
            with self.assertRaises(ValueError):
                technical.browser(self.result|{"privacy":self.result["privacy"]|{"receipt_reloads":invalid}})
        for field,value in [('report_parts',4),('gateway_json',0),('log_files',True),
                            ('api_logout_checked',False),('unauthorized_download_denied',False)]:
            bad=self.result|{'privacy':self.result['privacy']|{field:value}}
            with self.assertRaises(ValueError):technical.browser(bad)

    def test_evidence_is_allowlisted(self):
        data=self.result|{'secret':'NEVER STORE','privacy':self.result['privacy']|{'password':'NEVER STORE'}}
        self.assertNotIn('NEVER STORE', json.dumps(technical.browser(data)))
        with self.assertRaises(ValueError):technical.browser(data|{'resumed':True})

    def test_target_is_never_a_shell_command(self):
        self.assertEqual(technical.command("A17"), ["make","test-stack"])
        self.assertEqual(technical.command("A24"), ["make","test-shadow"])
        self.assertEqual(technical.command("A26"), ["make","handover-local","test-stack"])
        for name in ("make test-stack","A24;sh","A17;date","A26 ","A25"):
            with self.assertRaises(ValueError):technical.command(name)

    def test_manual_checklist_cannot_invent_measurements(self):
        import hashlib
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            artifact=folder/'technical.json'
            proof=dict(technical='test',environment='isolated-stack',case='A17',command='make test-stack',
                       observed=self.result,started_at='2026-01-01T00:00:00Z',elapsed_ms=1,
                       go_sha256='1'*64,war_sha256='2'*64,exit_code=0,status='PASS')
            artifact.write_text(json.dumps(proof))
            record={'case_id':'A17','technical':proof,'evidence':[
                {'file':artifact.name,'sha256':hashlib.sha256(artifact.read_bytes()).hexdigest()}]}
            technical.checked(record,folder/'result.json')
            artifact.write_text('{}')
            with self.assertRaises(ValueError):technical.checked(record,folder/'result.json')

    def test_synthetic_shadow_cannot_be_relabelled_as_site_observations(self):
        data = dict(synthetic=True, valid_days=5, differences=10, shadow_reports=1, dispatched=0,
                    receipts=0, eligible_after_invalidation=3, first_day="2024-01-04", last_day="2024-01-10",
                    reviewed_mapping=True, private="NEVER STORE")
        filtered = technical.shadow(data)
        self.assertNotIn("NEVER STORE", json.dumps(filtered))
        for bad in (dict(synthetic=False),dict(valid_days=4),dict(receipts=1),
                    dict(differences=9),dict(eligible_after_invalidation=5),dict(first_day="2024-01-05"),
                    dict(reviewed_mapping=1),dict(dispatched=False),dict(dispatched=1)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                technical.shadow(data | bad)

    def test_handover_observation_is_strictly_test_only(self):
        data = dict(synthetic=True, test_batches=2, wrong_mode=0, wrong_version=0,
                    premature=0, duplicate=1, document_count=27, private="NEVER STORE")
        filtered = technical.handover(data)
        self.assertNotIn("NEVER STORE", json.dumps(filtered))
        for bad in (dict(synthetic=False), dict(test_batches=1),dict(duplicate=True),dict(wrong_mode=1),
                    dict(wrong_version=2),dict(premature=1),dict(document_count=0),dict(document_count=26)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                technical.handover(data | bad)

    def test_shadow_marker_requires_one_passing_named_test(self):
        sample=dict(synthetic=True,valid_days=5,first_day="2024-01-04",last_day="2024-01-10",
                    differences=10,shadow_reports=1,dispatched=0,receipts=0,
                    reviewed_mapping=True,eligible_after_invalidation=3)
        observation="    shadow_test.go:215: OBSERVED A24 "+json.dumps(sample)+"\n"
        success="--- PASS: TestShadowChain (3.34s)\n"
        self.assertEqual(technical.measure("A24",observation+success),(sample,{}))
        for bad in (observation, success, observation*2+success, observation+success*2,
                    observation+success.replace("PASS","SKIP")):
            with self.assertRaises(ValueError):
                technical.measure("A24",bad)
