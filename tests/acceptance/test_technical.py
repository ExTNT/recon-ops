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

    def test_browser_measurements(self):
        self.assertEqual(technical.browser(self.result)['privacy']['gateway_json'],130)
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
        for name in ("make test-stack","A24","A17;date","A26","A25"):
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
