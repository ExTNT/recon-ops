"""Read-only or isolated regression checks for operator entry points."""
import ast
import datetime as dt
import filecmp
import io
import runpy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
import yaml

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'ops'))
import change
import point
import qualify
import release
import shadow


class Operations(unittest.TestCase):
    def test_explicit_approvals(self):
        now=dt.datetime.now(dt.timezone.utc)
        a=dict(instance='sample',change='CH01',operator='A',reviewer='B',reason='isolation',
               backup='safe',from_version='V1',to_version='V2',approved=True,actions=['upgrade'],
               starts=(now-dt.timedelta(seconds=60)).isoformat(),expires=(now+dt.timedelta(seconds=60)).isoformat())
        change.validate(a,'sample','upgrade','V2',now)
        for bad in (dict(instance='foreign'),dict(operator='B'),dict(approved=False),dict(actions='upgrade'),
                    dict(to_version='V3'),dict(expires=now.isoformat())):
            with self.assertRaises(ValueError): change.validate(a|bad,'sample','upgrade','V2',now)

    def test_consecutive_and_missing_calendar(self):
        dates={f'2026-12-{i}':('CLOSED' if i in [19,20] else 'OPEN') for i in range(17,24)}
        d=shadow.days(dates,'2026-12-17',5)
        self.assertEqual([s[-2:] for s in d],['17','18','21','22','23'])
        del dates['2026-12-19']
        with self.assertRaises(SystemExit): shadow.days(dates,'2026-12-17',5)

    def test_input_validation(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            f=root/'source'
            f.write_text('sealed')
            c=root/'SHA256SUMS'
            c.write_text(release.checksum(f)+'  ./source\n')
            self.assertIn('source',release.inventory(root,c.name))
            (root/'bad').symlink_to(f)
            with self.assertRaises(SystemExit): release.inventory(root,c.name)
            (root/'bad').unlink()
            c.write_text(release.checksum(f)+'  ../source\n')
            with self.assertRaises(SystemExit): release.inventory(root,c.name)

    def test_architecture_and_tag(self):
        with TemporaryDirectory() as tmp:
            image=Path(tmp)/'test.tar'
            for arch in ['arm64','amd64']:
                with tarfile.open(image,'w') as t:
                    for name,doc in [('manifest.json',[{'RepoTags':['approved'],'Config':'c.json'}]),('c.json',dict(os='linux',architecture=arch))]:
                        b=json.dumps(doc).encode()
                        info=tarfile.TarInfo(name)
                        info.size=len(b)
                        t.addfile(info,io.BytesIO(b))
                with self.assertRaises(SystemExit): release.config_digest(image,'unknown')
                if arch=='amd64': self.assertTrue(release.config_digest(image,'approved').startswith('sha256:'))
                else:
                    with self.assertRaises(SystemExit): release.config_digest(image,'approved')

    def test_backup_parents(self):
        ref=dict(error=False,label='diff',archive={'start':'A','stop':'B'},reference=['full'])
        info=[dict(status=dict(code=0),name='recon',backup=[ref])]
        with self.assertRaises(SystemExit): point.latest(info)
        info[0]['backup'].insert(0,dict(error=False,label='full'))
        self.assertEqual(point.latest(info)['label'],'diff')

    def test_capacity(self):
        def run(rate):
            return subprocess.run(['ops/capacity.sh','100','2','10','10','10','10','20','101',rate,'10'],
                                  capture_output=True,text=True)
        self.assertEqual(run('10').returncode,1)
        raw=json.loads(run('20').stdout)
        self.assertEqual((raw['required_local_bytes'],raw['catch_up_seconds']),(300,11))
        ok=dict(rows_per_source=1500000,mode='all',different=1500000,matched=0,conserved=True,
                rss_bytes=1,worker_seconds=600,end_to_end_seconds=900,rows_per_second=5000)
        qualify.check_result(ok)
        for wrong in (dict(rows_per_second=4999),dict(worker_seconds=601),dict(conserved=False),dict(end_to_end_seconds=901)):
            with self.assertRaises(SystemExit):qualify.check_result(ok|wrong)

    def test_no_implicit_action(self):
        env={'PATH':os.environ['PATH']}
        for name in ('cutover','upgrade','bootstrap','rollback','verify-offline','restore-isolated','qualify',
                     'shadow','compare-shadow','entry-check','check-backup'):
            with self.subTest(name=name):
                r=subprocess.run(['ops/'+name+'.sh'],capture_output=True,text=True,env=env)
                self.assertEqual(r.returncode,3,r.stderr)
                self.assertIn('BLOCKED',r.stderr)

    def test_manifests_current(self):
        with TemporaryDirectory() as tmp:
            new=Path(tmp)
            shutil.copytree(ROOT/'deploy',new/'deploy')
            (new/'ops').mkdir()
            shutil.copy2(ROOT/'ops/generate-manifests.py',new/'ops')
            subprocess.run([sys.executable,new/'ops/generate-manifests.py'],check=True)
            for f in ROOT.glob('deploy/k3s/**/*.yaml'):
                self.assertTrue(filecmp.cmp(f,new/f.relative_to(ROOT),shallow=False),str(f))
        raw=subprocess.check_output([sys.executable,'ops/render.py','standard','node01','01234','1.2.3','--stage','migration','--upgrade'])
        self.assertEqual(yaml.safe_load(raw)['spec']['template']['spec']['containers'][0]['args'],['migrate'])
        for action in ['status','open','freeze','bootstrap']:
            result=subprocess.run([sys.executable,'ops/maintenance.py',action],input=raw,capture_output=True,check=True)
            pod=yaml.safe_load(result.stdout)['spec']['template']['spec']
            if action=='bootstrap':
                self.assertEqual(pod['securityContext']['fsGroup'],10001)
                self.assertEqual(pod['volumes'][-1]['secret']['defaultMode']&7,0)
            else: self.assertEqual(pod['containers'][0]['args'],['gate',action])

    def test_initial_handoff(self):
        prepare=runpy.run_path('ops/issue-accounts.py')['prepare']
        people=[dict(username='admin',person='alpha',roles=['ADMIN'],age_recipient='age1'+'a'*58),
                dict(username='reviewer',person='bravo',roles=['REVIEWER'],age_recipient='age1'+'b'*58)]
        roster=dict(mode='TEST',scope_id='acceptance',users=people)
        prepared=prepare(roster)
        self.assertNotEqual(prepared['users'][0]['password'],prepared['users'][1]['password'])
        self.assertNotEqual(prepared,prepare(roster))
        self.assertNotIn('age_recipient',prepared['users'][0])
        people[1]['age_recipient']=people[0]['age_recipient']
        with self.assertRaises(ValueError): prepare(roster)
        people[1]['person']='alpha'
        with self.assertRaises(ValueError): prepare(roster)

    def test_syntax(self):
        for f in ROOT.glob('ops/**/*.py'): ast.parse(f.read_text())


if __name__=='__main__':
    os.chdir(ROOT)
    unittest.main(verbosity=2)
