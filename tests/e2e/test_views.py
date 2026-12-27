import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from portal import output_dir


class ScreenshotTests(unittest.TestCase):
    def test_private_directory_only(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, E2E_VIEW_DIR=tmp):
            root = Path(tmp)
            self.assertEqual(output_dir(), root)
            root.chmod(0o755)
            with self.assertRaises(SystemExit):
                output_dir()
            root.chmod(0o700)
            (root/"occupied").touch()
            with self.assertRaises(SystemExit):
                output_dir()
            with patch.dict(os.environ, E2E_VIEW_DIR="."):
                with self.assertRaises(SystemExit):
                    output_dir()


class LoginTimings(unittest.TestCase):
    def test_only_record_allowlisted_events_and_non_sensitive_status(self):
        from portal import LoginProbe, BASE
        probe=LoginProbe()
        probe.response(BASE+"gateway/csrf",204)
        probe.response(BASE+"gateway/me",401)
        probe.response(BASE+"gateway/sessions?value=private",200)
        probe.response(BASE+"gateway/sessions","private")
        probe.response(BASE+"gateway/sessions",504)
        probe.response("https://elsewhere.example/session/private",500)
        summary=probe.summary()
        self.assertNotIn("private",summary)
        self.assertNotIn("http",summary)
        self.assertIn("csrf 204",summary)
        self.assertIn("me 401",summary)
        self.assertIn("sessions 504",summary)
        self.assertNotIn("sessions 200",summary)
        self.assertEqual(len(probe.events),3)

    def test_summary_cannot_include_later_business_requests(self):
        from portal import LoginProbe, BASE
        p=LoginProbe()
        for _ in range(100):
            p.response(BASE+"gateway/csrf",204)
        self.assertLessEqual(len(p.events),8)
        p.response(BASE+"gateway/reports/99/download",200)
        self.assertNotIn("reports",p.summary())


class BackupClock(unittest.TestCase):
    def test_age_and_registration(self):
        from portal import backup_present
        source={"backup_at":"2026-12-27T17:06:02.123Z","backup_point_at":"2026-12-28T01:03:00+08:00",
                "server_time":"2026-12-27T17:06:10.456Z","backup_age_seconds":190}
        self.assertTrue(backup_present(source))
        missing={k:None for k in source if k.startswith("backup")}
        self.assertFalse(backup_present(missing))
        for bad in (source|{"backup_age_seconds":8},source|{"backup_age_seconds":True},
                    source|{"backup_at":"2026-12-27T17:02:59Z"},
                    source|{"backup_point_at":"2026-12-27T17:03:00"},source|{"backup_point_at":None},{}):
            with self.assertRaises(AssertionError):
                backup_present(bad)
