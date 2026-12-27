"""Render strictly from Kustomize output, no cluster lookup or credentials."""
import argparse
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import sys

import yaml

p = argparse.ArgumentParser()
p.add_argument('profile', choices=['compact', 'standard'])
p.add_argument('node', type=lambda s: re.fullmatch('[a-z0-9][a-z0-9.-]{0,251}[a-z0-9]|[a-z0-9]', s)[0])
p.add_argument('instance', type=lambda s: re.fullmatch('[a-zA-Z0-9_-]{3,64}', s)[0])
p.add_argument('version', type=lambda s: re.fullmatch('[0-9]+[.][0-9]+[.][0-9]+(?:-[a-zA-Z0-9.-]+)?', s)[0])
p.add_argument('--stage', choices=['platform','database','migration','application','all'],default='all')
p.add_argument('--upgrade', action='store_true')
args = p.parse_args()
root = Path(__file__).resolve().parents[1]
executable = ['kubectl'] if shutil.which('kubectl') else ['/usr/local/bin/k3s','kubectl']
raw = subprocess.check_output(executable+['kustomize',root/'deploy/k3s/overlays'/args.profile], text=True)
raw = raw.replace('release-var', args.version)
# Local PersistentVolumes are relabeled at Pod start. All processes that
# legitimately share an application file tree need the same MCS level, even
# for the next scanner Job or after a restart. Keep DB, maintenance, web and
# monitoring workloads on separate runtime-assigned levels.
categories = hashlib.sha256(("recon-shared-v1/" + args.instance).encode()).digest()
shared_level = "s0:" + ",".join("c"+str(256*n+categories[n]) for n in range(3))
result = []
for doc in yaml.safe_load_all(raw):
    kind, name = doc['kind'],doc['metadata']['name']
    stage = 'platform'
    if kind=='PersistentVolume':
        doc['spec']['nodeAffinity']['required']['nodeSelectorTerms'][0]['matchExpressions'][0]['values']=[args.node]
    if kind=='ConfigMap' and name=='runtime':
        doc['data']['RECON_INSTANCE']=args.instance
    if kind=='StatefulSet':
        stage='database'
    if kind=='Job':
        stage='migration'
        doc['metadata']['name']='migrate-'+args.version.replace('.','-')
        if args.upgrade:
            doc['spec']['template']['spec']['containers'][0]['args']=['migrate']
    if kind in ['Deployment','CronJob']:
        stage='application'
    if (kind,name) in {("Deployment","api"), ("Deployment","worker"), ("Deployment","dispatch"), ("CronJob","scan")}:
        controller = doc["spec"]
        if kind == "CronJob":
            controller = controller["jobTemplate"]["spec"]
        controller["template"]["spec"]["securityContext"]["seLinuxOptions"] = {"level":shared_level}
    if args.stage in [stage,'all']:
        result.append(doc)
yaml.safe_dump_all(result,sys.stdout,sort_keys=False)
