import re
import subprocess
import sys
import yaml

profile = sys.argv[1]
docs = list(yaml.safe_load_all(sys.stdin))
resources = {(d['kind'],d['metadata']['name']):d for d in docs}
assert len(resources) == len(docs)
assert resources['ConfigMap','runtime']['data']['RECON_INSTANCE']=='sample-inventory'
assert resources['ConfigMap','runtime']['data']['RECON_PROFILE']==profile
assert resources['StorageClass','recon-local']['volumeBindingMode']=='WaitForFirstConsumer'
secret_names = {'application','migration','database'}


def check_rollout(target, container):
    seconds = int(subprocess.check_output(
        ['bash', '-c', 'source ops/common.sh; rollout_seconds "$1"', 'check', target]))
    assert seconds > 0, target
    if target in ('deployment/prometheus','deployment/alertmanager'):
        assert seconds == 120
        return
    # Allow a sandbox setup interval, the full startup window and two
    # readiness checks. The site recovery stopwatch is independent.
    startup,ready = container['startupProbe'],container['readinessProbe']
    def interval(probe):
        return max(probe.get('periodSeconds',10),probe.get('timeoutSeconds',1))
    window = startup.get('initialDelaySeconds',0)+startup.get('failureThreshold',3)*interval(startup)
    minimum = 30+window+ready.get('initialDelaySeconds',0)+2*interval(ready)
    assert minimum <= seconds <= window+60, (target, minimum, seconds)
    print(profile, target, 'startup window', window, 'rollout bound', seconds)


pods = {}
for (kind,name),d in resources.items():
    if kind=='PersistentVolume':
        s=d['spec']
        assert s['persistentVolumeReclaimPolicy']=='Retain'
        assert s['nodeAffinity']['required']['nodeSelectorTerms'][0]['matchExpressions'][0]['values']==['test-host']
        assert resources['PersistentVolumeClaim', s['claimRef']['name']]['spec']['volumeName']==name
    if kind=='NetworkPolicy' and name=='allow-db':
        policy=d['spec']['ingress'][0]['from'][0]
        assert 'portal' not in policy['podSelector']['matchExpressions'][0]['values']
    if kind not in ['CronJob','Deployment','Job','StatefulSet']: continue
    s=d['spec']
    if kind=='CronJob':
        assert s['schedule']=='*/2 * * * *' and s['suspend'] and s['concurrencyPolicy']=='Forbid'
        assert s['timeZone']=='Asia/Shanghai'
        s=s['jobTemplate']['spec']
    if name in ('dispatch','worker'): assert s['replicas']==0
    pod=s['template']['spec']
    app=s['template']['metadata']['labels']['app']
    pods[app]=pod
    assert not pod['automountServiceAccountToken'] and pod['securityContext']['runAsNonRoot']
    volumes={v['name']:v for v in pod['volumes']}
    for c in pod['containers']:
        if kind in ('Deployment','StatefulSet'):
            check_rollout(kind.lower()+'/'+name,c)
        assert c['securityContext']['readOnlyRootFilesystem']
        assert c['image'].endswith(':1.0.0-rc.1') and c['imagePullPolicy']=='Never'
        for m in c['volumeMounts']:
            v=volumes[m['name']]
            if 'persistentVolumeClaim' in v: assert ('PersistentVolumeClaim',v['persistentVolumeClaim']['claimName']) in resources
            if 'configMap' in v: assert ('ConfigMap',v['configMap']['name']) in resources
            if m['name']=='reports' and app!='worker': assert m['readOnly']
        for e in c.get('env',[]):
            if 'valueFrom' in e: assert e['valueFrom']['secretKeyRef']['name'] in secret_names
        for e in c.get('envFrom',[]):
            if 'secretRef' in e: assert e['secretRef']['name'] in secret_names
            else: assert ('ConfigMap',e['configMapRef']['name']) in resources
levels = {pods[n]["securityContext"]["seLinuxOptions"]["level"] for n in ("api","worker","dispatch","scan")}
assert len(levels)==1 and re.fullmatch("s0:c[0-9]+,c[0-9]+,c[0-9]+", levels.pop())
assert all("seLinuxOptions" not in pods[n]["securityContext"] for n in pods.keys()-{"api","worker","dispatch","scan"})
assert 'shared_preload_libraries=pg_stat_statements' in pods['db']['containers'][0]['args']
assert ('prometheus' in pods)==(profile=='standard')
assert {'api','worker','scan','dispatch','portal','db','migrate'}<=pods.keys()
for (kind,name),d in resources.items():
    if kind=='Service':
        assert d['spec']['selector']['app'] in pods
        assert 'type' not in d['spec']
assert ('NetworkPolicy','default-deny') in resources
print(profile,len(resources),'resources checked')
