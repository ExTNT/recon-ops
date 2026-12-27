"""Build a single-layer OCI archive from a static Linux Go binary, without a daemon."""
from pathlib import Path
from hashlib import sha256
from io import BytesIO
import json,sys,tarfile,zipfile
from release import require,checksum,config_digest

def encoded(obj):
    return json.dumps(obj,sort_keys=True,separators=(',',':')).encode()

def add(archive,name,data,mode=0o644):
    member=tarfile.TarInfo(name)
    member.size=len(data)
    member.mode=mode
    archive.addfile(member,BytesIO(data))

def pack(root,version):
    binary=(root/'recon').read_bytes()
    require(binary[:6]==b'\x7fELF\x02\x01' and binary[18:20]==b'\x3e\x00','expected amd64 ELF')
    ref='localhost/recon/engine:'+version
    layer=BytesIO()
    with tarfile.open(fileobj=layer,mode='w') as fs:
        add(fs,'recon',binary,0o555)
    oci='application/vnd.oci.image.'
    with tarfile.open(root/'engine.tar','w') as image:
        def blob(media,data):
            h=sha256(data).hexdigest()
            add(image,'blobs/sha256/'+h,data)
            return dict(mediaType=oci+media,digest='sha256:'+h,size=len(data))
        filesystem=blob('layer.v1.tar',layer.getvalue())
        config=blob('config.v1+json',encoded(dict(architecture='amd64',os='linux',
            config=dict(User='10001:10001',Entrypoint=['/recon']),
            rootfs=dict(type='layers',diff_ids=[filesystem['digest']]))))
        manifest=blob('manifest.v1+json',encoded(dict(schemaVersion=2,mediaType=oci+'manifest.v1+json',config=config,layers=[filesystem])))
        manifest['annotations']={'io.containerd.image.name':ref,'org.opencontainers.image.ref.name':ref}
        add(image,'index.json',encoded(dict(schemaVersion=2,mediaType=oci+'index.v1+json',manifests=[manifest])))
        add(image,'oci-layout',encoded({'imageLayoutVersion':'1.0.0'}))
        path=lambda descriptor: 'blobs/'+descriptor['digest'].replace(':','/')
        add(image,'manifest.json',encoded([dict(Config=path(config),RepoTags=[ref],Layers=[path(filesystem)])]))
    require(config_digest(root/'engine.tar',ref)==config['digest'],'image config')
    with tarfile.open(root/'engine.tar') as image:
        for entry in (config,manifest,filesystem):
            content=image.extractfile(path(entry)).read()
            require(entry['digest']=='sha256:'+sha256(content).hexdigest() and entry['size']==len(content),'image integrity')
        with tarfile.open(fileobj=BytesIO(content)) as fs:
            require(fs.extractfile('recon').read()==binary,'unexpected binary')
    with zipfile.ZipFile(root/'ops.war') as z:
        require(z.testzip() is None and 'WEB-INF/classes/cn/recon/Gateway.class' in z.namelist(),'invalid portal')
        jars={n:sha256(z.read(n)).hexdigest() for n in z.namelist() if n.endswith('.jar')}
    summary={'version':version,'kind':'engineering-components','release_ready':False,
        'images':{ref:config['digest']},'oci_manifest':manifest['digest'],'java_archives':jars,
        'go':(root/'go-modules.txt').read_text().splitlines(),
        'artifacts':{k:checksum(root/k) for k in ['recon','recon-load','engine.tar','ops.war']}}
    (root/'sbom.json').write_text(json.dumps(summary,indent=2)+'\n')

if __name__=='__main__':
    pack(Path(sys.argv[1]),sys.argv[2])
