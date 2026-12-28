import sys
import re
import yaml
job=yaml.safe_load(sys.stdin)
action=sys.argv[1]
if action not in ('freeze','open','status','bootstrap','enroll','rotate'):
    raise SystemExit(2)
job['metadata'].pop('name')
job['spec'].update(backoffLimit=0,ttlSecondsAfterFinished=86400)
pod=job['spec']['template']['spec']
container=pod['containers'][0]
if action in ('bootstrap','enroll','rotate'):
    if len(sys.argv)!=(4 if action=='rotate' else 3) or not re.fullmatch('maintenance-'+action+'-[a-f0-9]{32}',sys.argv[2]):
        raise SystemExit('BLOCKED one-time secret required')
    # The random one-use name also identifies the Job when its create
    # response is lost. Secret and Job are different Kubernetes resources.
    job['metadata']['name']=sys.argv[2]
    pod['securityContext']['fsGroup']=10001
    pod['volumes'].append({'name':'accounts','secret':{'secretName':sys.argv[2],'defaultMode':0o440}})
    container['volumeMounts'].append(dict(name='accounts',mountPath='/accounts',readOnly=True))
    if action=='rotate':
        if not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{2,63}',sys.argv[3]):
            raise SystemExit(2)
        container['args']=['rotate',sys.argv[3],'/accounts/password']
    else:
        container['args']=[action,'--config','/accounts/'+action+'.json']
else:
    job['metadata']['generateName']='maintenance-'+action+'-'
    container['args']=['gate',action]
    if action=='open':
        if (len(sys.argv)!=4 or not re.fullmatch('[a-f0-9]{64}',sys.argv[2])
                or not re.fullmatch('[1-9][0-9]{0,11}',sys.argv[3])):
            raise SystemExit('BLOCKED reviewed gate state and expiry required')
        container['args'].extend(sys.argv[2:4])
yaml.safe_dump(job,sys.stdout)
