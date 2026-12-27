import tempfile
import unittest
from pathlib import Path

from upgrade import compatible


class UpgradeLabTest(unittest.TestCase):
    def test_rollbacks_require_identical_live_migrations(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            old,new=root/'old',root/'new'
            for package,version in [(old,'1.0.0-prior'),(new,'1.0.0-candidate')]:
                (package/'db/migrations').mkdir(parents=True)
                (package/'version').write_text(version)
                (package/'db/migrations/001_first.sql').write_text('SELECT 1;')
            compatible(old,new)
            with self.assertRaises(SystemExit):
                compatible(new,new)
            extra=new/'db/migrations/002_second.sql'
            extra.write_bytes(b'SELECT 2;')
            with self.assertRaises(SystemExit):
                compatible(old,new)
            extra.unlink()
            (new/'db/migrations/001_first.sql').write_text('SELECT 3;')
            with self.assertRaises(SystemExit):
                compatible(old,new)
