"""Stage only declared source files before compiling or packaging on the build host."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import zipfile

if __package__:
    from .release import checksum_entries, require
else:
    from release import checksum_entries, require


GENERATED = {'COMPONENTS.txt','SOURCE.sha256','engine.tar','go-modules.txt','recon',
             'recon-load','ops.war','sbom.json'}
PRIVATE = {'.aws','.kube','.ssh','.m2','.env','.local','.swp','.swo','.git',
           '__pycache__','server-token','kubeconfig','id_rsa','id_ed25519','id_ecdsa',
           'e2e.json','credentials','settings.xml'}
PRIVATE_SUFFIXES = ('.key','.pem','.p12','.pfx','.jks','.keystore','.der','.age',
                    '.kubeconfig','.log','.pyc','.swp','.swo','~')
KEY = re.compile(rb'-----BEGIN (?:[0-9A-Z-]+ )*(?:PRIVATE KEY|PRIVATE KEY BLOCK)-----')


def git_files(root):
    # Only paths and executable bits come from Git, never ignored or untracked files.
    env=dict(PATH=os.environ['PATH'],LANG='C.UTF-8',GIT_CONFIG_GLOBAL=os.devnull,
             GIT_CONFIG_NOSYSTEM='1',GIT_TERMINAL_PROMPT='0')
    raw=subprocess.check_output(['git','-c','core.fsmonitor=false','ls-files','--stage','-z'],
                                cwd=root,env=env,timeout=60)
    files={}
    for line in raw.rstrip(b'\0').split(b'\0'):
        meta,filename=line.split(b'\t',1)
        mode,_,stage=meta.split()
        name=filename.decode('utf-8')
        require(mode in (b'100644',b'100755') and stage==b'0' and name not in files,
                'indirect or unresolved Git source')
        files[name]=(mode==b'100755',None)
    return files


def component_files(root):
    # A previously verified component archive supports offline rebuilds without Git.
    require((root/'CHECKSUMS').is_file(),'source inventory requires Git or the original engineering component')
    entries=checksum_entries(root,'CHECKSUMS')
    sbom=root/'sbom.json'
    require(sbom.is_file() and not sbom.is_symlink() and sbom.stat().st_size<=4194304,
            'engineering component inventory required')
    raw=sbom.read_bytes()
    require(entries.get('sbom.json')==hashlib.sha256(raw).hexdigest(),'component SBOM digest')
    metadata=json.loads(raw)
    require(metadata.get('kind')=='engineering-components' and metadata.get('release_ready') is False,
            'expected an engineering component')
    return {name:(None,digest) for name,digest in entries.items() if name not in GENERATED}


def check_name(name):
    path=Path(name)
    require(name and not path.is_absolute() and '..' not in path.parts and name==path.as_posix()
            and all(c.isprintable() and c!='\\' for c in name),'invalid source path')
    parts=[part.casefold() for part in path.parts]
    require(not PRIVATE.intersection(parts) and not any(part.startswith('.env.') for part in parts)
            and not parts[-1].endswith(PRIVATE_SUFFIXES) and parts[:2]!=['portal','target']
            and parts[0] not in {'dist','bin','evidence'} and name not in GENERATED|{'CHECKSUMS'},
            'private or generated file in source inventory')


def check_war(root,war):
    """Reject stale web assets and files injected by ambient local builds."""
    web=root/'portal/src/main/webapp'
    java=root/'portal/src/main/java'
    static={f.relative_to(web).as_posix():f for f in web.rglob('*') if f.is_file()}
    classes={f.relative_to(java).with_suffix('').as_posix() for f in java.rglob('*.java')}
    jars=checksum_entries(root/'deploy','maven.sha256')
    locked={(Path(name).name,digest) for name,digest in jars.items() if name.endswith('.jar')}
    seen=set()
    with zipfile.ZipFile(war) as archive:
        for entry in archive.infolist():
            name=entry.filename.rstrip('/')
            check_name(name)
            require(name not in seen and not stat.S_ISLNK(entry.external_attr>>16),'duplicate or linked WAR entry')
            seen.add(name)
            if entry.is_dir():
                continue
            data=archive.read(entry)
            require(not KEY.search(data),'private key material in WAR')
            if name in static:
                require(static.pop(name).read_bytes()==data,'different WAR resource '+name)
            elif name=='META-INF/maven/cn.recon/ops/pom.xml':
                require(data==(root/'portal/pom.xml').read_bytes(),'WAR project mismatch')
            elif name in ('META-INF/MANIFEST.MF','META-INF/maven/cn.recon/ops/pom.properties'):
                continue
            elif name.startswith('WEB-INF/classes/') and name.endswith('.class'):
                base=name.removeprefix('WEB-INF/classes/').removesuffix('.class').split('$',1)[0]
                require(base in classes and data.startswith(b'\xca\xfe\xba\xbe'),'unknown WAR class')
            elif Path(name).parent==Path('WEB-INF/lib'):
                require((Path(name).name,hashlib.sha256(data).hexdigest()) in locked,'unlocked WAR library')
            else:
                require(False,'undeclared WAR resource')
    require(not static and 'WEB-INF/classes/cn/recon/Gateway.class' in seen,'missing WAR resources')


def stage(root,destination):
    root=root.resolve(strict=True)
    tracked=git_files(root) if (root/'.git').exists() else component_files(root)
    require('Makefile' in tracked,'empty source inventory')
    destination.mkdir(mode=0o700)
    for name,(executable,expected) in sorted(tracked.items()):
        check_name(name)
        item=root/name
        require(item.resolve()==item and item.is_file(),'missing or indirect source file')
        with item.open('rb') as stream:
            info=os.fstat(stream.fileno())
            require(stat.S_ISREG(info.st_mode),'not a source file')
            data=stream.read()
        if expected is not None:
            require(hashlib.sha256(data).hexdigest()==expected,'component source digest mismatch')
            executable=bool(info.st_mode & stat.S_IXUSR)
        require(not KEY.search(data),'private key material in source')
        target=destination/name
        target.parent.mkdir(mode=0o755,parents=True,exist_ok=True)
        with target.open('xb') as output:
            output.write(data)
        target.chmod(0o755 if executable else 0o644)
    print('Verified source inventory, staged',len(tracked),'files')


if __name__=='__main__':
    try:
        root=Path(__file__).resolve().parents[1]
        if len(sys.argv)==3 and sys.argv[1]=='war':
            check_war(root,Path(sys.argv[2]))
        else:
            stage(root,Path(sys.argv[1]))
    except (OSError,ValueError,zipfile.BadZipFile,subprocess.SubprocessError) as exc:
        raise SystemExit('BLOCKED cannot read declared source inventory: '+type(exc).__name__) from exc
