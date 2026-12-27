"""Detached signatures on operator evidence. Only parse the verified bytes."""
import json
from pathlib import Path
import re
import subprocess

if __package__:
    from .release import require
else:
    from release import require


def checked_file(path, limit):
    path=Path(path)
    require(path.is_file() and path.resolve()==path and 0<path.stat().st_size<=limit,
            'missing, linked or oversized record')
    with path.open('rb') as f:
        data=f.read(limit+1)
    require(0<len(data)<=limit,'invalid evidence length')
    return data


def public_identity(path):
    raw=checked_file(path,65536)
    result=subprocess.run(['openssl','pkey','-pubin','-outform','DER'],
                          input=raw,capture_output=True,timeout=10)
    require(result.returncode==0 and result.stdout,'invalid review public key')
    return result.stdout


def verified_bytes(path,signature,public_key):
    data=checked_file(path,4*1024*1024)
    checked_file(signature,65536)
    checked_file(public_key,65536)
    result=subprocess.run(['openssl','dgst','-sha256','-verify',public_key,'-signature',signature],
                          input=data,capture_output=True,timeout=20)
    require(result.returncode==0,'evidence failed signature verification')
    return data


def record(raw):
    def unique(pairs):
        result=dict(pairs)
        require(len(result)==len(pairs),'duplicate evidence fields')
        return result
    def bad(_):
        require(False,'invalid JSON number')
    result=json.loads(raw,object_pairs_hook=unique,parse_constant=bad)
    require(type(result) is dict,'invalid evidence format')
    return result


def reviewers(operator,reviewer):
    require(all(isinstance(p,str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{2,63}',p)
                for p in (operator,reviewer)) and operator.casefold()!=reviewer.casefold(),
            'independent review required')
