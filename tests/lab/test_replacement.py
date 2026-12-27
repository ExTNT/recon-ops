import datetime as dt
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import replacement


class ReplacementLabTest(unittest.TestCase):
    def test_only_regular_sparse_files(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            with self.assertRaises(SystemExit):
                replacement.attach(Path('/dev/null'),root,'source.raw')
            disk=root/'backup.raw'
            disk.write_bytes(b'DISK')
            link=root/'wrong.raw'
            link.symlink_to(disk)
            with self.assertRaises(SystemExit):
                replacement.attach(link,root,'source.raw')
            args=replacement.attach(disk,root,'source.raw')
            self.assertIn('readonly=on',args[-1])
            self.assertIn('file=source.raw',args[-1])
            with self.assertRaises(SystemExit):
                replacement.attach(disk,root,'source.raw')

    def test_change_is_synthetic_and_closed(self):
        old='lab_check_0123456789ab'
        new='lab_check_987654321abc'
        point='recon_20261227T100000Z'
        now=dt.datetime(2026,12,27,tzinfo=dt.timezone.utc)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            approval=replacement.sign(root,'prepare-rebuild',old,new,'1.0.0-test',point,now)
            x=json.loads(approval.read_bytes())
            self.assertIs(x['test_only'],True)
            self.assertEqual(x['actions'],['prepare-rebuild'])
            self.assertEqual(x['source_instance'],old)
            self.assertNotEqual(x['reviewer'],x['operator'])
            self.assertNotIn('activate',x['actions'])
            subprocess.run(['openssl','dgst','-sha256','-verify',root/'incident-review.pub',
                            '-signature',str(approval)+'.sig',approval],check=True)
            for args in (('activate',old,new),('rebuild',old,old),
                         ('prepare-rebuild','production',new)):
                with self.assertRaises(SystemExit):
                    replacement.sign(root,*args,'1.0.0-test',point,now)

    def test_preservation_approval(self):
        old='lab_check_0123456789ab'
        new='lab_check_987654321abc'
        version='1.0.0-test'
        point='recon_20261227T100000Z'
        now=dt.datetime(2026,12,27,tzinfo=dt.timezone.utc)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            before=root/'before'
            before.mkdir()
            replacement.sign(root,'prepare-rebuild',old,new,version,point,now)
            for folder,instance,action in [(before,old,'hold-evidence'),(root,new,'release-evidence')]:
                path=replacement.order(folder,instance,version,point,now,action)
                data=json.loads(path.read_bytes())
                self.assertEqual(data['scope_id'],'TEST01')
                self.assertEqual(data['hold_id'],'QA_HOLD')
                self.assertIs(data['test_only'],True)
                self.assertEqual(data['instance'],instance)
                self.assertEqual(data['actions'],[action])
                subprocess.run(['openssl','dgst','-sha256','-verify',folder/'incident-review.pub',
                                '-signature',str(path)+'.sig',path],check=True)
            self.assertNotEqual((before/'incident-review.pub').read_bytes(),
                                (root/'incident-review.pub').read_bytes())
            for node,target in [('SITE01','hold-evidence'),(old,'activate')]:
                with self.assertRaises(SystemExit):
                    replacement.order(root,node,version,point,now,target)
