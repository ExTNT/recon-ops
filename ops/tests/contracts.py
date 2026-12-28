"""Read-only or isolated regression checks for operator entry points."""
import ast
from copy import deepcopy
import csv
import hashlib
import datetime as dt
import filecmp
import fcntl
import shlex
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
import zipfile
import yaml

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'ops'))
import change
import point
import qualify
import release
import rpms
import runtime
import shadow
import signed_record
import handover
import maintenance_status as maintenance


class Operations(unittest.TestCase):
    @unittest.skipUnless(shutil.which('go'), 'development host requires Go')
    def test_local_toolchain_preflight(self):
        # Run from a different working directory to catch validation against the wrong module.
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root/'ops').mkdir()
            shutil.copy2(ROOT/'ops/preflight.sh',root/'ops/preflight.sh')
            (root/'go.mod').write_text('module recon\n\ngo 999.0.0\n')
            env = dict(os.environ, GOTOOLCHAIN='auto', GOPROXY='off')
            check = subprocess.run([root/'ops/preflight.sh'], cwd=ROOT, env=env,
                                   capture_output=True, text=True, timeout=30)
            self.assertEqual(check.returncode,1,check.stderr)
            self.assertIn('development=BLOCKED go_module',check.stdout)
            self.assertIn('production=BLOCKED',check.stdout)

    def test_portal_cannot_fall_back_to_user_cache(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            stated = root/'repository'
            for name in ('ops/verify-portal.sh','ops/release.py','deploy/maven.sha256','deploy/versions.lock'):
                (root/name).parent.mkdir(exist_ok=True)
                shutil.copy2(ROOT/name,root/name)
            output = root/'portal/target/ops.war'
            output.parent.mkdir(parents=True)
            output.write_bytes(b'previous')
            digest, first = (root/'deploy/maven.sha256').read_text().splitlines()[0].split()
            first = first[2:]
            for error in ('missing Maven repository', 'missing ' + first, first + ' expected ' + digest):
                env = dict(os.environ,RECON_MAVEN_REPO=str(stated),MAVEN_ARGS='--version')
                check = subprocess.run(['bash',root/'ops/verify-portal.sh'],cwd=ROOT,env=env,
                                       capture_output=True,text=True,timeout=30)
                self.assertNotEqual(check.returncode,0)
                self.assertIn('BLOCKED '+error,check.stderr)
                self.assertEqual(output.read_bytes(),b'previous')
                self.assertEqual(list(output.parent.iterdir()),[output])
                if not stated.exists():
                    stated.mkdir()
                elif not (stated/first).exists():
                    (stated/first).parent.mkdir(parents=True)
                    (stated/first).write_bytes(b'corrupt')
                else:
                    self.assertEqual((stated/first).read_bytes(),b'corrupt')

    def test_open_limit(self):
        now=dt.datetime(2026,12,27,tzinfo=dt.timezone.utc)
        x=dict(instance='sample',to_version='V2',from_version='V2',
               expires=(now+dt.timedelta(seconds=700,microseconds=999999)).isoformat())
        name='recon_20261226T235500Z'
        epoch=int(now.timestamp())
        point=dict(instance='sample',release='V2',name=name,epoch=epoch-300)
        # Activation cannot outlive the shorter of the approved window and RPO.
        self.assertEqual(change.gate_until(x,'activate',name,point,now),epoch+600)
        self.assertEqual(change.gate_until(x,'drill',name,point|{'epoch':epoch},now),epoch+700)
        # An intact disk can reboot after an extended outage with explicit approval.
        self.assertEqual(change.gate_until(x,'resume','',None,now),epoch+700)
        for action, point_id, latest in [('activate','',None),('resume',name,point),('freeze',name,point),
                                        ('activate','elsewhere',point),('activate',name,None)]:
            with self.assertRaises(ValueError):
                change.gate_until(x,action,point_id,latest,now)
        for wrong in (dict(instance='elsewhere'),dict(release='V3'),dict(epoch=epoch-900),
                      dict(epoch=epoch+1),dict(epoch='123'),dict(epoch=True),dict(name='elsewhere')):
            with self.assertRaises(ValueError):
                change.gate_until(x,'activate',name,point|wrong,now)
        for action in ('activate','resume'):
            with self.assertRaises(ValueError):
                change.gate_until(x|{'expires':now.isoformat()},action,
                                  name if action=='activate' else '', point if action=='activate' else None, now)

    def test_explicit_approvals(self):
        now=dt.datetime.now(dt.timezone.utc)
        a=dict(instance='sample',change='CH01',operator='A',reviewer='B',reason='isolation',
               backup='safe',from_version='V1',to_version='V2',approved=True,actions=['upgrade'],
               starts=(now-dt.timedelta(seconds=60)).isoformat(),expires=(now+dt.timedelta(seconds=60)).isoformat())
        change.validate(a,'sample','upgrade','V2',now)
        for bad in (dict(instance='foreign'),dict(operator='B'),dict(approved=False),dict(actions='upgrade'),
                    dict(to_version='V3'),dict(expires=now.isoformat()),dict(starts='2026-01-01'),
                    dict(operator=' B '),dict(reviewer='b',operator='B'),dict(reason=' '),
                    dict(actions=['upgrade','invalid']),dict(operator=1)):
            with self.assertRaises(ValueError): change.validate(a|bad,'sample','upgrade','V2',now)

    def test_cutover_budget_crosses_midnight_and_late_start_is_denied(self):
        now=dt.datetime.fromisoformat('2026-12-18T22:31:00+08:00')
        budget=dict(business_deadline='2026-12-19T00:30:00+08:00',switch_seconds=900,
                    rollback_seconds=1200,rerun_seconds=900,review_seconds=600,
                    receipt_seconds=600,margin_seconds=300)
        plan=dict(instance='sample',change='CH01',operator='A',reviewer='B',reason='isolation',
                  backup='safe',from_version='V1',to_version='V2',approved=True,actions=['upgrade'],
                  starts='2026-12-18T14:30:00+00:00',expires='2026-12-18T23:30:00+08:00',
                  cutover_budget=budget)
        report=change.window(plan,now)
        self.assertEqual(report['reserve_seconds'],3600)
        self.assertEqual(report['abandon_by_utc'],'2026-12-18T15:30:00+00:00')
        self.assertEqual(report['start_before_utc'],'2026-12-18T15:15:00+00:00')
        self.assertEqual(report['slack_seconds'],2640)
        self.assertTrue(report['fits'])
        self.assertNotIn('operator',report)
        change.validate(plan,'sample','upgrade','V2',now,begin=True)
        earlier=plan|dict(expires='2026-12-18T23:00:00+08:00')
        self.assertEqual(change.window(earlier,now)['slack_seconds'],840)
        late=dt.datetime.fromisoformat('2026-12-18T23:15:00+08:00')
        self.assertFalse(change.window(plan,late)['fits'])
        self.assertFalse(change.window(plan,late-dt.timedelta(microseconds=1))['fits'])
        self.assertTrue(change.window(plan,late-dt.timedelta(seconds=1))['fits'])
        # Once started, intermediate checks retain the hard deadline.
        change.validate(plan,'sample','upgrade','V2',late)
        with self.assertRaises(ValueError): change.validate(plan,'sample','upgrade','V2',late,begin=True)
        for values in [dict(expires='2026-12-18T23:30:01+08:00'),dict(starts='2026-12-18T23:15:00+08:00'),
                       dict(cutover_budget=None),dict(cutover_budget={})]:
            with self.assertRaises(ValueError):
                change.validate(plan|values,'sample','upgrade','V2',now)
        for field,value in [('margin_seconds',True),('review_seconds',-1),('rollback_seconds','10'),
                            ('switch_seconds',0),('receipt_seconds',123.4),('unknown',1),
                            ('rerun_seconds',10**35),('business_deadline','2026-12-19T00:30:00')]:
            with self.subTest(field=field),self.assertRaises(ValueError):
                change.window(plan|dict(cutover_budget=budget|{field:value}),now)
        # Forecast only. Supplying no actual expiry or approval cannot enable a change.
        proposed=dict(starts=plan['starts'],cutover_budget=budget)
        self.assertTrue(change.window(proposed,now)['fits'])
        with self.assertRaises(ValueError):change.validate(proposed,'sample','upgrade','V2',now,begin=True)
        with self.assertRaises(ValueError):change.decode(b'{"review_seconds":NaN}')

    def test_approval_cannot_change_after_journal_open(self):
        with TemporaryDirectory() as tmp:
            approval=Path(tmp)/'approval'
            change.check_journal(approval,b'first')
            with self.assertRaises(ValueError):change.check_journal(approval,b'first',required=True)
            approval.write_bytes(b'first')
            change.check_journal(approval,b'first')
            with self.assertRaises(ValueError):change.check_journal(approval,b'second')
            other=Path(tmp)/'other'
            other.symlink_to(approval)
            with self.assertRaises(ValueError):change.check_journal(other,b'first')

    def test_window_cli_is_read_only(self):
        start=(dt.datetime.now(dt.timezone.utc)+dt.timedelta(days=2)).replace(microsecond=0)
        budget=dict(business_deadline=(start+dt.timedelta(hours=2)).isoformat(),switch_seconds=900,
                    rollback_seconds=1200,rerun_seconds=900,review_seconds=600,
                    receipt_seconds=600,margin_seconds=300)
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'planning.json'
            def run(x):
                payload=json.dumps(x)
                path.write_text(payload)
                env=dict(os.environ,RECON_CHANGE_PLAN=str(path))
                proc=subprocess.run(['make','--no-print-directory','change-window'],cwd=ROOT,text=True,
                                    capture_output=True,env=env)
                self.assertEqual(path.read_text(),payload)
                self.assertEqual(list(Path(tmp).iterdir()),[path])
                self.assertNotIn('private',proc.stdout+proc.stderr)
                return proc
            proposed=dict(starts=start.isoformat(),cutover_budget=budget,reason='private')
            ok=run(proposed)
            self.assertEqual(ok.returncode,0,ok.stderr)
            self.assertEqual(json.loads(ok.stdout)['slack_seconds'],2700)
            bad=run(proposed|dict(expires=(start+dt.timedelta(minutes=61)).isoformat()))
            self.assertNotEqual(bad.returncode,0)
            self.assertFalse(json.loads(bad.stdout)['fits'])
            self.assertNotEqual(run(proposed|dict(starts='private')).returncode,0)

    def test_approval_binding(self):
        with self.assertRaises(ValueError):
            change.decode(b'{"approved":false,"approved":true}')
        x=dict(backup="recon_20261227T091509Z",from_version="1.0.0",to_version="1.0.0")
        change.bind(x, 'activate', '1.0.0', 'isolated')
        change.bind(x, 'restore', '1.0.0', 'isolated', x["backup"])
        with self.assertRaises(ValueError):
            change.bind(x, 'restore', '1.0.0', 'isolated', "recon_20261227T090249Z")
        with self.assertRaises(ValueError):
            change.bind(x, 'activate', '2.0.0', 'isolated')
        with self.assertRaises(ValueError):
            change.bind(x|dict(test_only=True), 'activate', '1.0.0', 'production')
        with self.assertRaises(ValueError):
            change.bind(x|dict(backup='other'), 'activate', '1.0.0', 'isolated')
        updated=x|dict(to_version='1.1.0')
        change.bind(updated, 'upgrade', '1.0.0', 'isolated')
        change.bind(updated, 'upgrade', '1.1.0', 'isolated')
        with self.assertRaises(ValueError):
            change.bind(updated, 'upgrade', '1.0.1', 'isolated')
        with self.assertRaises(ValueError):
            change.bind(updated, 'activate', '1.1.0', 'isolated')

    def test_drill_entry_missing_input(self):
        for target,op in [('drill-restore','restore'),('drill-cutover','cutover')]:
            for params in (dict(RECON_DRILL_APPLY=op),dict(RECON_DRILL_APPLY='y')):
                r=subprocess.run(['make',target],env={'PATH':os.environ['PATH'],**params},
                                 capture_output=True,text=True)
                self.assertNotEqual(r.returncode,0)
                self.assertIn('BLOCKED',r.stderr)
                self.assertIn('RECON_DRILL',r.stderr)

    def test_consecutive_and_missing_calendar(self):
        dates={f'2026-12-{i}':('CLOSED' if i in [19,20] else 'OPEN') for i in range(17,24)}
        d=shadow.days(dates,'2026-12-17',5)
        self.assertEqual([s[-2:] for s in d],['17','18','21','22','23'])
        del dates['2026-12-19']
        with self.assertRaises(SystemExit): shadow.days(dates,'2026-12-17',5)

    def test_shadow_target_and_review(self):
        calendar={'2026-12-18':'OPEN','2026-12-19':'CLOSED','2026-12-20':'11:00'}
        cfg=dict(timezone='Asia/Shanghai',mapping='trade-csv/v1',arrival='18:00',deadline='19:15',calendar=calendar)
        target=cfg|dict(confirmed=True,retention_days=1,owner='production_owner',start='2026-12-21')
        shadow.check_target(cfg,target,'2026-12-18','2026-12-20')
        for wrong in (dict(confirmed=False),dict(retention_days=0),dict(mapping='other'),
                      dict(timezone='UTC'),dict(arrival='17:00'),dict(deadline='12:00'),
                      dict(calendar=calendar|{'2026-12-19':'OPEN'}),
                      dict(calendar={'2026-12-18':'OPEN'})):
            with self.assertRaises(SystemExit):
                shadow.check_target(cfg,target|wrong,'2026-12-18','2026-12-20')
        with self.assertRaises(SystemExit): shadow.check_target(cfg,None,'2026-12-18','2026-12-20')
        for who in ('ABC','abc',' ',' abc','reviewer\n'):
            with self.assertRaises(SystemExit):
                shadow.reviewers('ABC',who)
        shadow.reviewers('ABC','DEF')

    def test_shadow_ledger_structure(self):
        header=(ROOT/'docs/shadow/ledger.csv').read_text().strip()
        values=','.join(['test']*len(header.split(',')))
        self.assertEqual(len(shadow.ledger(header+'\n'+values+'\n')),1)
        for s in (header+',operator\n'+values+',unknown',header+'\n'+values+',extra',header+'\nmissing'):
            with self.assertRaises(SystemExit):shadow.ledger(s)

    def test_shadow_explanation_spans_read_boundary(self):
        with TemporaryDirectory() as tmp:
            note=Path(tmp)/'explanation.md'
            # The first Chinese code point spans the internal read boundary.
            note.write_bytes(b' '*65535+'差异已逐笔核对'.encode())
            sha=release.checksum(note)
            shadow.check_explanation(note,sha)
            with self.assertRaises(SystemExit): shadow.check_explanation(note,'0'*64)
            copy=note.with_name('link')
            copy.symlink_to(note)
            with self.assertRaises(SystemExit): shadow.check_explanation(copy,sha)

    def test_handover_record(self):
        now=dt.datetime(2026,12,27,tzinfo=dt.timezone.utc)
        sample=dict(instance='test',release='1.0.0',operator='OP1',reviewer='OP2',batch_one='8',batch_two=9,
                    backup_point='recon_20261226T120025Z',completed_at='2026-12-26T21:00:00+08:00',
                    boot_review='review',recovery_test='case',failure_test='ticket',issues_register='list',
                    release_sha256='a'*64,inventory_sha256='b'*64,point_sha256='c'*64)
        with self.assertRaises(SystemExit):
            handover.validate({k:v for k,v in sample.items() if not k.endswith('_sha256')},'test','1.0.0',now)
        self.assertEqual(handover.validate(sample,'test','1.0.0',now)[1:3],('8','9'))
        for bad in (dict(batch_two=8),dict(batch_one=0),dict(batch_one='01'),dict(batch_one=2**63),
                    dict(completed_at='2026-12-28T00:00:00Z'),dict(completed_at='2026-12-26T10:00:00'),
                    dict(boot_review=' '),dict(reviewer='op1'),dict(instance='elsewhere'),
                    dict(inventory_sha256=None),dict(point_sha256='a'*63),dict(release_sha256='k'*64),
                    dict(backup_point='unknown'),dict(release='1.0.1')):
            with self.assertRaises(SystemExit):handover.validate(sample|bad,'test','1.0.0',now)

    def test_handover_must_follow_completed_backup(self):
        meta=dict(epoch=40,created=51,release='1.0.0')
        handover.check_point(meta,51.0,'1.0.0')
        for changed in (dict(epoch=True),dict(created=40.5),dict(created=39),dict(created=52),dict(release='old')):
            with self.assertRaises(SystemExit):
                handover.check_point(meta|changed,51.0,'1.0.0')

    def test_signed_handover_rejects_same_name_substitutions(self):
        now=dt.datetime(2026,12,27,tzinfo=dt.timezone.utc)
        point='recon_20261226T120025Z'
        with TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            points=root/'points'
            where=points/point
            where.mkdir(parents=True)
            pkg=root/'CHECKSUMS'
            saved=where/'CHECKSUMS'
            pkg.write_bytes(b"release inventory\n")
            saved.write_bytes(b"backup inventory\n")
            inventory=hashlib.sha256(b"27 TEST handover documents").hexdigest()
            expected=handover.bindings(root,points,point,inventory)
            sample=dict(instance='test',release='1.0.0',operator='OP1',reviewer='OP2',batch_one='8',batch_two=9,
                        backup_point=point,completed_at='2026-12-26T21:00:00+08:00',
                        boot_review='review',recovery_test='case',failure_test='ticket',issues_register='list',
                        **expected)
            private=root/'test.key'
            public=root/'test.pub'
            path=root/'order'
            sig=root/'order.sig'
            path.write_text(json.dumps(sample))
            subprocess.run(['openssl','genpkey','-algorithm','EC','-pkeyopt','ec_paramgen_curve:P-256',
                            '-out',private],check=True,capture_output=True)
            subprocess.run(['openssl','pkey','-in',private,'-pubout','-out',public],check=True,capture_output=True)
            subprocess.run(['openssl','dgst','-sha256','-sign',private,'-out',sig,path],check=True,capture_output=True)
            def validate(digest=inventory):
                return handover.checked(path,public,'test','1.0.0',digest,root,points,now)
            self.assertEqual(validate()[:3],(point,'8','9'))
            self.assertEqual(validate()[-2:],(release.checksum(pkg),release.checksum(saved)))
            for item in (saved,pkg):
                original=item.read_bytes()
                item.write_bytes(original+b"changed\n")
                with self.assertRaisesRegex(SystemExit,"different release, documents or backup"):
                    validate()
                item.unlink()
                other=root/'relocated'
                other.write_bytes(original)
                item.symlink_to(other)
                with self.assertRaisesRegex(SystemExit,'indirect'):
                    validate()
                item.unlink()
                other.replace(item)
            with self.assertRaisesRegex(SystemExit,"different release, documents or backup"):
                validate('0'*64)
            self.assertEqual(validate()[:3],(point,'8','9'))
            path.write_text(json.dumps(sample|{'batch_two':'99'}))
            with self.assertRaisesRegex(SystemExit,'signature'):
                validate()

    def test_detached_approval(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            data=root/'record'
            sig=root/'record.sig'
            data.write_bytes(b'{"purpose":"isolated signature test"}')
            for label in ('review','source'):
                subprocess.run(['openssl','genpkey','-algorithm','EC','-pkeyopt','ec_paramgen_curve:P-256',
                                '-out',root/label],check=True,capture_output=True)
                subprocess.run(['openssl','pkey','-in',root/label,'-pubout','-out',root/(label+'.pub')],
                               check=True,capture_output=True)
            review=root/'review.pub'
            variant=root/'review-alternate.pub'
            variant.write_bytes(review.read_bytes()+b'\n')
            self.assertEqual(signed_record.public_identity(review),signed_record.public_identity(variant))
            subprocess.run(['openssl','dgst','-sha256','-sign',root/'review','-out',sig,data],
                           check=True,capture_output=True)
            self.assertEqual(signed_record.verified_bytes(data,sig,review),data.read_bytes())
            with self.assertRaises(SystemExit):signed_record.verified_bytes(data,sig,root/'source.pub')
            data.write_text('{}')
            with self.assertRaises(SystemExit):signed_record.verified_bytes(data,sig,review)
            with self.assertRaises(SystemExit):signed_record.record(b'{"key":1,"key":2}')
            with self.assertRaises(SystemExit):signed_record.record(b'{"key":NaN}')
            link=root/'link'
            link.symlink_to(data)
            with self.assertRaises(SystemExit):signed_record.checked_file(link,1000)

    def test_rebuild_sources(self):
        a=release.source_manifest(ROOT)
        self.assertIn('  db/activation.sql\n',a)
        self.assertIn('  db/report-bindings.sql\n',a)
        self.assertIn('  deploy/backup/sequences.sql\n',a)
        self.assertIn('  db/shadow.sql\n',a)
        self.assertIn('  portal/src/main/webapp/assets/portal.js\n',a)
        self.assertIn('  vendor/modules.txt\n',a)
        self.assertNotIn('  .local/',a)
        self.assertNotIn('  portal/target/',a)
        self.assertNotIn('__pycache__',a)
        with TemporaryDirectory() as tmp:
            manifest=Path(tmp)/'SOURCE.sha256'
            manifest.write_text(a)
            release.check_sources(ROOT,manifest)
            manifest.write_text(a[:-9])
            with self.assertRaises(SystemExit):release.check_sources(ROOT,manifest)

    def test_restart_and_recovery_checks_use_complete_binding_query(self):
        sql=(ROOT/'db/report-bindings.sql').read_text()
        for column in ('scope_id','business_date','revision','attempt_id','snapshot_id','build',
                       'rule_version','digest_a','digest_b','artifact','digest','content_digest',
                       'summary','controls_valid'):
            self.assertIn("'"+column+"'",sql)
        for script in ('recover-boot.sh','restore-isolated.sh'):
            src=(ROOT/'ops'/script).read_text()
            self.assertIn('set -euo pipefail',src)
            self.assertIn('db/report-bindings.sql',src)
            self.assertIn('deploy/backup/sequences.sql',src)
            self.assertIn('point.py" bindings',src)

    def test_portal_staging(self):
        with TemporaryDirectory() as home:
            dest=Path(home)/'web'
            old=os.umask(0o077)
            try:
                release.stage_portal(ROOT,dest)
            finally:
                os.umask(old)
            for path in ('contracts/operations.json','portal/pom.xml','portal/src/main/webapp/index.jsp',
                         'portal/src/test/java/cn/recon/GatewayTest.java'):
                self.assertEqual((dest/path).read_bytes(),(ROOT/path).read_bytes())
                self.assertEqual((dest/path).stat().st_mode&0o777,0o640)
            self.assertFalse((dest/'portal/target').exists())
            self.assertEqual((dest/'portal/src/main').stat().st_mode&0o777,0o750)
            link=dest/'portal/src/main/webapp/linked'
            link.symlink_to(dest/'portal/pom.xml')
            with self.assertRaises(SystemExit):
                release.stage_portal(dest,Path(home)/'bad')

    def test_embedded_sources_and_dependencies(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            def index(name,paths):
                data={p:hashlib.sha256(p.encode()).hexdigest() for p in paths}
                (root/name).write_text(''.join(f'{v}  ./{k}\n' for k,v in data.items()))
                return data
            inputs=index('SHA256SUMS',['k3s','images.json','install.sh','rpms/a.rpm','deb/pg.deb'])
            source=index('SOURCE.sha256',['go.mod','ops/install.sh','db/migrations/001_first.sql',
                                         'contracts/t.csv','configs/schema/test','Makefile','ops.mk','portal.mk',
                                         'deploy/images/DBfile','tests/e2e/portal.py','portal/pom.xml'])
            files=inputs|source|{'pom.xml':source['portal/pom.xml'],'tests/bench/results.ndjson':'0'*64}
            del files['portal/pom.xml'],files['go.mod']
            release.embedded_inputs(root,files)
            for name in files:
                if name.endswith('.ndjson'):continue
                with self.subTest(name=name),self.assertRaisesRegex(SystemExit,'expected'):
                    release.embedded_inputs(root,files|{name:'0'*64})
            for name in ('ops/extra.sh','deploy/k3s/a.yaml','tests/extra.py','rpms/local.rpm','deb/a.deb'):
                with self.subTest(name=name),self.assertRaises(SystemExit):
                    release.embedded_inputs(root,files|{name:'0'*64})
            for name in ('ops/install.sh','k3s','db/migrations/001_first.sql','Makefile','pom.xml','tests/e2e/portal.py'):
                with self.subTest(name=name),self.assertRaisesRegex(SystemExit,'expected'):
                    release.embedded_inputs(root,{k:v for k,v in files.items() if k!=name})

    def test_materials_must_describe_what_is_delivered(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'deploy').mkdir()
            jar='WEB-INF/lib/dependency.jar'
            with zipfile.ZipFile(root/'ops.war','w') as archive:
                archive.writestr(jar,b'library')
            (root/'images.json').write_text('{"db":"db-pinned"}')
            (root/'SHA256SUMS').write_text('offline\n')
            (root/'go-modules.txt').write_text('build\n')
            manifest=root/'deploy/maven.sha256'
            manifest.write_text('locked\n')
            pins=dict(base_images={'db':'db-pinned'},maven_manifest_sha256=release.checksum(manifest))
            sbom=dict(bases=dict(pins['base_images']),tools=deepcopy(pins),maven=['locked'],
                      offline_inputs=['offline'],go=['build'],java_archives={jar:hashlib.sha256(b'library').hexdigest()})
            release.check_materials(root,sbom,pins)
            for name in sbom:
                with self.subTest(field=name),self.assertRaises(SystemExit):
                    release.check_materials(root,sbom|{name:None},pins)
            manifest.write_text('changed\n')
            with self.assertRaisesRegex(SystemExit,'expected'):
                release.check_materials(root,sbom|dict(maven=['changed']),pins)

    def test_sbom_inputs(self):
        with TemporaryDirectory() as tmp:
            base=Path(tmp)
            for name in ('recon','recon-load','ops.war','SOURCE.sha256'):
                (base/name).write_text(name)
            tags={'test':'sha256:'+'a'*64}
            contents=dict(version='1.2.3',images=tags,artifacts={key:release.checksum(base/key)
                            for key in ('recon','recon-load','ops.war')},
                          source_manifest_sha256=release.checksum(base/'SOURCE.sha256'))
            release.check_artifacts(base,contents,'1.2.3',tags)
            for bad in (dict(version='1.2.4'),dict(images={}),dict(artifacts={}),
                        dict(source_manifest_sha256='0'*64)):
                with self.assertRaises(SystemExit):release.check_artifacts(base,contents|bad,'1.2.3',tags)
            (base/'ops.war').write_text('changed')
            with self.assertRaises(SystemExit):release.check_artifacts(base,contents,'1.2.3',tags)

    def test_input_validation(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            f=root/'source'
            f.write_text('sealed')
            c=root/'SHA256SUMS'
            c.write_text(release.checksum(f)+'  ./source\n')
            self.assertIn('source',release.inventory(root,c.name))
            f.rename(root/'lost')
            missing="missing source expected "+release.checksum(root/'lost')
            with self.assertRaisesRegex(SystemExit,missing): release.inventory(root,c.name)
            (root/'lost').rename(f)
            (root/'bad').symlink_to(f)
            with self.assertRaises(SystemExit): release.inventory(root,c.name)
            (root/'bad').unlink()
            c.write_text(release.checksum(f)+'  ../source\n')
            with self.assertRaises(SystemExit): release.inventory(root,c.name)

    def test_pinned_material(self):
        with TemporaryDirectory() as tmp:
            base=Path(tmp)
            (base/'SHA256SUMS').write_text("a")
            (base/'images.json').write_text("b")
            pins=dict(input_manifest_sha256=release.checksum(base/'SHA256SUMS'),
                      image_manifest_sha256=release.checksum(base/'images.json'))
            release.check_pins(base,pins)
            for name in ['SHA256SUMS', 'images.json']:
                f=base/name
                data=f.read_bytes()
                f.write_text("replacement")
                with self.assertRaisesRegex(SystemExit,'expected'):
                    release.check_pins(base,pins)
                f.write_bytes(data)

    def test_rpm_signer_is_bound_to_package(self):
        for package, signer in [('nginx-core',rpms.FEDORA), ('pgbackrest',rpms.VENDOR['pgbackrest'][1]),
                                ('k3s-selinux',rpms.VENDOR['k3s-selinux'][1])]:
            signature=f"Header OpenPGP V4 RSA/SHA256 signature, key fingerprint: {signer}: OK"
            rpms.check_signature(package,signature)
            for bad in [signature.replace("OK","NOKEY"),'Payload SHA256 digest: OK',
                        signature.replace(signer,"1"*40),signature+'\n'+signature]:
                with self.assertRaises(SystemExit):
                    rpms.check_signature(package,bad)

    def test_drain_checks_jobs_even_without_pods(self):
        def obj(kind,name,num,**spec):
            return dict(kind=kind,metadata=dict(name=name,namespace='recon',generation=8,
                        uid=f'10020030-1234-1234-1234-{num:012d}'),spec=spec)
        scan=obj('CronJob','scan',1,suspend=True)
        worker=obj('Deployment','worker',2,replicas=0)
        dispatch=obj('Deployment','dispatch',3,replicas=0)
        for d in (worker,dispatch):
            d['status']={'observedGeneration':8}
        def read(*extra,base=(scan,worker,dispatch),valid=True):
            document=dict(kind='List',items=list(base)+list(extra))
            done=subprocess.run([sys.executable,'-IB','ops/workloads.py'],text=True,
                                input=json.dumps(document),capture_output=True)
            self.assertNotIn('private',done.stdout+done.stderr)
            if not valid:
                self.assertNotEqual(done.returncode,0)
                self.assertFalse(done.stdout)
                return
            self.assertEqual(done.returncode,0,done.stderr)
            state,raw=done.stdout.split(' ',1)
            summary=json.loads(raw)
            self.assertEqual(summary['pending'],state=='WAIT')
            self.assertIn(state,('WAIT','READY'))
            return summary
        self.assertFalse(read()['pending'])
        job=obj('Job','scan-123',4,ignored='private')
        for status in ({},{'active':0},{'failed':1},{'succeeded':1},
                       {'conditions':[{'type':'FailureTarget','status':'True'}]},
                       {'conditions':[{'type':'SuccessCriteriaMet','status':'True'}]},
                       {'conditions':[{'type':'Complete','status':'False'}]},
                       {'conditions':[{'type':'Complete','status':'True'}],'terminating':1}):
            job['status']=status
            self.assertTrue(read(job)['pending'])
        for terminal in ('Complete','Failed'):
            job['status']={'conditions':[{'type':terminal,'status':'True','message':'private'}]}
            result=read(job)
            self.assertFalse(result['pending'])
            self.assertEqual(result['jobs'][job['metadata']['uid']],terminal)
        pod=obj('Pod','scan-123-abc',5)
        pod['metadata']['labels']={'app':'scan'}
        pod['status']={'phase':'Pending'}
        self.assertTrue(read(job,pod)['pending'])
        pod['status']['phase']='Succeeded'
        self.assertFalse(read(job,pod)['pending'])
        self.assertTrue(read(scan | dict(status={'active':[{}]}),base=(worker,dispatch))['pending'])
        self.assertTrue(read(worker | dict(status={'observedGeneration':7}),base=(scan,dispatch))['pending'])
        read(base=(),valid=False)
        read(scan,valid=False)
        read(base=(scan,worker),valid=False)
        read(base=(scan|dict(spec={'suspend':False}),worker,dispatch),valid=False)
        read(job|dict(status={'active':'private'}),valid=False)
        read(job|dict(metadata={'uid':'private'}),valid=False)
        read(job|dict(status={'conditions':[{'type':'Failed','status':'True'},
                                             {'type':'Complete','status':'True'}]}),valid=False)

    def test_runtime_inventory_includes_drain_resources(self):
        resources = set(runtime.INVENTORY_RESOURCES)
        self.assertEqual(len(resources), len(runtime.INVENTORY_RESOURCES))
        self.assertEqual(resources, {"cronjobs","jobs","deployments","pods","statefulsets","configmaps",
                                     "services","networkpolicies","pvc","pv","serviceaccounts"})
        self.assertNotIn("secrets", resources)
        for state in ("frozen", "prepared"):
            for status in ({}, {"failed":1}, {"terminating":1, "conditions":[{"type":"Failed","status":"True"}]}):
                with self.subTest(state=state, status=status), self.assertRaisesRegex(SystemExit, "unfinished Jobs"):
                    runtime.running_work([{"kind":"Job","status":status}], state)
            for result in ("Complete","Failed"):
                done={"kind":"Job","status":{"conditions":[{"type":result,"status":"True"}]}}
                self.assertEqual(runtime.running_work([done],state),([],[]))
                pod={"kind":"Pod","metadata":{"ownerReferences":[{"kind":"Job"}]}}
                with self.assertRaisesRegex(SystemExit, "unfinished Job Pods"):
                    runtime.running_work([done,pod],state)

    def test_resolved_runtime(self):
        for profile in ('compact','standard'):
            raw=subprocess.check_output([sys.executable,'ops/render.py',profile,'node01','test_day','1.2.3'])
            expected=list(yaml.safe_load_all(raw))
            actual=deepcopy(expected)
            pins={}
            for item in list(actual):
                kind,name=runtime.identity(item)
                spec=item.get("spec",{})
                if kind=='Job':
                    item['status']={'conditions':[{'type':'Complete','status':'True'}]}
                if kind in ('PersistentVolume','PersistentVolumeClaim'):
                    item['status']={'phase':'Bound'}
                    if kind=='PersistentVolumeClaim':
                        item['metadata']['uid']='volume-'+name
                    else:
                        spec['claimRef']['uid']='volume-'+spec['claimRef']['name']
                if kind=='Service':
                    spec.setdefault('clusterIP','10.43.0.5')
                    spec['type']='ClusterIP'
                    for port in spec['ports']:
                        port['targetPort']=port['port']
                if kind not in runtime.CONTROLLERS: continue
                container=runtime.template(item)['containers'][0]
                tag=container['image']
                pins[tag]='sha256:'+hashlib.sha256(tag.encode()).hexdigest()
                if not spec.get("replicas"): continue
                status=dict(imageID=pins[tag],image=tag+'-alias',name=name,ready=True)
                actual.append(dict(kind="Pod",metadata=dict(name=name,labels=dict(app=name)),
                                spec=deepcopy(runtime.template(item)),status=dict(phase="Running",containerStatuses=[status])))
            conf=(ROOT/'deploy/nginx/recon.conf').read_text().replace('@IP@','10.43.0.5').replace('@TLS@','/etc/recon').replace('@STATE@','/var/lib/recon/nginx')
            def verify(data=actual,phase="frozen",nginx=conf):
                return runtime.verify(expected,data,pins,phase,nginx,'10.43.0.5')
            self.assertEqual(verify(),6 if profile=='compact' else 8)
            self.assertGreater(verify(phase="observe"),0)
            unfinished=deepcopy(actual)
            next(d for d in unfinished if d['kind']=='Job')['status']={'active':0,'failed':1}
            with self.assertRaises(SystemExit):
                verify(unfinished)
            scan=next(d for d in actual if d['kind']=='CronJob')
            run=dict(kind='Job',metadata=dict(name='scan-222'),spec=deepcopy(scan['spec']['jobTemplate']['spec']))
            with self.assertRaises(SystemExit):
                verify(actual+[run])
            self.assertEqual(verify(actual+[run],phase='observe'),verify())
            run['spec']['template']['spec']['containers'][0]['image']+='-stale'
            with self.assertRaises(SystemExit):
                verify(actual+[run],phase='observe')
            with self.assertRaises(SystemExit):verify(phase="active")
            with self.assertRaises(SystemExit):verify(nginx=conf.replace('10.43.0.5','10.43.0.6'))
            for kind,name in [('Deployment','worker'),('Deployment','portal'),('CronJob','scan'),('StatefulSet','db')]:
                broken=deepcopy(actual)
                ctrl=next(d for d in broken if runtime.identity(d)==(kind,name))
                runtime.template(ctrl)['containers'][0]['image']+='-wrong'
                with self.assertRaises(SystemExit):verify(broken)
            for kind,name,damage in [
                ("CronJob","scan",lambda d:d['spec']['jobTemplate']['spec'].update(activeDeadlineSeconds=9000)),
                ("CronJob","scan",lambda d:d['spec']['jobTemplate']['spec'].update(backoffLimit=9)),
                ("CronJob","scan",lambda d:d['spec'].update(failedJobsHistoryLimit=0)),
                ("NetworkPolicy","to-api",lambda d:d['spec'].update(egress=[{}])),
                ("PersistentVolume","recon-backup",lambda d:d['spec']['local'].update(path='/tmp')),
                ("PersistentVolume","recon-work",lambda d:d['spec'].update(persistentVolumeReclaimPolicy="Delete")),
                ("PersistentVolumeClaim","reports",lambda d:d["status"].update(phase='Pending')),
                ("PersistentVolumeClaim","archive",lambda d:d["metadata"].update(uid='recreated')),
                ("ServiceAccount","recon",lambda d:d.update(automountServiceAccountToken=True)),
                ("Deployment","api",lambda d:runtime.template(d)['containers'][0]['volumeMounts'][-1].update(readOnly=False)),
                ("Deployment","portal",lambda d:runtime.template(d)['containers'][0]['livenessProbe'].update(periodSeconds=99)),
                ("Deployment","worker",lambda d:runtime.template(d)['containers'][0]['resources'].clear()),
                ("Deployment","worker",lambda d:runtime.template(d)['volumes'].clear()),
                ("Deployment","dispatch",lambda d:runtime.template(d).update(hostNetwork=True))
            ]:
                broken=deepcopy(actual)
                obj=next(d for d in broken if runtime.identity(d)==(kind,name))
                damage(obj)
                with self.subTest(kind=kind,name=name), self.assertRaises(SystemExit):
                    verify(broken)
            defaults=deepcopy(actual)
            ctrl=next(d for d in defaults if runtime.identity(d)==("Deployment","api"))
            c=runtime.template(ctrl)['containers'][0]
            c['livenessProbe'].setdefault('timeoutSeconds',1)
            c['volumeMounts'][1].pop('readOnly',None)
            self.assertEqual(verify(defaults),verify())
            broken=deepcopy(actual)
            next(d for d in broken if d['kind']=='Pod')['status']['containerStatuses'][0]['imageID']='sha256:'+'0'*64
            with self.assertRaises(SystemExit):verify(broken)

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

    def test_anonymous_portal_readiness(self):
        import portal_check
        cookie="RECONSESSION="+"1"*32+"; Secure; HttpOnly; Path=/ops/; SameSite=Strict"
        headers={"Set-Cookie":cookie,"X-CSRF-Token":"2"*64,"Cache-Control":"no-store"}
        self.assertEqual(portal_check.anonymous_session(204,headers,b""),cookie.split(';')[0])
        for bad in ('HttpOnly','Secure','SameSite=Strict','Path=/ops/','RECONSESSION='):
            with self.assertRaises(ValueError):
                portal_check.anonymous_session(204,headers|{"Set-Cookie":cookie.replace(bad,'')},b"")
        for key in headers:
            with self.assertRaises(ValueError):
                portal_check.anonymous_session(204,headers|{key:''},b"")
        with self.assertRaises(ValueError):
            portal_check.anonymous_session(200,headers,b"")
        with self.assertRaises(ValueError):
            portal_check.anonymous_session(204,headers,b"nonempty")
        base=dict(code="SESSION_REQUIRED",request_id="request_id_1")
        deny={"Cache-Control":"no-store","X-Request-ID":base["request_id"]}
        portal_check.anonymous_denied(401,deny,json.dumps(base).encode())
        for bad in (base|{"token":"no"},base|{"code":"OTHER"},base|{"request_id":"unknown"}):
            with self.assertRaises(ValueError):
                portal_check.anonymous_denied(401,deny,json.dumps(bad).encode())
        with self.assertRaises(ValueError):
            portal_check.anonymous_denied(200,deny,json.dumps(base).encode())
        with self.assertRaises(ValueError):
            portal_check.anonymous_denied(401,deny|{"Set-Cookie":cookie},json.dumps(base).encode())

    def test_warm_portal_and_asset_validation(self):
        import portal_check
        from xml.etree import ElementTree
        app=ROOT/"portal/src/main/webapp"
        doc=ElementTree.parse(app/"WEB-INF/web.xml")
        jsp=doc.find(".//{*}servlet[{*}jsp-file='/index.jsp']")
        self.assertIsNotNone(jsp)
        self.assertGreaterEqual(int(jsp.findtext("{*}load-on-startup")),0)
        assets=sorted(p.name for p in (app/"assets").iterdir() if p.is_file())
        self.assertEqual(assets, sorted(portal_check.ASSETS))
        with TemporaryDirectory() as tmp:
            import zipfile
            archive=Path(tmp)/"assets.war"
            with zipfile.ZipFile(archive, "w") as z:
                for name in assets:
                    z.write(app/"assets"/name,"assets/"+name)
            with zipfile.ZipFile(archive) as z:
                for name in assets:
                    raw=(app/"assets"/name).read_bytes()
                    portal_check.check_asset(z,name,raw)
                    with self.assertRaises(ValueError):
                        portal_check.check_asset(z,name,raw+b" ")
                with self.assertRaises(ValueError):
                    portal_check.check_asset(z,"../index.jsp",b"")
        with self.assertRaises(ValueError):
            portal_check.check_home((app/"index.jsp").read_bytes())

    def test_backup_release_switch(self):
        # Use real flock and the ExecStart arguments, substituting only test
        # filesystem paths. The command must resolve current after unlock.
        unit=(ROOT/'deploy/systemd/recon-backup.service').read_text().splitlines()
        start,=(line.partition('=')[2] for line in unit if line.startswith('ExecStart='))
        with TemporaryDirectory() as home:
            root=Path(home)
            for label,cmd in (('before','false'),('after','true')):
                directory=root/label/'ops'
                directory.mkdir(parents=True)
                (directory/'backup.sh').symlink_to('/usr/bin/'+cmd)
            (root/'current').symlink_to('before')
            (root/'next').symlink_to('after')
            lock=root/'ops.lock'
            args=shlex.split(start.replace('/run/recon-ops.lock',str(lock)).replace('/srv/recon/',home+'/'))
            self.assertEqual(args[-1],'--scheduled')
            self.assertEqual(int(args[args.index('--timeout')+1]),600)
            with lock.open('w') as stream:
                fcntl.flock(stream,fcntl.LOCK_EX)
                with subprocess.Popen(args) as task:
                    try:
                        with self.assertRaises(subprocess.TimeoutExpired): task.wait(timeout=0.2)
                        os.replace(root/'next',root/'current')
                    finally:
                        fcntl.flock(stream,fcntl.LOCK_UN)
                    self.assertEqual(task.wait(timeout=5),0)

    def test_evidence_approval(self):
        x=dict(instance='new-node',backup='recon_20261227T101510Z',from_version='1.2.3',
               to_version='1.2.3',operator='operatorA',reviewer='reviewerB',
               change='CASE_01',scope_id='TEST01',hold_id='CASE_01',actions=['hold-evidence'])
        for action,update in [('hold-evidence',{}),('release-evidence',dict(change='LIFT_1',actions=['release-evidence']))]:
            approved=x|update
            change.bind(approved,action,'1.2.3','production')
            for bad in (dict(hold_id='CASE_02' if not update else 'LIFT_1'),dict(scope_id="unsafe'"),
                        dict(hold_id=''),dict(operator='operator name'),dict(reviewer='OperatorA'),dict(actions=[action,'activate']),dict(change='../change')):
                with self.subTest(action=action,params=bad), self.assertRaises((ValueError,SystemExit)):
                    change.bind(approved|bad,action,'1.2.3','production')
        result=subprocess.run([ROOT/'ops/evidence-hold.sh'],capture_output=True)
        self.assertEqual(result.returncode,3)
        self.assertIn(b'BLOCKED',result.stderr)

    def test_signed_replacement_review(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            record=root/'REBUILD.json'
            review=root/'REBUILD.json.review'
            key,pub=root/'private',root/'public'
            subprocess.run(['openssl','genpkey','-algorithm','EC','-pkeyopt','ec_paramgen_curve:P-256','-out',key],check=True)
            subprocess.run(['openssl','pkey','-in',key,'-pubout','-out',pub],check=True)
            review.write_bytes(b'isolated transfer fixture')
            metadata=dict(delivery_review_sha256=hashlib.sha256(review.read_bytes()).hexdigest())
            record.write_text(json.dumps(metadata))
            subprocess.run(['openssl','dgst','-sha256','-sign',key,'-out',str(record)+'.sig',record],check=True)
            self.assertEqual(change.reviewed_transfer(record,'rebuild',pub),metadata)
            bound=change.reviewed_transfer(record,'hold-evidence',pub)
            self.assertEqual(bound['_verified_sha256'],hashlib.sha256(record.read_bytes()).hexdigest())
            review.write_bytes(b'different attachment')
            with self.assertRaisesRegex(ValueError,'wrong review'):
                change.reviewed_transfer(record,'rebuild',pub)
            record.write_text(json.dumps(metadata)+' ')
            with self.assertRaisesRegex(SystemExit,'signature'):
                change.reviewed_transfer(record,'prepare-rebuild',pub)
            with self.assertRaisesRegex(SystemExit,'signature'):
                change.reviewed_transfer(record,'release-evidence',pub)

    def test_signed_download_review(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            record,review=root/'CHECK_23.json',root/'CHECK_23.json.review'
            key,pub=root/'private',root/'public'
            subprocess.run(['openssl','genpkey','-algorithm','EC','-pkeyopt','ec_paramgen_curve:P-256','-out',key],check=True)
            subprocess.run(['openssl','pkey','-in',key,'-pubout','-out',pub],check=True)
            review.write_bytes(b'independently checked TEST delivery')
            now=dt.datetime.now(dt.timezone.utc)
            action='review-download'
            approved=dict(instance='test-node',actions=[action],operator='opA',reviewer='reviewerB',
                          approved=True,backup='recon_20261227T101510Z',from_version='1.0.0',to_version='1.0.0',
                          starts=(now-dt.timedelta(minutes=5)).isoformat(),expires=(now+dt.timedelta(minutes=5)).isoformat(),
                          reason='TEST confirmation',report_id=6,delivery_id=12,start_event_id=35,recipient='receiverA',
                          change=record.stem,scope_id='TEST01',report_digest='a'*64,outcome='IN_PROGRESS',
                          decision='NO_COMPLETE_COPY',evidence_sha256=hashlib.sha256(review.read_bytes()).hexdigest())
            record.write_text(json.dumps(approved))
            subprocess.run(['openssl','dgst','-sha256','-sign',key,'-out',str(record)+'.sig',record],check=True)
            bound=change.reviewed_transfer(record,action,pub)
            self.assertEqual(bound['_verified_sha256'],hashlib.sha256(record.read_bytes()).hexdigest())
            change.validate(bound,'test-node',action,'1.0.0',now)
            change.bind(bound,action,'1.0.0','isolated')
            for bad in (dict(start_event_id=True),dict(start_event_id=0),dict(delivery_id=2**63),
                        dict(report_id="6"),dict(actions=[action,'activate']),dict(reviewer='OPA'),
                        dict(operator=''),dict(decision='ACKED'),dict(outcome='COMPLETE'),
                        dict(report_digest='a'*63),dict(recipient='-recipient'),dict(scope_id=None),
                        dict(_verified_sha256=None),dict(change='../change'),dict(test_only=True)):
                with self.subTest(params=bad),self.assertRaises((SystemExit,ValueError)):
                    change.bind(bound|bad,action,'1.0.0','production')
            with self.assertRaisesRegex(ValueError,'change window'):
                change.validate(bound,'test-node',action,'1.0.0',now+dt.timedelta(minutes=5))
            review.write_bytes(b'swapped review record')
            with self.assertRaisesRegex(ValueError,'wrong download'):
                change.reviewed_transfer(record,action,pub)
            record.write_text(json.dumps(approved|dict(outcome='UNKNOWN')))
            with self.assertRaisesRegex(SystemExit,'signature'):
                change.reviewed_transfer(record,action,pub)
        result=subprocess.run([ROOT/'ops/review-download.sh'],capture_output=True)
        self.assertEqual(result.returncode,3)
        self.assertIn(b'BLOCKED',result.stderr)

    def test_rebuild_change(self):
        x=dict(instance='new-node', backup='recon_20261227T101510Z', from_version='1.2.3',
               to_version='1.2.3', actions=['prepare-rebuild'], source_instance='old-node',
               old_writer_fenced=True,test_only=True)
        change.bind(x,'prepare-rebuild','1.2.3','isolated',x['backup'])
        for update in (dict(old_writer_fenced=1),dict(source_instance=x['instance']),
                       dict(actions=['prepare-rebuild','activate'])):
            with self.assertRaises(ValueError):
                change.bind(x|update,'prepare-rebuild','1.2.3','isolated',x['backup'])
        with self.assertRaises(ValueError):
            change.bind(x,'prepare-rebuild','1.2.3','isolated','recon_20261227T101511Z')
        binding=x|dict(actions=['rebuild'],source_point='recon_20261226T101510Z',
                       transfer_sha256='f'*64,post_point_reconciled=True,delivery_review_sha256='b'*64)
        change.bind(binding,'rebuild','1.2.3','isolated')
        for update in (dict(post_point_reconciled=False),dict(delivery_review_sha256=''),
                       dict(source_point='latest'),dict(transfer_sha256='../'),
                       dict(old_writer_fenced=False),dict(actions=['activate','rebuild'])):
            with self.assertRaises(ValueError):
                change.bind(binding|update,'rebuild','1.2.3','isolated')
        with self.assertRaises(ValueError):
            change.bind(binding,'rebuild','1.2.3','production')

    def test_change_backup_release(self):
        change_record=dict(instance='test',backup='recon_20261227T101510Z',from_version='1.2.3')
        point_record=dict(instance='test',name=change_record['backup'],release='1.2.3')
        change.check_point(change_record,point_record)
        for update in (dict(instance='other'),dict(name='other'),dict(release='1.2.4')):
            with self.assertRaises(ValueError): change.check_point(change_record,point_record|update)

    def test_private_restore_settings(self):
        root=Path('/srv/recon-drill/restore_20261227/isolated')
        config=point.restore_config(root)
        for line in ('spool-path='+str(root/'spool'),'lock-path='+str(root/'tmp'),'pg1-path='+str(root/'data'),
                     'pg1-socket-path='+str(root),'repo1-path=/mnt/recon-backup/pg','log-level-file=off'):
            self.assertEqual(config.splitlines().count(line),1)
        for old in ('/tmp/pgbackrest','/srv/recon/pgdata','/var/run/postgresql'):
            self.assertNotIn(old,config)
        for bad in ('../db','/root/../db','/srv/foo\\nprocess-max=4','/','/tmp/-bad$'):
            with self.assertRaises(SystemExit): point.restore_config(Path(bad))

    def test_point_upload_selection(self):
        sha='1'*64
        version='TEST01/2026-12-18/A/1/'
        ok=[version+'manifest.json',version+'trades001.csv','conflict-'+sha]
        rows=['uploads|'+key+'|'+sha for key in ok]
        self.assertEqual(list(point.upload_list(['archive|a|'+sha,*rows,'point|0|A'])),['.recon-instance',*ok])
        for wrong in ('../uploads/anything','/etc/passwd','-OPTION','conflict-'+'2'*64,version+'.part',
                      version+'*.csv',version+'x/y.csv',version+'../data.csv',version+'x.csv\nq.csv'):
            with self.assertRaises(SystemExit):
                list(point.upload_list(['uploads|'+wrong+'|'+sha]))
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            data=root/'payload'
            data.write_bytes(b'shared')
            dest=root/'uploads'/ok[1]
            dest.parent.mkdir(parents=True)
            real=release.checksum(data)
            dest.symlink_to(data)
            with self.assertRaises(SystemExit):
                point.verify_refs(root,['uploads|'+ok[1]+'|'+real])

    def test_backup_parents(self):
        ref=dict(error=False,label='diff',archive={'start':'A','stop':'B'},reference=['full'])
        info=[dict(status=dict(code=0),name='recon',backup=[ref])]
        with self.assertRaises(SystemExit): point.latest(info)
        info[0]['backup'].insert(0,dict(error=False,label='full'))
        self.assertEqual(point.latest(info)['label'],'diff')

    def test_benchmark_controls(self):
        # Independently accumulate the synthetic input once. The checker uses
        # a closed form, not these totals or the application report writer.
        with TemporaryDirectory() as directory:
            path=Path(directory)/'control-totals.csv'
            for mode in ('all','mixed','skew'):
                count=10000
                amounts=[0]*4
                qty={}
                for n in range(1,count+1):
                    key=n%10000 if mode!='skew' or n%1000==0 else 1
                    p=10000+n%1000
                    diff=mode=='all' or n%100==0
                    q=qty.setdefault(key,[0]*4)
                    for col,val in enumerate((p,p+int(diff),p if diff else 0,p+1 if diff else 0)):
                        amounts[col]+=val
                        if val: q[col]+=100
                rows=[['kind','key','unit','a','b','diff_a','diff_b','delta'],
                      ['AMOUNT','CNY','MINOR',*amounts,amounts[0]-amounts[1]]]
                rows.extend(['QUANTITY',f'{k:06}','UNIT',*v,0] for k,v in sorted(qty.items()))
                def save():
                    with path.open('w') as f:
                        csv.writer(f).writerows(rows)
                save()
                self.assertEqual(qualify.verify_controls(path,count,mode),len(qty))
                rows[-1][3]+=1
                save()
                with self.assertRaises(SystemExit):qualify.verify_controls(path,count,mode)
                rows.pop()
                save()
                with self.assertRaises(SystemExit):qualify.verify_controls(path,count,mode)
                rows[1][3]+=1
                save()
                with self.assertRaises(SystemExit):qualify.verify_controls(path,count,mode)

    def test_capacity(self):
        def run(rate):
            return subprocess.run(['ops/capacity.sh','100','2','10','10','10','10','20','101',rate,'10'],
                                  capture_output=True,text=True)
        self.assertEqual(run('10').returncode,1)
        raw=json.loads(run('20').stdout)
        self.assertEqual((raw['required_local_bytes'],raw['catch_up_seconds']),(300,11))
        ok=dict(rows_per_source=1500000,mode='all',different=1500000,matched=0,conserved=True,
                rss_bytes=1,worker_seconds=600,end_to_end_seconds=900,rows_per_second=5000,
                work_bytes_peak=1,wal_bytes=1,system_vm_deltas={'oom_kill':0},max_swap_streak_seconds=0,
                slowest_app_statement={'calls':1,'max_ms':1})
        qualify.check_result(ok)
        with self.assertRaisesRegex(SystemExit,"^FAIL sustained swapping"): qualify.check_result(ok|dict(max_swap_streak_seconds=30))
        for wrong in (dict(rows_per_second=4999),dict(worker_seconds=601),dict(conserved=False),dict(end_to_end_seconds=901),
                      dict(wal_bytes=0),dict(work_bytes_peak=0),dict(system_vm_deltas={'oom_kill':1}),
                      dict(max_swap_streak_seconds=30),dict(max_swap_streak_seconds=-1)):
            with self.assertRaises(SystemExit):qualify.check_result(ok|wrong)

        overload=ok|dict(rows_per_source=2000000,different=20000,matched=1980000,mode='mixed',rows_per_second=4000000/600)
        with self.assertRaises(SystemExit):qualify.check_result(overload)
        qualify.check_result(overload|dict(rejected_disk_budget_exit=3))

    def test_counter_replay(self):
        import qualification_review as review
        # A crossing between WAL segments plus a swap streak and a quiet interval.
        initial={'oom_kill':0,'pswpin':100,'pswpout':100}
        current=dict(initial,pswpin=103)
        final=dict(current,pswpout=101)
        start=dict(vm_start=initial,vm_time=20,read_start=10,write_start=9,
                   wal_start_lsn='0/FFFFFFFE',ready_at_epoch_ns=100000000000)
        samples=[dict(vm=current,vm_time=23),dict(vm=current,vm_time=26)]
        end=dict(queued=101,started=102,finished=114)
        done=dict(vm_end=final,vm_time=27,read_end=60,write_end=109,wal_end_lsn='1/8')
        record=dict(system_vm_deltas=dict(oom_kill=0,pswpin=3,pswpout=1),max_swap_streak_seconds=3,
                    wal_bytes=10,queue_seconds=1,scan_and_validate_seconds=1,worker_seconds=12,end_to_end_seconds=25,
                    read_bytes_per_second=2,write_bytes_per_second=4)
        review.counters(record,start,samples,end,done)
        for key in record:
            with self.subTest(counter=key), self.assertRaises(ValueError):
                review.counters(record|{key:0},start,samples,end,done)
        for pos in ('-1/8','1/100000000','1/','Z/1','1/8\n'):
            with self.assertRaises(ValueError):
                review.lsn(pos)

    def test_qualification_review_errors(self):
        import qualification_review as review
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            path=root/'check.json'
            for text in ['{"a":1,"a":2}', 'NaN', '{"size":Infinity}', '{"v":1e999}', '{}{}']:
                path.write_text(text)
                with self.assertRaises(ValueError): review.read_json(path)
            path.write_text('{"day":"2026-12-18"}')
            self.assertEqual(review.read_json(path)['day'],'2026-12-18')
            link=root/'link'
            link.symlink_to(path)
            with self.assertRaises(ValueError): review.read_json(link)
            with self.assertRaises(ValueError): review.read_journal(root,'2026-12-18')
            with self.assertRaises(TimeoutError):
                with qualify.measurements(root,'2026-12-18',1000000,'skew'):
                    raise TimeoutError()
            with self.assertRaisesRegex(ValueError,'incomplete'): review.read_journal(root,'2026-12-18')
            with self.assertRaises(ValueError): review.review(root,root)

    def test_qualification_journal(self):
        day='2026-12-18'
        with TemporaryDirectory() as tmp:
            out=Path(tmp)
            log=out/f'samples-{day}.ndjson'
            final=out/(day+'.json')
            with self.assertRaisesRegex(TimeoutError,'private diagnostic'):
                with qualify.measurements(out,day,1500000,'all') as record:
                    record('published',ready_at_epoch_ns=7)
                    record('sample',elapsed_ns=66,staged=1000)
                    raise TimeoutError('private diagnostic')
            events=[json.loads(line) for line in log.read_text().splitlines()]
            self.assertEqual([d['event'] for d in events],['preparing','published','sample','interrupted'])
            self.assertEqual(events[-1]['last_event'],'sample')
            self.assertEqual(events[-1]['exception'],'TimeoutError')
            self.assertNotIn('private diagnostic',log.read_text())
            self.assertEqual(log.stat().st_mode & 0o777,0o600)
            self.assertFalse(final.exists())
            with self.assertRaises(FileExistsError):
                with qualify.measurements(out,day,1500000,'all'):
                    self.fail('reused qualification day')
            with self.assertRaises(ValueError):
                qualify.save_result(final,{'bad':float('nan')})
            self.assertFalse(final.exists())
            self.assertEqual(list(out.iterdir()),[log])
            qualify.save_result(final,{'value':7})
            with self.assertRaises(FileExistsError):
                qualify.save_result(final,{'value':8})
            self.assertEqual(json.loads(final.read_text()),{'value':7})
            self.assertEqual(final.stat().st_mode & 0o777,0o600)

    def test_qualification_killed(self):
        with TemporaryDirectory() as tmp:
            code="""
from pathlib import Path
import os,sys,signal
sys.path.insert(0,'ops')
import qualify
with qualify.measurements(Path(sys.argv[1]),'2026-12-20',1500000,'all') as write:
    write('published',ready_at_epoch_ns=100)
    write('sample',elapsed_ns=42,staged=3000)
    os.kill(os.getpid(),signal.SIGKILL)
"""
            proc=subprocess.run([sys.executable,'-B','-c',code,tmp],timeout=10)
            self.assertEqual(proc.returncode,-9)
            log=Path(tmp)/'samples-2026-12-20.ndjson'
            self.assertEqual(list(Path(tmp).iterdir()),[log])
            entries=[json.loads(line) for line in log.read_text().splitlines()]
            self.assertEqual(entries[-1]['event'],'sample')
            self.assertEqual(entries[-1]['staged'],3000)

    def test_capacity_all_rounds(self):
        runs=[]
        for i,(n,mode) in enumerate([(1000000,'skew')]+[(1500000,'all')]*3+[(2000000,'mixed')]):
            diff=n if mode=='all' else n//100
            runs.append(dict(day=f'2026-12-{18+i}',rows_per_source=n,mode=mode,different=diff,matched=n-diff,
                             conserved=True,rss_bytes=1,worker_seconds=500,end_to_end_seconds=630,
                             rows_per_second=2*n/500,work_bytes_peak=1,wal_bytes=1,
                             system_vm_deltas={'oom_kill':0},max_swap_streak_seconds=0,
                             slowest_app_statement={'calls':1,'max_ms':1},
                             rejected_disk_budget_exit=3 if n==2000000 else None))
        self.assertEqual(qualify.peak_summary(runs)['failed_days'],[])
        qualify.enforce_budget(qualify.peak_summary(runs))
        runs[1].update(worker_seconds=700,rows_per_second=3000000/700,end_to_end_seconds=723)
        runs[2].update(end_to_end_seconds=905)
        result=qualify.peak_summary(runs)
        self.assertEqual(result['failed_days'],['2026-12-19','2026-12-20'])
        self.assertEqual(result['slowest_candidate_day'],'2026-12-20')
        self.assertEqual(result['slowest_worker_day'],'2026-12-19')
        self.assertEqual(result['peak_runs'],3)
        with self.assertRaisesRegex(SystemExit,'^FAIL '): qualify.check_result(runs[1])
        with self.assertRaisesRegex(SystemExit,'^FAIL .*2026-12-19,2026-12-20$'): qualify.enforce_budget(result)
        for wrong in (runs[:-1],runs[:2]+[runs[1]]+runs[3:],runs[::-1]):
            with self.assertRaises(SystemExit): qualify.peak_summary(wrong)
        for bad in (dict(conserved=False),dict(rows_per_second=999999),dict(end_to_end_seconds=0),
                    dict(rss_bytes=0),dict(system_vm_deltas={'oom_kill':1})):
            with self.assertRaises(SystemExit): qualify.check_measurements(runs[1]|bad)

    def test_qualification_sampling(self):
        with TemporaryDirectory() as tmp:
            base=Path(tmp)
            root=base/'work'
            root.mkdir()
            (root/'nested').mkdir()
            payload=root/'nested'/'part'
            payload.write_bytes(b'x'*12345)
            other=base/'outside'
            other.write_bytes(b'y'*4096)
            (root/'link').symlink_to(other)
            (root/'broken').symlink_to(base/'missing')
            (root/'cycle').symlink_to(root,target_is_directory=True)
            self.assertEqual(qualify.work_bytes(root),payload.stat().st_blocks*512)
            payload.unlink()
            self.assertEqual(qualify.work_bytes(root),0)
            with self.assertRaises(FileNotFoundError):
                qualify.work_bytes(root/'missing')
        self.assertEqual(qualify.percentile95([1,2,3,4]),4)
        self.assertEqual(qualify.percentile95([20]+list(range(1,20))),19)
        for bad in ([],[float('nan')],[0],[-1]):
            with self.assertRaises(SystemExit):
                qualify.percentile95(bad)

    def test_qualification_swap_samples(self):
        first=dict(pswpin=88, pswpout=27, oom_kill=0)
        monitor=qualify.SwapMonitor(3,first)
        for when, pages in ((6,30),(16,32),(20,32),(27,36),(37,38),(52,40)):
            monitor.observe(when,first|dict(pswpout=pages))
        self.assertEqual(monitor.longest,32)
        monitor.observe(55,first|dict(pswpout=40))
        monitor.observe(57,first|dict(pswpout=40,pswpin=89))
        self.assertEqual(monitor.longest,32)
        with self.assertRaises(SystemExit):
            monitor.observe(58,first)

    def test_qualification_staging(self):
        # An interrupted generator must not expose a partial day.
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            stage=root/'prepared'
            dest=root/'TEST01'/'2026-12-18'
            for side in ('A','B'):
                (stage/side/'1').mkdir(parents=True)
                (stage/side/'1'/'manifest.json').write_text(side)
            dest.parent.mkdir()
            self.assertFalse(dest.exists())
            qualify.publish_input(stage,dest)
            self.assertTrue(all((dest/s/'1'/'manifest.json').read_text()==s for s in ('A','B')))
            stage.mkdir()
            with self.assertRaises(SystemExit): qualify.publish_input(stage,dest)
            self.assertTrue(stage.is_dir())

    def test_no_implicit_action(self):
        env={'PATH':os.environ['PATH']}
        for name in ('cutover','upgrade','bootstrap','enroll','rotate','rollback','verify-offline','restore-isolated','qualify',
                     'shadow','compare-shadow','entry-check','check-backup','review-outbox','rebuild'):
            with self.subTest(name=name):
                r=subprocess.run(['ops/'+name+'.sh'],capture_output=True,text=True,env=env)
                self.assertEqual(r.returncode,3,r.stderr)
                self.assertIn('BLOCKED',r.stderr)

    def test_maintenance_identity_and_transport(self):
        name='maintenance-enroll-'+'2'*32
        uid='5ede24c1-56af-401c-9f26-41c1acefd89a'
        maintenance.identity(name,uid,maintenance.SECRET)
        maintenance.identity('maintenance-status-7cfvw',uid,maintenance.JOB)
        for action in (maintenance.wait_complete,maintenance.remove_secret):
            for unsafe,identity in ((name,'-'),(name,uid.upper()),(name,uid+' '),('application',uid),
                                    ('../'+name,uid),(name+'/',uid),('--server=x',uid),('job',uid)):
                with self.assertRaisesRegex(ValueError,'invalid maintenance object identity'):
                    action([],unsafe,identity)
        with self.assertRaisesRegex(ValueError,'invalid maintenance object identity'):
            maintenance.remove_secret([],'maintenance-status-7cfvw',uid)
        for row in (b'127.0.0.1:6443: read: connection reset by peer',b'connection refused',
                    b'The connection to the server 127.0.0.1:6443 was refused',b'unexpected EOF',b'i/o timeout'):
            self.assertTrue(maintenance.disconnected(row))
        for row in (b'',b'Forbidden',b'badrequest',b'notfound',b'Unauthorized',b'certificate expired',
                    b'Conflict',b'timed out waiting for the condition',b'x'*8193):
            self.assertFalse(maintenance.disconnected(row))
            if row:
                self.assertFalse(maintenance.disconnected(row+b' connection refused'))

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
        for action in ['status','open','freeze','bootstrap','rotate','enroll']:
            extra=['a'*64,'1800000000'] if action=='open' else []
            if action in ('bootstrap','rotate','enroll'):
                secret='maintenance-'+action+'-'+'1'*32
                extra=[secret]+(['member'] if action=='rotate' else [])
                for invalid in ([],[action],['reused'],['maintenance-'+action+'-'+'b'*31]):
                    self.assertNotEqual(subprocess.run([sys.executable,'ops/maintenance.py',action,*invalid],
                        input=raw,capture_output=True).returncode,0)
            if action=='open':
                for invalid in ([],['false'],['F'*64],['a'*64],['a'*64,'0'],['a'*64,'12s'],['a'*64,'1'*13]):
                    self.assertNotEqual(subprocess.run([sys.executable,'ops/maintenance.py',action,*invalid],
                        input=raw,capture_output=True).returncode,0)
            result=subprocess.run([sys.executable,'ops/maintenance.py',action,*extra],input=raw,capture_output=True,check=True)
            pod=yaml.safe_load(result.stdout)['spec']['template']['spec']
            if action in ('bootstrap','rotate','enroll'):
                metadata=yaml.safe_load(result.stdout)['metadata']
                self.assertNotIn('generateName',metadata)
                self.assertEqual(metadata['name'],secret)
                self.assertEqual(pod['volumes'][-1]['secret']['secretName'],secret)
                self.assertEqual(pod['containers'][0]['args'],['rotate','member','/accounts/password'] if action=='rotate'
                                 else [action,'--config','/accounts/'+action+'.json'])
                self.assertEqual(pod['securityContext']['fsGroup'],10001)
                self.assertEqual(pod['volumes'][-1]['secret']['defaultMode']&7,0)
            else: self.assertEqual(pod['containers'][0]['args'],['gate',action,*extra])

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

    def test_enrollment_roster(self):
        prepare=runpy.run_path('ops/issue-accounts.py')['prepare']
        user=dict(username='new_staff',person='employee_11',roles=[],age_recipient='age1'+'a'*58)
        roster=dict(mode='TEST',scope_id='acceptance',users=[user])
        self.assertEqual(prepare(roster,enroll=True)['users'][0]['roles'],[])
        with self.assertRaises(ValueError):prepare(roster)
        for bad in ([],[user,user|{'username':'alternate'}],[user|{'roles':['OPS']}],
                    [user|{'person':'_bad'}],[user|{'username':'--staff'}]):
            with self.assertRaises(ValueError):prepare(roster|{'users':bad},enroll=True)

    def test_signed_outbox_review(self):
        now=dt.datetime.now(dt.timezone.utc)
        approval=dict(instance='sample',change='CH01',operator='duty',reviewer='review',reason='verified',
                      backup='safe',from_version='V1',to_version='V1',approved=True,actions=['review-outbox'],
                      scope_id='alpha',outbox_id=12,report_id=5,recipient='staff',tries=4,evidence='incident-25',
                      decision='NO_DELIVERY',starts=(now-dt.timedelta(minutes=5)).isoformat(),
                      expires=(now+dt.timedelta(minutes=5)).isoformat())
        with TemporaryDirectory() as d:
            key=Path(d)/'signer'
            pub=Path(d)/'signer.pub'
            record=Path(d)/'CH01.json'
            subprocess.run(['openssl','genpkey','-algorithm','EC','-pkeyopt','ec_paramgen_curve:P-256','-out',key],check=True)
            subprocess.run(['openssl','pkey','-in',key,'-pubout','-out',pub],check=True)
            def verify(changes,corrupt=False):
                record.write_text(json.dumps(approval|changes))
                subprocess.run(['openssl','dgst','-sha256','-sign',key,'-out',str(record)+'.sig',record],check=True)
                if corrupt: record.write_bytes(record.read_bytes()+b' ')
                return subprocess.run(['bash','-c','source ops/review-outbox.sh; verified_outbox_fields "$@"',
                    'verify',record,pub,'sample','alpha','12','5','staff','4','CH01','V1'],text=True,capture_output=True)
            for decision in ('NO_DELIVERY','ALREADY_AVAILABLE'):
                r=verify(dict(decision=decision))
                self.assertEqual(r.returncode,0,r.stderr)
                self.assertEqual(r.stdout.strip(),decision+' incident-25 duty review')
            for invalid in (dict(outbox_id=1),dict(report_id=4),dict(tries=True),dict(tries=3),dict(recipient='other'),
                            dict(scope_id='another'),dict(evidence=''),dict(decision='FORCE'),dict(reviewer='duty')):
                self.assertIn('BLOCKED',verify(invalid).stderr)
            self.assertIn('BLOCKED',verify({},True).stderr)

    def test_outbox_existing_delivery(self):
        # Test an already-received report separately from the full delivery workflow.
        with TemporaryDirectory(prefix='recon-outbox-') as db:
            subprocess.run(['initdb','--no-locale','-E','UTF8','-D',db,'-A','trust','-U','recon_owner'],
                           check=True,capture_output=True)
            def execute(sql,rejected=False):
                r=subprocess.run(['postgres','--single','-j','-D',db,'-c','logging_collector=off','postgres'],
                                 input=sql.rstrip()+'\n\n',capture_output=True,text=True,check=True)
                if rejected:
                    self.assertIn('violates check constraint "outbox_decision_',r.stderr)
                else:
                    self.assertNotIn('ERROR:',r.stderr,r.stderr[:900])
                return r.stdout
            setup='create role recon_app; create role recon_backup; create role recon_read; create table schema_migration(version int,checksum text);\n'
            setup+='\n'.join(f.read_text() for f in sorted(Path('db/migrations').glob('*.sql')))
            execute(setup+"""
INSERT INTO system_gate(instance_id,boot_id) VALUES ('local','boot');
INSERT INTO scope(id,mode,enabled) VALUES ('alpha','TEST',true);
INSERT INTO source VALUES ('alpha','A'),('alpha','B');
INSERT INTO config_version(scope_id,config,actor,reason,version) VALUES('alpha','{}','admin','initial',1);
INSERT INTO rule_version(id,scope_id,config) VALUES(1,'alpha','{}');
INSERT INTO input_manifest(scope_id,business_date,source,source_version,digest,archive_key,actor,state,manifest)
 VALUES('alpha',current_date,'A',1,'a','a','sender','VALIDATED','{"totals":[{"currency":"CNY","amount_minor":"100","records":1}]}'),
       ('alpha',current_date,'B',1,'b','b','sender','VALIDATED','{"totals":[{"currency":"CNY","amount_minor":"100","records":1}]}');
INSERT INTO input_snapshot(scope_id,business_date,rule_id,a,b) VALUES('alpha',current_date,1,1,2);
INSERT INTO day_control(scope_id,business_date,frozen) VALUES('alpha',current_date,true);
INSERT INTO batch(scope_id,business_date,revision,snapshot_id,deadline,actor,reason,state)
 VALUES('alpha',current_date,1,1,now(),'sender','reconcile','PUBLISHED');
INSERT INTO attempt(batch_id,attempt_no,fence_token,state,lease_until,build) VALUES(1,1,1,'SUCCEEDED',now(),'test');
INSERT INTO control_total VALUES(1,'CNY',100,100,0);
INSERT INTO candidate(batch_id,attempt_id,artifact,digest,content_digest,summary,version,expected_current_report_id)
 VALUES(1,1,'test','digest','content','{"conserved":true,"result":"MATCHED","count_a":1,"count_b":1,"matched":1,
    "different":0,"only_a":0,"only_b":0,"total_a_minor":"100","total_b_minor":"100"}',1,0);
INSERT INTO report(scope_id,business_date,batch_id,candidate_id) VALUES('alpha',current_date,1,1);
UPDATE day_control SET current_report_id=1;
INSERT INTO outbox(report_id,recipient,state,tries) VALUES(1,'staff','UNKNOWN',4);
INSERT INTO delivery(report_id,recipient,state,deadline) VALUES(1,'staff','FROZEN',now());
""")
            decision=Path('deploy/backup/review-outbox.sql').read_text()
            for k,v in dict(instance='local',scope='alpha',outbox_id='1',report_id='1',recipient='staff',tries='4',
                            change='CH01',decision='ALREADY_AVAILABLE',operator='duty',reviewer='review',evidence='ticket').items():
                decision=decision.replace(":'"+k+"'","'"+v+"'")
            execute(decision,True)
            execute("UPDATE delivery SET state='ACKED'; INSERT INTO receipt(delivery_id) VALUES(1);")
            execute(decision)
            execute("UPDATE outbox SET state='UNKNOWN';")
            execute(decision,True)
            result=execute("""SELECT ((SELECT count(*) FROM receipt)=1 AND (SELECT count(*) FROM delivery)=1
 AND (SELECT state FROM delivery)='ACKED' AND (SELECT state FROM outbox)='UNKNOWN'
 AND (SELECT count(*) FROM audit_event WHERE action='OUTBOX_REVIEWED' AND detail->>'state'='SENT')=1
 AND (SELECT frozen FROM day_control) AND (SELECT frozen FROM system_gate)) AS unchanged;""")
            self.assertIn('unchanged = "t"',result)

    def test_syntax(self):
        for f in ROOT.glob('ops/**/*.py'): ast.parse(f.read_text())


if __name__=='__main__':
    os.chdir(ROOT)
    unittest.main(verbosity=2)
