"""Packaging must not inherit private files from the build host."""
from pathlib import Path
import hashlib
import json
import subprocess
import tempfile
import unittest
import zipfile

from ops import source_tree


class PackagingSource(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.repo = self.base / 'project'
        self.repo.mkdir()
        self.files = ['Makefile', '.gitignore', 'ops/entry.sh', 'docs/交接.md', 'portal/src/Readme']
        for name in self.files:
            self.put(name, b'body')
        (self.repo/'.gitignore').write_text('*.key\n.env\n*.log\nportal/target\n')
        (self.repo/'ops/entry.sh').chmod(0o755)

    def put(self, name, data):
        item = self.repo/name
        item.parent.mkdir(exist_ok=True, parents=True)
        item.write_bytes(data)

    def git(self, *args):
        subprocess.run(['git','-C',self.repo,*args], check=True, stdout=subprocess.DEVNULL)

    def index(self):
        self.git('init','-q','-b','main')
        self.git('add','--',*self.files)

    def component(self):
        self.put('sbom.json',json.dumps(dict(kind='engineering-components',release_ready=False)).encode())
        rows = []
        for name in [*self.files,'sbom.json']:
            rows.append(hashlib.sha256((self.repo/name).read_bytes()).hexdigest()+'  ./'+name+'\n')
        self.put('CHECKSUMS',''.join(rows).encode())

    def copied(self):
        for path in ('ops/.env','docs/results/private.log','deploy/machine.key','portal/target/old.war',
                     'portal/src/credentials.properties','tests/e2e/e2e.json','internal/extra.go','docs/notes.md'):
            self.put(path,b'private local input')
        tree = self.base/'stage'
        source_tree.stage(self.repo,tree)
        got = {s.relative_to(tree).as_posix() for s in tree.rglob('*') if s.is_file()}
        self.assertEqual(got,set(self.files))
        for name in got:
            self.assertEqual((tree/name).read_bytes(),(self.repo/name).read_bytes())
            self.assertEqual(bool((tree/name).stat().st_mode & 0o100),name=='ops/entry.sh')

    def test_git_index_excludes_untracked_and_ignored(self):
        self.index()
        self.copied()

    def test_exported_component_works_without_git(self):
        self.component()
        self.copied()

    def test_component_rejects_edited_or_renamed_source(self):
        self.component()
        self.put('ops/entry.sh',b'different body')
        with self.assertRaisesRegex(SystemExit,'digest'):
            source_tree.stage(self.repo,self.base/'changed')
        self.put('ops/entry.sh',b'body')
        self.put('CHECKSUMS',(self.repo/'CHECKSUMS').read_bytes().replace(b'./ops/',b'../ops/'))
        with self.assertRaisesRegex(SystemExit,'path'):
            source_tree.stage(self.repo,self.base/'renamed')

    def test_no_silent_copy_without_inventory(self):
        with self.assertRaisesRegex(SystemExit,'inventory'):
            source_tree.stage(self.repo,self.base/'anonymous')

    def test_forced_secret_and_ephemeral_names_rejected(self):
        self.index()
        for i,name in enumerate(('deploy/server.key','configs/.env','ops/cert.pem','docs/panel.log',
                                 'portal/target/old.war','tests/e2e/e2e.json','deploy/tls.p12','docs/.swp')):
            with self.subTest(name=name):
                self.put(name,b'irrelevant')
                self.git('add','-f','--',name)
                with self.assertRaisesRegex(SystemExit,'private or generated'):
                    source_tree.stage(self.repo,self.base/str(i))
                self.git('rm','--cached','-q','--',name)

    def test_tracked_link_and_key_material_rejected(self):
        self.index()
        self.put('docs/交接.md',b'---'+b'--BEGIN PRIVATE KEY-----\n')
        with self.assertRaisesRegex(SystemExit,'key material'):
            source_tree.stage(self.repo,self.base/'disguised')
        (self.repo/'docs/交接.md').unlink()
        (self.repo/'docs/交接.md').symlink_to(self.repo/'Makefile')
        with self.assertRaisesRegex(SystemExit,'indirect'):
            source_tree.stage(self.repo,self.base/'link')
        (self.repo/'docs/交接.md').unlink()
        self.git('add','-u')
        (self.repo/'ops').rename(self.base/'elsewhere')
        (self.repo/'ops').symlink_to(self.base/'elsewhere')
        with self.assertRaisesRegex(SystemExit,'indirect'):
            source_tree.stage(self.repo,self.base/'indirect')

    def test_builder_uses_the_staged_source(self):
        for script in ('build-release.sh','source-package.sh'):
            body=(Path(__file__).resolve().parents[1]/script).read_text()
            self.assertIn('ops/source_tree.py',body)
            self.assertLess(body.index('ops/source_tree.py'),body.index('go build'))
            self.assertNotIn('cp -a Makefile',body)

    def test_war_cannot_reintroduce_untracked_local_resources(self):
        war=self.repo/'ops.war'
        panel=b'<title>TEST</title>'
        self.put('portal/src/main/webapp/index.jsp',panel)
        self.put('portal/src/main/java/cn/recon/Gateway.java',b'')
        jar=b'local jar contents for inventory tests'
        self.put('deploy/maven.sha256',(hashlib.sha256(jar).hexdigest()+'  ./cn/site/1/site-1.jar\n').encode())
        files={'WEB-INF/lib/site-1.jar':jar,'index.jsp':panel,
               'WEB-INF/classes/cn/recon/Gateway.class':b'\xca\xfe\xba\xbe'}
        def write(members):
            with zipfile.ZipFile(war,'w') as archive:
                for name,content in members.items():
                    archive.writestr(name,content)
        write(files)
        source_tree.check_war(self.repo,war)
        for extra in ({'local.properties':b'untracked'}, {'index.jsp':b'different'},
                      {'WEB-INF/lib/site-1.jar':b'other'}, {'WEB-INF/classes/cn/recon/NotBuilt.class':b'x'},
                      {'assets/.env':b'private'}, {'WEB-INF/classes/cn/recon/Gateway.class':b'\0'},
                      {'META-INF/MANIFEST.MF':b'---'+b'--BEGIN OPENSSH PRIVATE KEY-----\n'}):
            with self.subTest(file=list(extra)):
                write(files|extra)
                with self.assertRaises(SystemExit):
                    source_tree.check_war(self.repo,war)
        del files['index.jsp']
        write(files)
        with self.assertRaisesRegex(SystemExit,'missing'):
            source_tree.check_war(self.repo,war)
