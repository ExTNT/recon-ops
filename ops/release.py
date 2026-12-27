"""Verify the trusted input inventory, image architecture and OCI configuration digests."""
import hashlib
import json
from pathlib import Path
import re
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
    require(files==hashes.keys(),'inventory mismatch '+str(sorted(files.symmetric_difference(hashes.keys()))))
    for f,expected in hashes.items():
        require(checksum(root/f)==expected, f+' expected '+expected)
    return hashes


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
        files=inventory(root,'SHA256SUMS')
        for name in ['images.json','k3s','k3s-airgap-images-amd64.tar.zst','install.sh']:
            require(name in files and (root/name).stat().st_size>0,'missing '+name)
        require(any(root.glob('rpms/*.rpm')) and any(root.glob('deb/pgbackrest*.deb')),'OS or pgBackRest packages')
        require(all(f.startswith(('rpms/','deb/')) or f in {'images.json','k3s','k3s-airgap-images-amd64.tar.zst','install.sh'} for f in files),'unexpected input')
        images=json.loads((root/'images.json').read_text())
        for i in ['db','portal','prometheus','alertmanager']:
            require(re.fullmatch(r'[a-zA-Z0-9./:_-]+@sha256:[0-9a-f]{64}',images[i]),'unpinned '+i)
        return
    if action=='verify':
        inventory(root,'CHECKSUMS')
    require((root/'version').read_text().strip()==v,'release version')
    lock={}
    for app in ['engine','portal','db','prometheus','alertmanager']:
        tag='localhost/recon/'+app+':'+v
        lock[tag]=config_digest(root/(app+'.tar'),tag)
    if action=='lock':
        (root/'images.lock.json').write_text(json.dumps(lock,indent=2)+'\n')
        with zipfile.ZipFile(root/'ops.war') as z:
            jars={n:hashlib.sha256(z.read(n)).hexdigest() for n in z.namelist() if n.endswith('.jar')}
        sbom={'images':lock, 'bases':json.loads((root/'images.json').read_text()), 'java_archives':jars,
              'go':(root/'go-modules.txt').read_text().splitlines(), 'offline_inputs':(root/'SHA256SUMS').read_text().splitlines()}
        (root/'sbom.json').write_text(json.dumps(sbom,indent=2)+'\n')
    else:
        require(lock==json.loads((root/'images.lock.json').read_text()),'images.lock')
        for p in ['ops.war','recon','k3s','install.sh','sbom.json','k3s-airgap-images-amd64.tar.zst']:
            require((root/p).stat().st_size>0,'missing '+p)
        print('release inventory and image configuration digests verified')


if __name__=='__main__':
    main(sys.argv[1],Path(sys.argv[2]),sys.argv[3])
