"""Project TEST failures into fixed labels and counts. Never forward log lines."""
import json
import sys
from collections import Counter

COMPONENTS = ("api", "db", "portal", "dispatch", "worker", "scan", "prometheus", "alertmanager")
FAILURES = ("dependencies", "timeout", "cancelled", "connection", "lock", "sql", "storage")
EVENTS = ("request_failed", "sql_failure", "audit_failed", "database_connect_pending",
          "request_slow", "transaction_retry")
STATES = ("57014", "55P03", "40001", "40P01", "53300", "57P01", "57P02", "57P03",
          "08006", "08001", "08003", "08000")
LIMIT = 16 << 20
WARNINGS = ("Unhealthy", "BackOff", "Failed", "FailedScheduling", "FailedMount",
            "FailedAttachVolume", "FailedCreatePodSandBox", "Evicted", "Killing",
            "NetworkNotReady", "FailedCreate", "FailedKillPod", "SandboxChanged")
SANDBOX = (
    ("deadline", ("deadline exceeded", "deadlineexceeded", "timed out")),
    ("permission", ("permission denied", "operation not permitted")),
    ("storage", ("no space left", "read-only file system")),
    ("network", ("setup network", "set up network", "cni plugin", "plugin type=")),
    ("image", ("image pull", "pull image", "pull sandbox image")),
)


def known(value, values):
    return value if isinstance(value, str) and value in values else "other"


def summarize(mode, raw):
    if len(raw) > LIMIT:
        return ["Guest diagnostics exceeded limit"]
    if mode == "api":
        groups = Counter()
        for line in raw.splitlines():
            if len(line) > 4096:
                continue
            try:
                obj = json.loads(line)
            except (ValueError, UnicodeError, RecursionError):
                continue
            if not isinstance(obj, dict) or known(obj.get("msg"), EVENTS) == "other":
                continue
            groups[(obj["msg"], known(obj.get("failure"), FAILURES),
                    known(obj.get("sqlstate"), STATES))] += 1
        return [f"Guest API event {a} classification {b} sqlstate {c} count {n}"
                for (a,b,c),n in sorted(groups.items())] or ["Guest API no classified events"]
    if mode == "events":
        groups = Counter()
        sandboxes = Counter()
        for event in json.loads(raw)["items"]:
            obj = event.get("involvedObject") or {}
            if event.get("type") != "Warning" or obj.get("kind") != "Pod":
                continue
            component = known(obj.get("name","").partition("-")[0], COMPONENTS)
            n = event.get("count", 1)
            if component == "other" or type(n) is not int or not 0 < n < 1_000_000:
                continue
            reason = known(event.get("reason"), WARNINGS)
            message = event.get("message","")
            probe = next((name.lower() for name in ("Startup","Readiness","Liveness")
                          if isinstance(message,str) and message.startswith(name+" probe failed")), "other")
            groups[(component,reason,probe)] += n
            if reason == "FailedCreatePodSandBox":
                text = message.lower() if isinstance(message, str) else ""
                detail = next((label for label, phrases in SANDBOX
                               if any(phrase in text for phrase in phrases)), "other")
                sandboxes[(component,detail)] += n
        rows = [f"Guest {app} warning {reason} probe {probe} count {n}"
                for (app,reason,probe),n in sorted(groups.items())]
        rows.extend(f"Guest {app} sandbox {detail} count {n}"
                    for (app,detail),n in sorted(sandboxes.items()))
        return rows or ["Guest no classified pod warnings"]
    if mode != "pods":
        raise ValueError("diagnostic mode")
    doc = json.loads(raw)
    counts = {name: [0,0,0,0] for name in COMPONENTS}
    pending = Counter()
    for pod in doc["items"]:
        name = known(pod["metadata"]["labels"].get("app"), COMPONENTS)
        if name == "other":
            continue
        for state in pod.get("status",{}).get("containerStatuses", []):
            n = state.get("restartCount",0)
            if type(n) is not int or not 0 <= n < 1_000_000:
                continue
            item = counts[name]
            item[0] += 1
            item[1] += int(state.get("ready") is True)
            item[2] += n
            item[3] += int(state.get("lastState",{}).get("terminated",{}).get("reason") == "OOMKilled")
            current = state.get("state")
            if state.get("ready") is True or not isinstance(current, dict):
                continue
            if "waiting" in current:
                pending[(name,"waiting")] += 1
            elif "running" in current:
                detail = "readiness" if state.get("started") is True else "startup"
                pending[(name,detail)] += 1
            elif "terminated" in current:
                pending[(name,"terminated")] += 1
    rows = [f"Guest {app} containers {n} ready {r} restarts {s} last OOM {oom}"
            for app,(n,r,s,oom) in counts.items() if n]
    rows.extend(f"Guest {app} pending {detail} count {n}"
                for (app,detail),n in sorted(pending.items()))
    return rows


if __name__ == "__main__":
    try:
        for row in summarize(sys.argv[1], sys.stdin.buffer.read(LIMIT+1)):
            print(row)
    except (OSError, ValueError, TypeError, KeyError, IndexError, RecursionError, AttributeError):
        print("Guest diagnostic sample unavailable")
        sys.exit(2)
