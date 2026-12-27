"""Regenerate checked-in Kustomize sources. I/O is confined to deploy/k3s."""
from pathlib import Path
import yaml

DEPLOY = Path(__file__).resolve().parents[1] / 'deploy'
BASE = DEPLOY / 'k3s/base'
volumes = [r.split() for r in (DEPLOY / 'storage/volumes.tsv').read_text().splitlines()]
files = []


class Plain(yaml.SafeDumper):
    def ignore_aliases(self, data):
        return True


def write(path, *docs):
    (BASE / path).write_text(yaml.dump_all(docs, Dumper=Plain, sort_keys=False))
    if not path.startswith('../') and path != 'kustomization.yaml':
        files.append(path)


def obj(kind, name, spec=None, version='v1', **extra):
    doc = dict(apiVersion=version, kind=kind, metadata={'name': name}, **extra)
    if spec is not None:
        doc['spec'] = spec
    return doc


def select(*names):
    return {'matchExpressions': [dict(key='app', operator='In', values=list(names))]}


def service(name, port, headless=False):
    return obj('Service', name + ('-internal' if headless else ''),
               dict(selector={'app': name}, ports=[{'port': port}],
                    **({'clusterIP': 'None'} if headless else {})))


def net(name, target, direction, other, port):
    rule, peers = ('ingress', 'from') if direction == 'Ingress' else ('egress', 'to')
    return obj('NetworkPolicy', name,
               {'podSelector': select(*target), 'policyTypes': [direction],
                rule: [{peers: [{'podSelector': select(*other)}], 'ports': [{'port': port}]}]},
               'networking.k8s.io/v1')


apps = ['migrate', 'scan', 'api', 'worker', 'dispatch']
networks = [
    obj('NetworkPolicy', 'default-deny', {'podSelector': {}, 'policyTypes': ['Ingress', 'Egress']},
        'networking.k8s.io/v1'),
    obj('NetworkPolicy', 'dns', {'podSelector': {}, 'policyTypes': ['Egress'],
        'egress': [{'to': [{'namespaceSelector': {'matchLabels': {'kubernetes.io/metadata.name': 'kube-system'}},
                            'podSelector': {'matchLabels': {'k8s-app': 'kube-dns'}}}],
                    'ports': [dict(protocol=p, port=53) for p in ('TCP','UDP')]}]}, 'networking.k8s.io/v1')]
for src, dst, port in [(apps, 'db', 5432), (['portal','prometheus'], 'api', 8080),
                       (['prometheus'], 'alertmanager', 9093)]:
    networks += [net('to-'+dst, src, 'Egress', [dst], port), net('allow-'+dst, [dst], 'Ingress', src, port)]
ns = obj('Namespace', 'recon')
ns['metadata']['labels'] = {'pod-security.kubernetes.io/enforce': 'restricted'}
write('platform/access.yaml', ns, obj('ServiceAccount','recon',automountServiceAccountToken=False),
      obj('ConfigMap','runtime',data=dict(RECON_INSTANCE='instance-var', RECON_ROOT='/srv/recon',
          RECON_ADDR=':8080', RECON_PROFILE='compact')), *networks)
storage = [obj('StorageClass','recon-local',version='storage.k8s.io/v1',
               provisioner='kubernetes.io/no-provisioner',volumeBindingMode='WaitForFirstConsumer',
               reclaimPolicy='Retain')]
for name,path,_,uid,size in volumes:
    cfg = dict(accessModes=['ReadWriteOnce'], storageClassName='recon-local')
    storage += [obj('PersistentVolume','recon-'+name, dict(**cfg,capacity={'storage': size},
        local={'path': path},persistentVolumeReclaimPolicy='Retain',
        claimRef={'namespace':'recon', 'name':name},
        nodeAffinity={'required': {'nodeSelectorTerms': [select('node-var')]}})),
        obj('PersistentVolumeClaim',name,dict(**cfg,volumeName='recon-'+name,
                                               resources={'requests':{'storage':size}}))]
    storage[-2]['spec']['nodeAffinity']['required']['nodeSelectorTerms'][0]['matchExpressions'][0]['key']='kubernetes.io/hostname'
write('platform/storage.yaml', *storage)

mounts = {'api': {'uploads':False,'reports':True}, 'worker':{'archive':True,'reports':False,'work':False},
          'dispatch':{'reports':True}, 'scan':{'inbox':True,'uploads':True,'archive':False,'work':False},
          'db':{'pgdata':False,'backup':False}}
limits = dict(db='1536Mi', api='512Mi', worker='1536Mi', scan='768Mi', portal='768Mi',
              migrate='256Mi', dispatch='256Mi', prometheus='768Mi', alertmanager='128Mi')


def secret(key, store):
    return dict(name=key, valueFrom={'secretKeyRef':dict(name=store,key=key)})


