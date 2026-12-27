"""Exercise the installed identity procedures on a migrated, ephemeral TEST guest."""
import json
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.error import HTTPError

from run import log, output, require, run, tunnel


def validate(keys,instance,new=None):
    require(re.fullmatch(r'lab_check_[0-9a-f]{12}',instance) and keys['instance']==instance and
            keys['mode']=='TEST' and keys['scope_id']=='TEST01' and keys['environment']=='isolated'
            and keys['confirm']=='RUN-ISOLATED-E2E','only the disposable TEST roster is allowed')
    if new is not None:
        require(new['roles']==[] and new['username']=='qa_newhire' and new['person']=='qa_person'
                and new['scope_id']=='TEST01','unexpected enrolled person')


def denied(call):
    try:
        call()
    except HTTPError as exc:
        require(exc.code==401, 'wrong authorization response')
        exc.close()
        return
    raise SystemExit('FAIL inactive identity or revoked session accepted')


def check_account(instance, guest):
    from reboot import Session
    keys=json.loads(Path('seed/e2e.json').read_bytes())
    validate(keys,instance)
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder, tunnel():
        key=Path(folder)/'account.agekey'
        run('age-keygen','-o',key,stderr=subprocess.PIPE)
        pub=output('age-keygen','-y',key)
        require(re.fullmatch(r'age1[a-z0-9]{58}',pub),'test account recipient')

        def receive(action):
            raw=guest(action,pub,stdout=subprocess.PIPE).stdout
            require(0<len(raw)<4096 and raw.startswith(b'age-encryption.org/v1\n'),'invalid account envelope')
            return run('age','-d','-i',key,input=raw,stdout=subprocess.PIPE).stdout

        new=json.loads(receive('enroll'))
        validate(keys,instance,new)
        password=new.pop('password')

        def login(value):
            return Session(keys|{'users':[new|{'roles':['AUDITOR'],'password':value}]},'AUDITOR')

        def read(client):
            state=client.get('dashboard?scope_id=TEST01')
            require(state['instance_id']==instance and state['mode']=='TEST','wrong service')

        def grant(enabled):
            draft=admin.get('config-versions',dict(scope_id='TEST01',reason='TEST isolated account',
                grant=dict(username=new['username'],role='AUDITOR',enabled=enabled)))
            if enabled:
                denied(lambda:login(password))
            result=reviewer.get('config-versions/'+str(draft['id'])+'/approve',
                dict(scope_id='TEST01',version=draft['version'],reason='independent TEST review'))
            require(result['state']=='APPROVED','grant not approved')

        admin=Session(keys,'ADMIN')
        reviewer=Session(keys,'REVIEWER')
        denied(lambda:login(password))
        grant(True)
        initial=login(password)
        read(initial)
        rotated=receive('rotate').decode('ascii')
        require(rotated!=password and re.fullmatch(r'[a-zA-Z0-9_-]{32,64}',rotated),'rotation')
        denied(lambda:read(initial))
        denied(lambda:login(password))
        updated=login(rotated)
        read(updated)
        grant(False)
        denied(lambda:read(updated))
        denied(lambda:login(rotated))
        guest('revoked')
        log('HTTPS denial before grant, independent approval, rotation, old session and final grant revocation verified')
