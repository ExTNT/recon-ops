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

    def test_forward_upgrade_requires_unchanged_prefix_and_new_migration(self):
        with tempfile.TemporaryDirectory() as folder:
            old,new=Path(folder)/'a',Path(folder)/'b'
            for pkg,name in [(old,'1.0.0-earlier'),(new,'1.0.0-next')]:
                (pkg/'db/migrations').mkdir(parents=True)
                (pkg/'version').write_text(name)
                (pkg/'db/migrations/001_base.sql').write_text('SELECT 1;')
            with self.assertRaises(SystemExit):
                compatible(old,new,forward=True)
            (new/'db/migrations/002_next.sql').write_text('SELECT 2;')
            compatible(old,new,forward=True)
            with self.assertRaises(SystemExit):
                compatible(new,old,forward=True)
            (new/'db/migrations/001_base.sql').write_text('SELECT 3;')
            with self.assertRaises(SystemExit):
                compatible(old,new,forward=True)

    def test_refuse_unrelated_account(self):
        import accounts
        identity='lab_check_0123456789ab'
        data=dict(instance=identity,mode='TEST',scope_id='TEST01',
                  environment='isolated',confirm='RUN-ISOLATED-E2E')
        issued=dict(username='qa_newhire',person='qa_person',scope_id='TEST01',roles=[])
        accounts.validate(data,identity,issued)
        for bad in [dict(username='OPS'),dict(scope_id='TEST02'),dict(roles=['ADMIN'])]:
            with self.assertRaises(SystemExit):
                accounts.validate(data,identity,issued|bad)
        for bad in [dict(environment='production'),dict(scope_id='OTHER'),dict(mode='SHADOW')]:
            with self.assertRaises(SystemExit):
                accounts.validate(data|bad,identity,issued)
