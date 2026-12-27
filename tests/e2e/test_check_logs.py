import contextlib
import io
from pathlib import Path
import tempfile
import unittest

from check_logs import check_logs


class LogTests(unittest.TestCase):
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
