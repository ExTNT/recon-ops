"""Verify the trusted input inventory, image architecture and OCI configuration digests."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import tarfile
import zipfile


def require(condition, message):
    if not condition:
        raise SystemExit('BLOCKED '+message)


def checksum(file):
    with file.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


# Bind the binaries and operator scripts to the corresponding source bundle.
# Subsequent measurement logs and handover records have their own inventories.
SOURCE_INPUTS = ('go.mod','go.sum','Makefile','engine.mk','ops.mk','portal.mk','cmd',
                 'internal','db','contracts','configs','deploy','vendor','ops',
                 'portal/pom.xml','portal/src','tests/perf','tests/e2e','tests/integration',
                 'tests/standalone','tests/golden','tests/fixtures','tests/acceptance',
                 'tests/lab','tests/security','tests/contract','tests/fault','tests/bench/live.py','tests/bench/published.py','tests/bench/release_load.py',
                 'tests/bench/cluster.py','tests/bench/native_cluster.py')


def source_manifest(source):
    files=[]
    for name in SOURCE_INPUTS:
        root=source/name
        require(root.exists() and not root.is_symlink(),'missing build source '+name)
        for f in [root] if root.is_file() else root.rglob('*'):
            rel=f.relative_to(source)
            if '__pycache__' in rel.parts or f.suffix in ('.log','.pyc','.ndjson'):
                continue
            require(not f.is_symlink() and (f.is_file() or f.is_dir()),'invalid source path '+str(rel))
            if f.is_file():
                require(not any(c in str(rel) for c in ('\\','\n','\r')),'unsupported source name')
                files.append(rel.as_posix())
    return ''.join(checksum(source/f)+'  '+f+'\n' for f in sorted(files))


def check_sources(source,manifest):
    require(manifest.is_file() and not manifest.is_symlink() and
            source_manifest(source)==manifest.read_text(),'build source mismatch')


def check_artifacts(root,materials,version,images):
    require(materials.get('version')==version and materials.get('images')==images,
            'SBOM version or image mismatch')
    expected={name:checksum(root/name) for name in ('recon','recon-load','ops.war')}
    require(materials.get('artifacts')==expected,'binary or WAR differs from SBOM')
    source=root/'SOURCE.sha256'
    if 'source_manifest_sha256' in materials or source.exists():
        require(source.is_file() and checksum(source)==materials.get('source_manifest_sha256'),
                'source manifest differs from SBOM')


def checksum_entries(root, name):
    require((root/name).is_file() and not (root/name).is_symlink(), 'missing or linked checksum inventory')
    hashes = {}
    for row in (root/name).read_text().splitlines():
        m = re.fullmatch(r'([a-f0-9]{64}) [ *](?:\./)?(.+)',row)
        require(m is not None,'invalid checksum row')
        h, f = m.groups()
        require(not Path(f).is_absolute() and '..' not in Path(f).parts and
                Path(f).as_posix()==f and f not in ('.',name) and f not in hashes,'unsafe checksum path')
        hashes[f]=h
    return hashes


def inventory(root, name):
    hashes = checksum_entries(root,name)
    for f in root.rglob('*'):
        require(not f.is_symlink() and (f.is_file() or f.is_dir()),'invalid entry '+str(f))
    files={f.relative_to(root).as_posix() for f in root.rglob('*') if f.is_file()}-{name}
    if files!=hashes.keys():
        reasons = [f'missing {f} expected {hashes[f]}' for f in sorted(hashes.keys()-files)]
        reasons.extend('unexpected '+f for f in sorted(files-hashes.keys()))
        require(False,'inventory mismatch '+', '.join(reasons))
    for f,expected in hashes.items():
        require(checksum(root/f)==expected, f+' expected '+expected)
    return hashes


def embedded_inputs(root, files):
    """Check copies against the independent input and source inventories."""
    offline = checksum_entries(root, 'SHA256SUMS')
    for name, digest in offline.items():
        require(files.get(name) == digest, name + ' expected ' + digest)
    for name in files:
        if name.startswith(('rpms/', 'deb/')):
            require(name in offline, 'undeclared offline package ' + name)
    # Earlier retained packages did not ship a source manifest.
    if not (root/'SOURCE.sha256').exists():
        return
    source = checksum_entries(root, 'SOURCE.sha256')
    copied = ('ops/', 'deploy/', 'db/', 'configs/', 'contracts/')
    required = {'Makefile', 'portal.mk', 'ops.mk', 'pom.xml',
                'tests/e2e/check_logs.py', 'tests/e2e/portal.py', 'tests/e2e/prepare.py'}
    for name, digest in source.items():
        dest = 'pom.xml' if name == 'portal/pom.xml' else name
        if dest in files or name.startswith(copied) or dest in required:
            require(files.get(dest) == digest, dest + ' expected ' + digest)
    for name in files:
        if name.startswith(copied) or (name.startswith('tests/') and name.endswith(('.py','.sh','.sql'))):
            require(name in source, 'undeclared release source ' + name)


def check_materials(root, materials, pins):
    fields = {'go': 'go-modules.txt', 'maven': 'deploy/maven.sha256', 'offline_inputs': 'SHA256SUMS'}
    for key, name in fields.items():
        require(materials.get(key) == (root/name).read_text().splitlines(), name+' differs from SBOM')
    images = json.loads((root/'images.json').read_bytes())
    require(materials.get('tools') == pins and materials.get('bases') == images == pins['base_images'],
            'release dependencies differ from SBOM or version lock')
    if 'maven_manifest_sha256' in pins:
        expected = pins['maven_manifest_sha256']
        require(checksum(root/'deploy/maven.sha256') == expected, 'deploy/maven.sha256 expected '+expected)
    with zipfile.ZipFile(root/'ops.war') as web:
        archives = {e.filename:hashlib.sha256(web.read(e)).hexdigest()
                    for e in web.infolist() if e.filename.endswith('.jar')}
        require(len(archives) == sum(e.filename.endswith('.jar') for e in web.infolist())
                and materials.get('java_archives') == archives, 'WAR dependencies differ from SBOM')


DEPLOY = Path(__file__).resolve().parents[1] / 'deploy'


def check_pins(root, pins):
    for name, key in [('SHA256SUMS', 'input_manifest_sha256'), ('images.json', 'image_manifest_sha256')]:
        path = root / name
        expected = pins[key]
        require(path.is_file() and not path.is_symlink() and checksum(path) == expected,
                f'{name} expected {expected}')


def stage_portal(source, dest):
    # The WAR stores POSIX modes, including the modes of files copied from
    # the checkout. Never inherit local umasks or a previous Maven target.
    dest.mkdir(mode=0o700)
    for name in ('contracts/operations.json', 'portal/pom.xml', 'portal/src'):
        root = source / name
        require(root.exists() and root.resolve()==root.absolute(), 'missing or linked input '+name)
        for path in [root] if root.is_file() else root.rglob('*'):
            require(not path.is_symlink() and (path.is_file() or path.is_dir()),
                    'invalid portal input '+str(path))
            if path.is_file():
                target = dest / path.relative_to(source)
                target.parent.mkdir(exist_ok=True, parents=True)
                shutil.copyfile(path, target)
                target.chmod(0o640)
    for directory in dest.rglob('*'):
        if directory.is_dir():
            directory.chmod(0o750)


def stage_maven(source, dest):
    pins = json.loads((DEPLOY / 'versions.lock').read_text())
    manifest = DEPLOY / 'maven.sha256'
    require(checksum(manifest) == pins['maven_manifest_sha256'], 'Maven manifest changed')
    # Isolate the exact POMs, plugins, and JARs, excluding settings and credentials.
    require(source.is_dir(), 'missing Maven repository')
    source = source.resolve(strict=True)
    dest.mkdir(mode=0o700)
    count = 0
    for row in manifest.read_text().splitlines():
        match = re.fullmatch(r'([0-9a-f]{64})  [.]/([a-zA-Z0-9_+./-]+[.](?:pom|jar))',row)
        require(match is not None, 'unsafe Maven artifact path')
        expected, rel = match.groups()
        relative = Path(rel)
        require(not relative.is_absolute() and '..' not in relative.parts,'unsafe Maven path')
        f, copy = source / relative, dest / relative
        require(f.resolve() == f and f.is_file(), f'missing {rel} expected {expected}')
        copy.parent.mkdir(exist_ok=True,parents=True)
        with f.open('rb') as stream, copy.open('xb') as output:
            shutil.copyfileobj(stream, output)
        require(checksum(copy) == expected, f'{rel} expected {expected}')
        count += 1
    require(count>0, 'empty Maven lock')
    print(f'{count} Maven artifacts staged and verified')


def config_digest(file,tag):
    with tarfile.open(file) as t:
        manifest=json.load(t.extractfile('manifest.json'))
        require(len(manifest)==1 and tag in manifest[0]['RepoTags'],'image tag '+tag)
        cfg=t.extractfile(manifest[0]['Config']).read()
        info=json.loads(cfg)
        require(info['architecture']=='amd64' and info['os']=='linux','image architecture')
        return 'sha256:'+hashlib.sha256(cfg).hexdigest()


def main(action, root, v):
    require(action in ('inputs','verify','lock'), 'unknown release operation')
    require(re.fullmatch(r'[0-9]+[.][0-9]+[.][0-9]+(-[a-zA-Z0-9.-]+)?',v),'version')
    if action=='inputs':
        check_pins(root, json.loads((DEPLOY/'versions.lock').read_text()))
        files=inventory(root,'SHA256SUMS')
        for name in ['images.json','k3s','k3s-airgap-images-amd64.tar.zst','install.sh']:
            require(name in files and (root/name).stat().st_size>0,'missing '+name)
        require(any(root.glob('rpms/*.rpm')) and any(root.glob('deb/pgbackrest*.deb')),'OS or pgBackRest packages')
        require(all(f.startswith(('rpms/','deb/')) or f in {'images.json','k3s','k3s-airgap-images-amd64.tar.zst','install.sh'} for f in files),'unexpected input')
        images=json.loads((root/'images.json').read_text())
        require(images==json.loads((DEPLOY/'versions.lock').read_text())['base_images'],'unexpected base image pins')
        for i in ['db','portal','prometheus','alertmanager']:
            require(re.fullmatch(r'[a-zA-Z0-9./:_-]+@sha256:[0-9a-f]{64}',images[i]),'unpinned '+i)
        return
    if action=='verify':
        files=inventory(root,'CHECKSUMS')
        embedded_inputs(root,files)
        # Older retained versions may predate the pinned Maven input manifest.
        pins=json.loads((root/'deploy/versions.lock').read_text())
        if 'input_manifest_sha256' in pins:
            check_pins(root, pins)
    require((root/'version').read_text().strip()==v,'release version')
    lock={}
    for app in ['engine','portal','db','prometheus','alertmanager']:
        tag='localhost/recon/'+app+':'+v
        lock[tag]=config_digest(root/(app+'.tar'),tag)
    if action=='lock':
        (root/'images.lock.json').write_text(json.dumps(lock,indent=2)+'\n')
        with zipfile.ZipFile(root/'ops.war') as z:
            jars={n:hashlib.sha256(z.read(n)).hexdigest() for n in z.namelist() if n.endswith('.jar')}
        manifest=root/'SOURCE.sha256'
        manifest.write_text(source_manifest(DEPLOY.parent))
        sbom={'version':v,'source_manifest_sha256':checksum(manifest),'tools':json.loads((root/'deploy/versions.lock').read_text()),
              'artifacts':{f:checksum(root/f) for f in ['recon','recon-load','ops.war']},
              'maven':(root/'deploy/maven.sha256').read_text().splitlines(),
              'images':lock, 'bases':json.loads((root/'images.json').read_text()), 'java_archives':jars,
              'go':(root/'go-modules.txt').read_text().splitlines(), 'offline_inputs':(root/'SHA256SUMS').read_text().splitlines()}
        (root/'sbom.json').write_text(json.dumps(sbom,indent=2)+'\n')
    else:
        require(lock==json.loads((root/'images.lock.json').read_text()),'images.lock')
        for p in ['ops.war','recon','k3s','install.sh','sbom.json','k3s-airgap-images-amd64.tar.zst']:
            require((root/p).stat().st_size>0,'missing '+p)
        sbom=json.loads((root/'sbom.json').read_text())
        check_artifacts(root,sbom,v,lock)
        check_materials(root,sbom,pins)
        print('release inventory, SBOM and image configuration digests verified')


if __name__=='__main__':
    if sys.argv[1]=='portal':
        stage_portal(DEPLOY.parent,Path(sys.argv[2]))
    elif sys.argv[1]=='sources':
        check_sources(DEPLOY.parent,Path(sys.argv[2]))
    elif sys.argv[1]=='maven':
        stage_maven(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        main(sys.argv[1],Path(sys.argv[2]),sys.argv[3])
