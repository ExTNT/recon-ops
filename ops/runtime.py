"""Validate resolved templates and running image identities, without reading Kubernetes Secrets."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys

import yaml

from release import require
from workloads import job_state

ROOT = Path(__file__).resolve().parents[1]
HOST = Path("/etc/recon")
CONTROLLERS = {"Deployment", "StatefulSet", "CronJob"}
INVENTORY_RESOURCES = ("deployments", "statefulsets", "cronjobs", "jobs", "configmaps",
                       "services", "pods", "networkpolicies", "pvc", "pv", "serviceaccounts")


def read_inventory(client):
    """Read the Job objects as well as their Pods. Suspended Jobs may have no Pod."""
    try:
        raw = subprocess.check_output([*client, "--request-timeout=45s", "get",
                                       ",".join(INVENTORY_RESOURCES), "-o", "json"], timeout=60)
        data = json.loads(raw)
    except subprocess.TimeoutExpired:
        raise SystemExit("BLOCKED runtime inventory timed out after 60 seconds") from None
    except (OSError, subprocess.CalledProcessError, ValueError, RecursionError):
        raise SystemExit("BLOCKED cannot read runtime inventory") from None
    require(isinstance(data, dict) and data.get("kind") == "List"
            and isinstance(data.get("items"), list) and data["items"], "bad inventory list")
    return data["items"]


def running_work(actual, phase):
    visible = [obj for obj in actual if obj["kind"] == "Pod"
               and obj.get("status", {}).get("phase") not in ("Failed", "Succeeded")]
    pending = [obj for obj in actual if obj["kind"] == "Job" and job_state(obj) == "Pending"]
    if phase in ("frozen", "prepared"):
        require(not pending, "unfinished Jobs during change")
        require(not any(p["metadata"].get("labels", {}).get("app") == "scan" or
                        any(r.get("kind") == "Job" for r in p["metadata"].get("ownerReferences", []))
                        for p in visible), "unfinished Job Pods during change")
    return visible, pending


def identity(document):
    return document["kind"], document["metadata"]["name"]


def template(document):
    spec = document["spec"]
    if document["kind"] == "CronJob":
        spec = spec["jobTemplate"]["spec"]
    return spec["template"]["spec"]


def probe(value):
    if value is None:
        return None
    out = deepcopy(value)
    for key, default in (("timeoutSeconds",1), ("periodSeconds",10), ("failureThreshold",3),
                         ("successThreshold",1), ("initialDelaySeconds",0)):
        out.setdefault(key,default)
    if "httpGet" in out:
        out["httpGet"].setdefault("scheme","HTTP")
    return out


def volume_list(volumes):
    out = deepcopy(volumes)
    for mount in out:
        for source in ("configMap","secret"):
            if source in mount:
                mount[source].setdefault("defaultMode",0o644)
    return out


def mount_list(mounts):
    return [{"readOnly":False,**m} for m in mounts]


def policy(spec):
    out = deepcopy(spec)
    for direction in ("ingress","egress"):
        for rule in out.get(direction,[]):
            for port in rule.get("ports",[]):
                port.setdefault("protocol","TCP")
    return out


def bindings(document, lookup):
    kind, name = identity(document)
    live = lookup.get((kind,name),{})
    require(live.get("status",{}).get("phase") == "Bound" and
            not live.get("metadata",{}).get("deletionTimestamp"), name+" not bound")
    actual, expected = live["spec"], document["spec"]
    require(actual.get("volumeMode","Filesystem")=="Filesystem", name+" volume mode")
    for field, value in expected.items():
        if field == "claimRef":
            ref = actual.get("claimRef",{})
            pvc = lookup.get(("PersistentVolumeClaim",value["name"]),{})
            uid = pvc.get("metadata",{}).get("uid")
            require(uid and ref.get("uid")==uid and all(ref.get(k)==v for k,v in value.items()),
                    name+" claim identity")
        else:
            require(actual.get(field) == value, name+" "+field)


def check_container(spec, target, name, pins):
    for key in ("automountServiceAccountToken", "serviceAccountName", "securityContext"):
        require(spec.get(key) == target[key], f"{name} {key}")
    for flag in ("hostNetwork","hostPID","hostIPC","shareProcessNamespace"):
        require(not spec.get(flag), name+" "+flag)
    require(volume_list(spec.get("volumes",[]))==volume_list(target.get("volumes",[])), name+" volumes")
    require(len(spec["containers"]) == 1 and not spec.get("initContainers"), name+" containers")
    found, expected = spec["containers"][0], target["containers"][0]
    for key in ("name","image","imagePullPolicy","command","args","env","envFrom","securityContext"):
        require(found.get(key) == expected.get(key), f"{name} {key}")
    require(found.get("resources",{})==expected.get("resources",{}), name+" resources")
    require(mount_list(found.get("volumeMounts",[]))==mount_list(expected.get("volumeMounts",[])),
            name+" volume mounts")
    for field in ("livenessProbe","readinessProbe","startupProbe"):
        require(probe(found.get(field))==probe(expected.get(field)), name+" "+field)
    require(found["image"] in pins, name+" missing image pin")
    return found["image"]


def verify(desired, actual, pins, phase, nginx, metrics_ip):
    require(phase in ("frozen","prepared","active","observe"), "bad runtime phase")
    target = {identity(d):d for d in desired if d["kind"] in CONTROLLERS}
    deployed = {identity(d):d for d in actual if d["kind"] in CONTROLLERS}
    require(set(target) == set(deployed), "unexpected or missing controller")
    lookup = {identity(d):d for d in actual}
    require({identity(d) for d in actual if d["kind"]=="NetworkPolicy"}==
            {identity(d) for d in desired if d["kind"]=="NetworkPolicy"}, "unexpected network policies")
    for doc in desired:
        kind, name = identity(doc)
        if kind in ("PersistentVolume","PersistentVolumeClaim"):
            bindings(doc,lookup)
        if kind == "ServiceAccount":
            require(lookup.get((kind,name),{}).get("automountServiceAccountToken") is False,
                    "automount disabled "+name)
        if kind == "NetworkPolicy":
            require(policy(lookup[kind,name]["spec"]) == policy(doc["spec"]), "network policy "+name)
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
    visible, pending = running_work(actual, phase)
    for key, doc in target.items():
        kind, name = key
        controller = deployed[key]
        spec = controller["spec"]
        expected_spec = template(doc)
        tag = check_container(template(controller),expected_spec,name,pins)
        if kind=="CronJob":
            for field in ("schedule","timeZone","concurrencyPolicy","startingDeadlineSeconds",
                          "successfulJobsHistoryLimit","failedJobsHistoryLimit"):
                require(spec.get(field)==doc["spec"][field], "cron "+field)
            limits = doc["spec"]["jobTemplate"]["spec"]
            live = spec["jobTemplate"]["spec"]
            for field in ("activeDeadlineSeconds", "backoffLimit"):
                require(live.get(field)==limits[field], "cron "+field)
            if phase in ("frozen", "prepared"):
                require(not controller.get("status",{}).get("active"), "scan Jobs pending")
            for job in pending:
                pod = job["spec"]["template"]
                if pod["metadata"].get("labels",{}).get("app")=="scan":
                    check_container(pod["spec"],expected_spec,name,pins)
                    for field in ("activeDeadlineSeconds", "backoffLimit"):
                        require(job["spec"].get(field)==limits[field], "scan Job "+field)
            for pod in visible:
                if pod["metadata"].get("labels",{}).get("app")=="scan":
                    check_container(pod["spec"],expected_spec,name,pins)
                    for status in pod["status"].get("containerStatuses",[]):
                        require(not status.get("imageID") or status["imageID"]==pins[tag], "scan image digest")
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
    actual = read_inventory(["/usr/local/bin/k3s","kubectl","--kubeconfig=/etc/rancher/k3s/k3s.yaml",
                             "-n","recon"])
    count = verify(desired,actual,json.loads((ROOT/"images.lock.json").read_text()),
                   phase,(HOST/"nginx.conf").read_text(),Path("/etc/recon-metrics-ip").read_text().strip())
    print(f"runtime {version} {phase} verified {count} controllers, image IDs, volumes, policies, settings and local routing")


if __name__=="__main__":
    main(sys.argv[1])
