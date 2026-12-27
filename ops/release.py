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


def inventory(root, name):
    hashes = {}
    for row in (root/name).read_text().splitlines():
        m = re.fullmatch(r'([a-f0-9]{64}) [ *](?:\./)?(.+)',row)
        require(m is not None,'invalid checksum row')
        h, f = m.groups()
        require(not Path(f).is_absolute() and '..' not in Path(f).parts and f not in hashes,'unsafe checksum path')
        hashes[f]=h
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


DEPLOY = Path(__file__).resolve().parents[1] / 'deploy'


def check_pins(root, pins):
    for name, key in [('SHA256SUMS', 'input_manifest_sha256'), ('images.json', 'image_manifest_sha256')]:
        path = root / name
        expected = pins[key]
        require(path.is_file() and not path.is_symlink() and checksum(path) == expected,
                f'{name} expected {expected}')


def stage_maven(source, dest):
    pins = json.loads((DEPLOY / 'versions.lock').read_text())
    manifest = DEPLOY / 'maven.sha256'
    require(checksum(manifest) == pins['maven_manifest_sha256'], 'Maven manifest changed')
    # Isolate the exact POMs, plugins, and JARs, excluding settings and credentials.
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
        inventory(root,'CHECKSUMS')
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
        sbom={'version':v,'tools':json.loads((root/'deploy/versions.lock').read_text()),
              'artifacts':{f:checksum(root/f) for f in ['recon','recon-load','ops.war']},
              'maven':(root/'deploy/maven.sha256').read_text().splitlines(),
              'images':lock, 'bases':json.loads((root/'images.json').read_text()), 'java_archives':jars,
              'go':(root/'go-modules.txt').read_text().splitlines(), 'offline_inputs':(root/'SHA256SUMS').read_text().splitlines()}
        (root/'sbom.json').write_text(json.dumps(sbom,indent=2)+'\n')
    else:
        require(lock==json.loads((root/'images.lock.json').read_text()),'images.lock')
        for p in ['ops.war','recon','k3s','install.sh','sbom.json','k3s-airgap-images-amd64.tar.zst']:
            require((root/p).stat().st_size>0,'missing '+p)
        print('release inventory and image configuration digests verified')


if __name__=='__main__':
    if sys.argv[1]=='maven':
        stage_maven(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        main(sys.argv[1],Path(sys.argv[2]),sys.argv[3])
