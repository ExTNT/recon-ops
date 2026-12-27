"""Run the standard profile rules on isolated loopback with a real API and DB."""
from contextlib import ExitStack
from datetime import datetime,timezone
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import yaml


def stamp(message):
    print(datetime.now(timezone.utc).isoformat(timespec='seconds'),message,flush=True)


def docker(*args,timeout=25):
    return subprocess.check_output(['docker',*args],text=True,timeout=timeout).strip()


def fetch(container,path):
    try:
        return json.loads(docker('exec',container,'wget','-q','-T','3','-O','-','http://127.0.0.1:'+path,timeout=6))
    except (subprocess.CalledProcessError,subprocess.TimeoutExpired,json.JSONDecodeError):
        return None


def until(prom,am,healthy,*,read=fetch,timeout=195):
    deadline=time.monotonic()+timeout
    last=None
    while time.monotonic()<deadline:
        targets=read(prom,'9090/api/v1/query?query=up')
        events=read(am,'9093/api/v2/alerts')
        if not targets or not isinstance(events,list) or targets.get('status')!='success':
            time.sleep(3)
            continue
        up=[item['value'][1] for item in targets['data']['result']
            if item['metric'].get('job')=='recon' and item['metric'].get('instance')=='api:8080']
        firing=[a for a in events if a['labels'].get('alertname')=='ApiDown' and
                a['labels'].get('instance')=='api:8080' and a['status']['state']=='active']
        state=up,len(firing)
        if last!=state:
            stamp(f'up={up}, active ApiDown alerts in Alertmanager={len(firing)}')
            last=state
        if not healthy and state==(['0'],1):
            return
        if healthy and state==(['1'],0):
            metrics=read(prom,'9090/api/v1/query?query=recon_queue_depth')
            if metrics and any(i['metric'].get('job')=='recon' and i['value'][1]=='0'
                               for i in metrics['data']['result']):
                return
        time.sleep(4)
    raise SystemExit('did not observe expected Prometheus and Alertmanager transition')


def remove(container):
    subprocess.run(['docker','rm','-vf',container],stdout=subprocess.DEVNULL,timeout=25,check=True)


def test(db,base,version,instance,app_env):
    if not (re.fullmatch('[a-f0-9]{64}',db) and re.fullmatch('localhost/recon(-qa)?',base)
            and re.fullmatch('[a-zA-Z0-9_.-]+',version)
            and docker('inspect','-f','{{.HostConfig.NetworkMode}}',db)=='none'):
        raise SystemExit('isolated DB container required')
    flags=['--pull','never','--cap-drop','ALL','--read-only','--security-opt','no-new-privileges',
           '--network','container:'+db,'--user','10001:10001','--tmpfs','/tmp:uid=10001,gid=10001,mode=0700,size=512m']
    manifest=Path('deploy/k3s/overlays/standard/monitor.yaml')
    docs=list(yaml.safe_load_all(manifest.read_text()))
    config=Path('deploy/monitoring').resolve()
    if docs[0]['data']!={p.name:p.read_text() for p in config.glob('*.yml')}:
        raise SystemExit('deployed configuration drift')
    options={d['metadata']['name']:d['spec']['template']['spec']['containers'][0]['args']
             for d in docs if d['kind']=='Deployment'}
    common=[*flags,'--mount',f'type=bind,source={config},target=/config,readonly']
    with ExitStack() as stack:
        def start(*args):
            cid=docker('run','-d',*args)
            stack.callback(remove,cid)
            return cid
        am=start(*common,base+'/alertmanager:'+version,*options['alertmanager'])
        prom=start(*common,base+'/prometheus:'+version,*options['prometheus'])
        print(docker('exec',am,'amtool','check-config','/config/alertmanager.yml'),flush=True)
        print(docker('exec',prom,'promtool','check','config','/config/prometheus.yml'),flush=True)
        stamp('deployed monitor configuration, no listener on api:8080')
        until(prom,am,False)
        stamp('starting Go API with migrated PostgreSQL')
        start(*flags,'-e','RECON_INSTANCE='+instance,'-e','RECON_ADDR=127.0.0.1:8080','--env-file',app_env,
              base+'/engine:'+version,'api')
        until(prom,am,True)
        stamp('PASS standard scrape, active ApiDown, resolution and current queue depth')


if __name__=='__main__':
    test(*sys.argv[1:])
