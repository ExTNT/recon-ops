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