def workload(name):
    uid = 999 if name=='db' else 10001
    image = 'engine' if name in apps else name
    security = dict(allowPrivilegeEscalation=False, readOnlyRootFilesystem=True,capabilities={'drop':['ALL']})
    mnt = [dict(name='tmp',mountPath='/tmp')]
    vols = [dict(name='tmp',emptyDir={'sizeLimit':'512Mi'})]
    for n,path,*_ in volumes:
        if n in mounts.get(name,{}):
            mnt.append(dict(name=n,mountPath=path,readOnly=mounts[name][n]))
            vols.append(dict(name=n,persistentVolumeClaim={'claimName':n}))
    c = dict(name=name,image='localhost/recon/'+image+':release-var',imagePullPolicy='Never',
             securityContext=security, volumeMounts=mnt, resources={'limits':dict(cpu='2',memory=limits[name]),
                            'requests':dict(cpu='100m',memory='128Mi')})
    if name in apps:
        c.update(args=[name]+(['--init'] if name=='migrate' else []),
                 envFrom=[{'configMapRef':{'name':'runtime'}}],
                 env=[secret('RECON_DSN', 'migration' if name=='migrate' else 'application')])
    if name in ['api','portal','worker','dispatch']:
        c['livenessProbe'] = {'httpGet':dict(path='/ops/healthz' if name=='portal' else '/healthz',port=8080)}
        c['readinessProbe'] = {'httpGet':dict(path='/ops/readyz' if name=='portal' else '/readyz',port=8080)}
        c['startupProbe'] = dict(**c['livenessProbe'],failureThreshold=60,periodSeconds=2)
    if name=='db':
        mnt.append(dict(name='run',mountPath='/var/run/postgresql'))
        vols.append(dict(name='run',emptyDir={'sizeLimit':'16Mi'}))
        c['envFrom'] = [{'secretRef':{'name':'database'}},{'configMapRef':{'name':'runtime'}}]
        c['args'] = ['postgres','-c','archive_mode=on','-c',
                     'archive_command=pgbackrest --stanza=recon archive-push %p','-c','archive_timeout=300s',
                     '-c','unix_socket_directories=/var/run/postgresql','-c','logging_collector=off',
                     '-c','shared_preload_libraries=pg_stat_statements','-c','track_io_timing=on']
        for probe in ('livenessProbe','readinessProbe','startupProbe'):
            c[probe] = {'exec':dict(command=['pg_isready','-U','postgres','-d','recon','-h','127.0.0.1']),
                        'failureThreshold':120 if probe=='startupProbe' else 6,'timeoutSeconds':5}
    if name=='portal':
        c['env']=[dict(name='RECON_API',value='http://api:8080')]
        for directory in ['work','logs']:
            mnt.append(dict(name=directory,mountPath='/usr/local/tomcat/'+directory))
            vols.append(dict(name=directory,emptyDir={'sizeLimit':'256Mi'}))
    if name in ['prometheus','alertmanager']:
        mnt.append(dict(name='config',mountPath='/config',readOnly=True))
        vols.append(dict(name='config',configMap={'name':'monitoring'}))
        c['args']=['--config.file=/config/'+name+'.yml'] + (
            ['--storage.tsdb.path=/tmp/tsdb','--storage.tsdb.retention.time=24h','--storage.tsdb.retention.size=400MB']
            if name=='prometheus' else ['--storage.path=/tmp/am','--cluster.listen-address='])
    spec = dict(serviceAccountName='recon',automountServiceAccountToken=False,
                securityContext=dict(runAsNonRoot=True,runAsUser=uid,runAsGroup=uid,seccompProfile={'type':'RuntimeDefault'}),
                containers=[c],volumes=vols,terminationGracePeriodSeconds=90)
    labels = dict(app=name)
    template = dict(metadata=dict(labels=labels),spec=spec)
    if name in ['scan','migrate']:
        spec['restartPolicy']='Never'
        job = dict(template=template,backoffLimit=1,activeDeadlineSeconds=1800)
        if name=='migrate': return obj('Job',name,job,'batch/v1')
        return obj('CronJob',name,dict(schedule='*/2 * * * *',timeZone='Asia/Shanghai',suspend=True,
            concurrencyPolicy='Forbid',startingDeadlineSeconds=110,successfulJobsHistoryLimit=2,
            failedJobsHistoryLimit=4,jobTemplate=dict(spec=job)),'batch/v1')
    base = dict(template=template,selector=dict(matchLabels=labels),replicas=0 if name in ['worker','dispatch'] else 1)
    if name=='db': return obj('StatefulSet',name,dict(**base,serviceName='db-internal'),'apps/v1')
    return obj('Deployment',name,dict(**base,strategy={'type':'Recreate'}),'apps/v1')


write('db/database.yaml',service('db',5432,True),service('db',5432),workload('db'),workload('migrate'))
write('scan/scan.yaml',workload('scan'))
write('app/services.yaml', service('portal',8080),service('api',8080),*[workload(n) for n in ('portal','api','worker','dispatch')])
k = dict(apiVersion='kustomize.config.k8s.io/v1beta1',kind='Kustomization',namespace='recon')
write('kustomization.yaml',dict(**k,resources=files))
write('../overlays/compact/kustomization.yaml',dict(**k,resources=['../../base']))
write('../overlays/standard/monitor.yaml',obj('ConfigMap','monitoring',
     data={p.name:p.read_text() for p in sorted((DEPLOY/'monitoring').glob('*.yml'))}),
     service('alertmanager',9093),workload('alertmanager'),workload('prometheus'))
write('../overlays/standard/kustomization.yaml',dict(**k,resources=['../../base','monitor.yaml'],
      patches=[{'target':{'kind':'ConfigMap','name':'runtime'},'patch':'- op: replace\n  path: /data/RECON_PROFILE\n  value: standard'}]+[
         {'target':{'kind':kind,'name':name},'patch':'- op: replace\n  path: /spec/template/spec/containers/0/resources/limits/memory\n  value: 3Gi'}
         for kind,name in [('Deployment','worker'),('StatefulSet','db')]]))
