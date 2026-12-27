"""Validate the stream decrypted by age without persisting recovery secrets."""
from pathlib import Path
import base64
import io
import json
import re
import subprocess
import sys
import tarfile

LIMIT = 1024*1024
CREDS = 'etc/recon/credentials'
TLS = 'etc/recon/portal.key'
K3S = 'var/lib/rancher/k3s/server'
TOKEN = K3S+'/token'
CONFIG = K3S+'/cred/encryption-config.json'
NAMES = {CREDS+'/'+key for key in ('database','application','migration')} | {TLS,TOKEN,CONFIG}


def require(condition):
    if not condition:
        raise ValueError('invalid recovery set')


def unpack(stream):
    # The backup job creates an uncompressed tar with a small, fixed roster.
    # No pathname from the input is ever written to disk or logged.
    data = stream.read(LIMIT+1)
    require(0 < len(data) <= LIMIT)
    entries = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:',ignore_zeros=True) as archive:
        for entry in archive:
            if entry.isdir() and entry.name.rstrip('/') == CREDS:
                continue
            require(entry.isfile() and not entry.issparse() and entry.name in NAMES
                    and entry.name not in entries and entry.uid == 0 and 0 < entry.size <= 262144)
            permitted = 0o640 if entry.name == TLS else 0o600
            require(entry.mode & ~permitted == 0 and entry.mode & 0o400)
            entries[entry.name] = archive.extractfile(entry).read()
    require(set(entries) == NAMES)
    return entries


def verify_database(items):
    roles = ('POSTGRES','APP','OWNER','READ','BACKUP')
    values = {}
    for line in items[CREDS+'/database'].splitlines():
        name,sep,value = line.partition(b'_PASSWORD=')
        role = name.decode('ascii')
        require(sep and role in roles and role not in values and re.fullmatch(b'[a-f0-9]{64}',value))
        values[role] = value
    require(set(values) == set(roles) and len(set(values.values())) == len(roles))
    for target,role in [('application','APP'),('migration','OWNER')]:
        expected = (b'RECON_DSN=postgresql://recon_'+role.lower().encode()+b':'
                    +values[role]+b'@db:5432/recon?sslmode=disable')
        require(items[CREDS+'/'+target].splitlines() == [expected])


def verify_k3s(items):
    token = items[TOKEN].strip()
    require(len(token) >= 16 and all(32 < b < 127 for b in token))
    settings = json.loads(items[CONFIG])
    require(settings['kind']=='EncryptionConfiguration' and settings['apiVersion']=='apiserver.config.k8s.io/v1')
    secrets, = [rule for rule in settings['resources'] if 'secrets' in rule['resources']]
    active = secrets['providers'][0]
    require(len(active)==1 and next(iter(active)) in ('aescbc','secretbox'))
    keys = next(iter(active.values()))['keys']
    require(keys and len({key['name'] for key in keys}) == len(keys))
    for key in keys:
        require(key['name'] and len(base64.b64decode(key['secret'],validate=True)) == 32)


def openssl(data,*args):
    return subprocess.run(['openssl',*args],input=data,capture_output=True,check=True,timeout=20).stdout


def validate(stream,certificate):
    items = unpack(stream)
    verify_database(items)
    verify_k3s(items)
    public = openssl(certificate.read_bytes(),'x509','-pubkey','-noout')
    require(public and public == openssl(items[TLS],'pkey','-passin','pass:','-pubout'))


if __name__ == '__main__':
    try:
        validate(sys.stdin.buffer,Path(sys.argv[1]))
    except Exception:
        # Errors from decoders and external tools can include confidential data.
        print('BLOCKED invalid recovery credentials, cluster configuration or TLS identity',file=sys.stderr)
        raise SystemExit(3)
    print('verified encrypted recovery set, credential bindings, secret provider and TLS key pair')
