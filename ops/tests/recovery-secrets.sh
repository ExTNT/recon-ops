#!/usr/bin/env bash
# A private disposable recovery set. Never read operating credentials here.
set -euo pipefail
cd "$(dirname "$0")/../.."
umask 077
d=$(mktemp -d /tmp/recon-identity.XXXXXXXX)
trap 'rm -rf -- "$d"' EXIT
for name in first other; do
    openssl req -newkey rsa:2048 -x509 -nodes -days 1 -subj '/CN=isolated.invalid' -keyout "$d/$name.key" -out "$d/$name.crt" 2>/dev/null
done
python3 -B - "$d" <<'PY'
from pathlib import Path
import base64, io, json, secrets, subprocess,sys,tarfile
root=Path(sys.argv[1])
db='etc/recon/credentials/'
token='var/lib/rancher/k3s/server/token'
config='var/lib/rancher/k3s/server/cred/encryption-config.json'
users={u:secrets.token_hex(32) for u in ('POSTGRES','APP','OWNER','READ','BACKUP')}
material={'etc/recon/portal.key':(root/'first.key').read_bytes(),token:secrets.token_hex(32).encode(),
          db+'database':''.join(k+'_PASSWORD='+v+'\n' for k,v in users.items()).encode()}
for file,key in [('application','APP'),('migration','OWNER')]:
    material[db+file]=f'RECON_DSN=postgresql://recon_{key.lower()}:{users[key]}@db:5432/recon?sslmode=disable\n'.encode()
policy={'kind':'EncryptionConfiguration','apiVersion':'apiserver.config.k8s.io/v1',
        'resources':[{'resources':['secrets'],'providers':[{'aescbc':{'keys':[{'name':'test','secret':base64.b64encode(secrets.token_bytes(32)).decode()}]}},{'identity':{}}]}]}
material[config]=json.dumps(policy).encode()
def check(records,valid=False,mode=0o600):
    archive=io.BytesIO()
    with tarfile.open(fileobj=archive,mode='w') as t:
        for name,data in records:
            file=tarfile.TarInfo(name)
            file.mode=mode
            file.size=len(data)
            t.addfile(file,io.BytesIO(data))
    task=subprocess.run([sys.executable,'-B','ops/recovery_identity.py',root/'first.crt'],
                        input=archive.getvalue(),capture_output=True)
    assert all(v.encode() not in task.stdout+task.stderr for v in users.values())
    assert b'PRIVATE KEY' not in task.stdout+task.stderr
    assert task.returncode==(0 if valid else 3), 'unexpected result'
check(list(material.items()),True)
check(list(material.items()),mode=0o644)
check(list(material.items())[:-1])
check(list(material.items())+[(token,material[token])])
for update in ({token:b''},{config:b'{'},{config:b'{}'},{'../escape':b'bad'},
               {'etc/recon/portal.key':(root/'other.key').read_bytes()},
               {db+'migration':material[db+'application']},{db+'database':b'broken'}):
    check(list((material|update).items()))
print('isolated recovery identities, certificate match, 10 invalid archives and output privacy verified')
PY
