import contextlib
import io
from pathlib import Path
import tempfile
import unittest

from check_logs import check_logs


class LogTests(unittest.TestCase):
    def test_query_failure_reports_only_route_class_status_and_clock(self):
        from portal import query_rows
        rows = [{"number": 9}]
        self.assertEqual(query_rows("reports", [200, {"items": rows}], 4), rows)
        self.assertEqual(query_rows("pending-inputs", [200, {"items": []}], 0), [])
        for path, response, expected in (
            ("config-versions", [502, "sensitive"], "config-versions status 502"),
            ("cases/4912/events", [401, {"sensitive": True}], "case-events status 401"),
            ("alerts", [200, {"irrelevant": []}], "alerts status 200"),
            ("files", [200, {"items": None}], "files status 200"),
            ("reports", [200, {"items": ["sensitive"]}], "reports status 200"),
            ("assignments", [204, {"items": []}], "assignments status 204"),
            ("private?x=sensitive", ["sensitive", {}], "unknown status unavailable"),
            ("batches", None, "batches status unavailable"),
            ("cases/4912/events/token", [499, {}], "unknown status 499"),
        ):
            with self.subTest(expected=expected), self.assertRaises(AssertionError) as err:
                query_rows(path, response, 322)
            self.assertEqual(str(err.exception), "Browser query " + expected + " after 322 ms")

    def test_receipt_after_reload_is_for_this_exact_assignment(self):
        from portal import check_receipt
        assignment=dict(scope_id="TEST01",recipient="RECIPIENT",report_id=44,revision=2,
                        business_date="2026-12-18",delivery_id=8)
        receipt=dict(assignment,id=9)
        old=dict(assignment,delivery_id=7,revision=1,report_id=43)
        check_receipt([old,receipt],assignment)
        for invalid in ([receipt,receipt],[old],[]):
            with self.assertRaises(AssertionError):
                check_receipt(invalid,assignment)
        for name,value in assignment.items():
            with self.subTest(name=name),self.assertRaises(AssertionError):
                check_receipt([old,{**receipt,name:value+1 if isinstance(value,int) else value+"B"}],assignment)

    def test_log_canaries(self):
        cfg = {"environment": "isolated", "mode": "TEST", "scope_id": "TEST01",
               "users": [{"password": "synthetic-secret-a"}]}
        with tempfile.TemporaryDirectory() as path:
            folder = Path(path)
            log = folder / "access.log"
            with self.assertRaises(ValueError):
                check_logs(cfg, [folder])
            log.write_text("2026-12-18 request001 POST 200 200 0.10 0.08\n")
            with contextlib.redirect_stdout(io.StringIO()):
                check_logs(cfg, [folder])
            for item in ['synthetic-secret-a', 'RECONSESSION=1af7c9810', 'Bearer x11223344',
                         '{"password":"abcdef"}', 'TEST01,XTEST,T002,01', 'X-CSRF-Token: 123456',
                         'postgresql://name:somecredential@localhost:5432']:
                log.write_text(item)
                with self.assertRaises(ValueError) as exc:
                    check_logs(cfg, [folder])
                self.assertNotIn(item, str(exc.exception))

    def test_portal_payload_and_report_credentials(self):
        from portal import private_value, safe_payload
        secrets = [b"synthetic-secret-a", b"opaque-session-1"]
        self.assertTrue(safe_payload({"grants":[{"scope_id":"TEST01","role":"OPS"}],"fence_token":2}, secrets))
        for data in ({"rows":[{"Token":"opaque"}]}, {"key":"prefix synthetic-secret-a"},
                     {"API_token":"value"}, {"authorization":"anything"}, {"password":"p"},
                     {"audit":{"token_hash":"sensitive"}}):
            self.assertFalse(safe_payload(data,secrets))
        self.assertTrue(private_value(b"csv,opaque-session-1,1",secrets))
        self.assertFalse(private_value(b"csv,T001,1",secrets))

    def test_canary_without_label(self):
        cfg = {"environment":"isolated","mode":"TEST","scope_id":"TEST01","users":[{"password":"abc"}]}
        with tempfile.TemporaryDirectory() as path:
            folder = Path(path)
            (folder/"gateway").write_text("unlabelled opaque-value here")
            with self.assertRaises(ValueError) as exc:
                check_logs(cfg, [folder], [b"opaque-value"])
            self.assertNotIn("opaque-value", str(exc.exception))
