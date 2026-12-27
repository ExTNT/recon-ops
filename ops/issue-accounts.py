#!/usr/bin/env python3
"""Issue separately encrypted handoff envelopes. Never sends or prints passwords."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess


def prepare(roster, enroll=False):
    allowed={'ADMIN','OPS','HANDLER','REVIEWER','RECIPIENT','AUDITOR','SOURCE_A','SOURCE_B'}
    mode=roster['mode']
    if mode not in ('TEST','SHADOW','PRODUCTION') or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{2,63}',roster['scope_id']):
        raise ValueError('invalid scope or mode')
    seen=set()
    recipients={}
    users=[]
    for user in roster['users']:
        name=user['username']
        person=user['person']
        recipient=user['age_recipient']
        if not all(re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{2,63}',s) for s in (name,person)) or name in seen:
            raise ValueError('invalid or duplicate account')
        if not re.fullmatch('age1[a-z0-9]{58}',recipient) or recipient in recipients and recipients[recipient]!=person:
            raise ValueError('invalid or shared recipient')
        roles=user['roles']
        if not isinstance(roles,list) or bool(roles)==enroll or not set(roles)<=allowed or len(set(roles))!=len(roles):
            raise ValueError('invalid role')
        if mode=='SHADOW' and 'RECIPIENT' in roles:
            raise ValueError('shadow recipient')
        seen.add(name)
        recipients[recipient]=person
        users.append(dict(username=name,person=person,roles=roles,password=secrets.token_urlsafe(24)))
    if enroll and len(users)!=1:
        raise ValueError('enroll exactly one identity without any roles')
    if not enroll and not any(a['person'].casefold()!=r['person'].casefold() and 'ADMIN' in a['roles'] and 'REVIEWER' in r['roles']
               for a in users for r in users):
        raise ValueError('independent administrator and reviewer required')
    return dict(scope_id=roster['scope_id'],mode=mode,users=users)


def main():
    parser=argparse.ArgumentParser()
    action=parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--create',metavar='INSTANCE')
    action.add_argument('--enroll',metavar='INSTANCE')
    parser.add_argument('--roster',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if os.geteuid()!=0 or Path('/etc/recon/instance').read_text().strip()!=(args.create or args.enroll):
        raise SystemExit('BLOCKED installed instance and root required')
    st=args.roster.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_mode & 0o077:
        raise SystemExit('BLOCKED protected roster required')
    out=args.output
    parent=out.parent.stat()
    if not out.is_absolute() or out.resolve()!=out or parent.st_uid!=0 or parent.st_mode & 0o077:
        raise SystemExit('BLOCKED new directory under a root-only path required')
    os.umask(0o077)
    roster=json.loads(args.roster.read_text())
    data=prepare(roster,enroll=bool(args.enroll))
    out.mkdir(mode=0o700)
    for u,r in zip(data['users'],roster['users'],strict=True):
        subprocess.run(['age','-r',r['age_recipient'],'-o',out/(u['username']+'.age')],
                       input=json.dumps(u|{'scope_id':data['scope_id']}).encode(),check=True)
    name='enroll.json' if args.enroll else 'bootstrap.json'
    with (out/name).open('x') as f:
        json.dump(data,f)
        f.flush()
        os.fsync(f.fileno())
    print('Encrypted per-user envelopes ready. No external delivery performed.')


if __name__=='__main__':
    main()
