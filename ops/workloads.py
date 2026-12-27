"""Classify recon Jobs without retaining Pod templates, arguments or environment."""
from datetime import datetime, timezone
import json
import re
import sys


def checked(test):
    if not test:
        raise ValueError('invalid workload inventory')


def count(value):
    checked(type(value) is int and value >= 0)
    return value


def job_state(job):
    """A counter, failed attempt, or empty Pod list is not a final Job condition."""
    status = job.get("status", {})
    terminal = [c["type"] for c in status.get("conditions", [])
                if c["type"] in ("Complete", "Failed") and c["status"] == "True"]
    checked(len(terminal) <= 1)
    active = count(status.get("active", 0))
    terminating = count(status.get("terminating", 0))
    if active or terminating or not terminal:
        return "Pending"
    return terminal[0]


def drain_inventory(document):
    checked(document["kind"] == "List" and isinstance(document["items"], list))
    jobs, deployments, seen = {}, set(), set()
    scan = None
    pods = 0
    scaling = []
    for resource in document["items"]:
        meta = resource["metadata"]
        kind, name, uid = resource["kind"], meta["name"], meta["uid"]
        checked(kind in ("Job", "CronJob", "Deployment", "Pod") and meta["namespace"] == "recon")
        checked(re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', uid) and
                (kind, name) not in seen)
        seen.add((kind, name))
        if kind == "Job":
            checked(uid not in jobs)
            jobs[uid] = job_state(resource)
        elif kind == "CronJob":
            checked(name == "scan" and not meta.get("deletionTimestamp") and
                    resource["spec"]["suspend"] is True)
            scan = resource.get("status", {}).get("active", [])
            checked(isinstance(scan, list))
        elif kind == "Deployment" and name in ("worker", "dispatch"):
            checked(not meta.get("deletionTimestamp") and count(resource["spec"]["replicas"]) == 0)
            deployments.add(name)
            status = resource.get("status", {})
            if (count(status.get("observedGeneration", 0)) != count(meta["generation"]) or
                    count(status.get("replicas", 0)) or count(status.get("terminatingReplicas", 0))):
                scaling.append(name)
        elif kind == "Pod":
            labels = meta.get("labels", {})
            owned = any(owner.get("kind") == "Job" for owner in meta.get("ownerReferences", []))
            if owned or labels.get("app") in ("worker", "dispatch", "scan"):
                pods += int(resource.get("status", {}).get("phase") not in ("Failed", "Succeeded"))
    checked(scan is not None and deployments == {"worker", "dispatch"})
    pending = bool(pods or scaling or scan or "Pending" in jobs.values())
    return dict(at=datetime.now(timezone.utc).isoformat(), pending=pending, pods=pods,
                scaling=sorted(scaling), scan_active=len(scan), jobs=jobs)


if __name__ == "__main__":
    try:
        raw = sys.stdin.buffer.read((32 << 20) + 1)
        checked(len(raw) <= 32 << 20)
        summary = drain_inventory(json.loads(raw))
        print("WAIT" if summary["pending"] else "READY", json.dumps(summary, sort_keys=True))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        sys.exit("BLOCKED cannot verify suspended scan, deployments, Jobs and Pods")
