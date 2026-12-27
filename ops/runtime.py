"""Validate resolved templates and running image identities, without reading Kubernetes Secrets."""
import json
import os
from pathlib import Path
import subprocess
import sys

import yaml

from release import require

ROOT = Path(__file__).resolve().parents[1]
HOST = Path("/etc/recon")
CONTROLLERS = {"Deployment", "StatefulSet", "CronJob"}


def identity(document):
    return document["kind"], document["metadata"]["name"]


def template(document):
    spec = document["spec"]
    if document["kind"] == "CronJob":
        spec = spec["jobTemplate"]["spec"]
    return spec["template"]["spec"]


def check_container(spec, target, name, pins):
    for key in ("automountServiceAccountToken", "serviceAccountName", "securityContext"):
        require(spec.get(key) == target[key], f"{name} {key}")
    require(len(spec["containers"]) == 1 and not spec.get("initContainers"), name+" containers")
    found, expected = spec["containers"][0], target["containers"][0]
    for key in ("name","image","imagePullPolicy","command","args","env","envFrom","securityContext"):
        require(found.get(key) == expected.get(key), f"{name} {key}")
    require(found["image"] in pins, name+" missing image pin")
    return found["image"]


def verify(desired, actual, pins, phase, nginx, metrics_ip):
    require(phase in ("frozen","prepared","active","observe"), "bad runtime phase")
    target = {identity(d):d for d in desired if d["kind"] in CONTROLLERS}
    deployed = {identity(d):d for d in actual if d["kind"] in CONTROLLERS}
    require(set(target) == set(deployed), "unexpected or missing controller")
    lookup = {identity(d):d for d in actual}
    for doc in desired:
        kind, name = identity(doc)
        if kind == "ConfigMap":
            require(lookup.get((kind,name),{}).get("data") == doc["data"], "config map "+name)
        if kind == "Service":
            service = lookup.get((kind,name),{}).get("spec",{})
            require(service.get("selector") == doc["spec"]["selector"] and
                    service.get("type") == "ClusterIP" and not service.get("externalIPs"), "service "+name)
            require([p["port"] for p in service["ports"]] == [p["port"] for p in doc["spec"]["ports"]]
                    and all(p["targetPort"]==p["port"] for p in service["ports"]), "service ports "+name)
    require(lookup["Service","api"]["spec"]["clusterIP"] == metrics_ip, "stale metrics address")
    portal = lookup["Service","portal"]["spec"]["clusterIP"]
    source = (ROOT/"deploy/nginx/recon.conf").read_text()
    expected = source.replace("@IP@",portal).replace("@TLS@","/etc/recon").replace("@STATE@","/var/lib/recon/nginx")
    require(nginx == expected, "stale nginx upstream or configuration")
    visible = [obj for obj in actual if obj["kind"]=="Pod"
               and obj["status"].get("phase") not in ("Failed","Succeeded")]
    for key, doc in target.items():
        kind, name = key
        controller = deployed[key]
        spec = controller["spec"]
        expected_spec = template(doc)
        tag = check_container(template(controller),expected_spec,name,pins)
        if kind=="CronJob":
            for field in ("schedule","timeZone","concurrencyPolicy","startingDeadlineSeconds"):
                require(spec.get(field)==doc["spec"][field], "cron "+field)
            if phase!="observe":
                require(spec.get("suspend") is (phase!="active"), "scan suspension")
            continue
        count = spec["replicas"]
        if name in ("worker","dispatch"):
            require(count in (0,1) and (phase=="observe" or count==int(phase!="frozen")), "replicas "+name)
        else:
            require(count==1, "replicas "+name)
        running = [p for p in visible if p["metadata"].get("labels",{}).get("app")==name]
        require(len(running)==count, "pod count "+name)
        for pod in running:
            require(not pod["metadata"].get("deletionTimestamp"), "terminating "+name)
            # containerd may display an earlier alias in status.image if two
            # release tags refer to identical bytes. Check the requested tag
            # on the Pod and the actual immutable imageID on the container.
            check_container(pod["spec"],expected_spec,name,pins)
            statuses = pod["status"].get("containerStatuses",[])
            require(len(statuses)==1 and statuses[0].get("ready") and statuses[0]["name"]==name
                    and statuses[0]["imageID"]==pins[tag], "not Ready or wrong image digest "+name)
    return len(target)


def main(phase):
    require(os.geteuid()==0, "host administration required")
    profile,node,instance = ((HOST/key).read_text().strip() for key in ("profile","node","instance"))
    version = (ROOT/"version").read_text().strip()
    desired = list(yaml.safe_load_all(subprocess.check_output(
        [sys.executable,ROOT/"ops/render.py",profile,node,instance,version],text=True,timeout=90)))
    raw = subprocess.check_output(["/usr/local/bin/k3s","kubectl","--kubeconfig=/etc/rancher/k3s/k3s.yaml",
        "-n","recon","--request-timeout=45s","get","deployments,statefulsets,cronjobs,configmaps,services,pods",
        "-o","json"], timeout=60)
    count = verify(desired,json.loads(raw)["items"],json.loads((ROOT/"images.lock.json").read_text()),
                   phase,(HOST/"nginx.conf").read_text(),Path("/etc/recon-metrics-ip").read_text().strip())
    print(f"runtime {version} {phase} verified {count} controllers, active image IDs, settings and local routing")


if __name__=="__main__":
    main(sys.argv[1])
