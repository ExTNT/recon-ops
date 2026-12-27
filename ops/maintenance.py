import sys
import re
import yaml
job=yaml.safe_load(sys.stdin)
action=sys.argv[1]
if action not in ('freeze','open','status','bootstrap','rotate'):
    raise SystemExit(2)
job['metadata'].pop('name')
job['metadata']['generateName']='maintenance-'+action+'-'
job['spec'].update(backoffLimit=0,ttlSecondsAfterFinished=86400)
pod=job['spec']['template']['spec']
container=pod['containers'][0]
if action in ('bootstrap','rotate'):
    pod['securityContext']['fsGroup']=10001
    pod['volumes'].append({'name':'accounts','secret':{'secretName':action,'defaultMode':0o440}})
    container['volumeMounts'].append(dict(name='accounts',mountPath='/accounts',readOnly=True))
    if action=='rotate':
        if not re.fullmatch('[a-zA-Z0-9_-]{3,64}',sys.argv[2]):
            raise SystemExit(2)
        container['args']=['rotate',sys.argv[2],'/accounts/password']
    else:
        container['args']=['bootstrap','--config','/accounts/bootstrap.json']
else:
    container['args']=['gate',action]
    if action=='open':
        if len(sys.argv)!=3 or not re.fullmatch('[a-f0-9]{64}',sys.argv[2]):
            raise SystemExit('BLOCKED reviewed gate state required')
        container['args'].append(sys.argv[2])
yaml.safe_dump(job,sys.stdout)
