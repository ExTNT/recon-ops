"""Read back sealed measurements without connecting to the installation or publishing a verdict."""

import datetime as dt
import json
import math
import os
import re
import stat
import sys
from itertools import pairwise
from pathlib import Path

import yaml

if __package__:
    from . import qualify
    from .release import checksum
else:
    import qualify
    from release import checksum


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def unique(pairs):
    obj = dict(pairs)
    check(len(obj) == len(pairs), "repeated key")
    return obj


def finite(value):
    x = float(value)
    check(math.isfinite(x), "non-finite value")
    return x


def read(path, limit):
    check(path.is_file() and not path.is_symlink(), "missing or linked evidence")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
        info = os.fstat(stream.fileno())
        check(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit, "invalid size")
        data = stream.read(limit + 1)
        check(info.st_size == len(data), "size changed")
        return data


def decode(data):
    row = json.loads(
        data.decode("utf-8"), object_pairs_hook=unique, parse_constant=finite, parse_float=finite
    )
    check(isinstance(row, dict), "object required")
    return row


def read_json(path):
    return decode(read(path, 256 * 1024))


def read_journal(root, day):
    check(dt.date.fromisoformat(day).isoformat() == day, "invalid day")
    data = read(root / f"samples-{day}.ndjson", 8 * 1024**2)
    rows = [decode(line) for line in data.splitlines()]
    events = [r.get("event") for r in rows]
    check(
        data.endswith(b"\n")
        and len(rows) >= 5
        and events[:2] == ["preparing", "published"]
        and events[-2:] == ["candidate", "verified"]
        and set(events[2:-2]) == {"sample"},
        "incomplete journal",
    )
    check(all(a["monotonic_ns"] < b["monotonic_ns"] for a, b in pairwise(rows)), "clock regression")
    return rows


def lsn(value):
    check(re.fullmatch(r"[A-F0-9]{1,8}/[A-F0-9]{1,8}", value), "invalid WAL address")
    high, low = value.split("/")
    return (int(high, 16) << 32) + int(low, 16)


def counters(r, start, samples, end, done):
    vm = start["vm_start"]
    swap = qualify.SwapMonitor(start["vm_time"], vm)
    for observation in samples:
        swap.observe(observation["vm_time"], observation["vm"])
    swap.observe(done["vm_time"], done["vm_end"])
    check(
        r["system_vm_deltas"] == {k: done["vm_end"][k] - v for k, v in vm.items()}
        and r["max_swap_streak_seconds"] == swap.longest,
        "VM replay",
    )
    seconds = r["end_to_end_seconds"]
    check(
        seconds > 0
        and r["read_bytes_per_second"] == (done["read_end"] - start["read_start"]) / seconds
        and r["write_bytes_per_second"] == (done["write_end"] - start["write_start"]) / seconds
        and r["wal_bytes"] == lsn(done["wal_end_lsn"]) - lsn(start["wal_start_lsn"]),
        "storage replay",
    )
    check(
        r["scan_and_validate_seconds"] == end["queued"] - start["ready_at_epoch_ns"] / 1e9
        and r["queue_seconds"] == end["started"] - end["queued"]
        and r["worker_seconds"] == end["finished"] - end["started"],
        "database time replay",
    )


def verify_day(root, day, journal_version=None):
    record = read_json(root / (day + ".json"))
    rows = read_journal(root, day)
    first, start = rows[:2]
    end, done = rows[-2:]
    samples = rows[2:-2]
    if journal_version == 2 or "vm_time" in start:
        counters(record, start, samples, end, done)
    n, mode = record["rows_per_source"], record["mode"]
    size = record.get("sort_peak_bytes")
    check(
        size == done.get("sort_peak_bytes") and (size is None or (type(size) is int and size > 0)),
        "sort high water",
    )
    check(
        first["day"] == day == record["day"] and first["rows_per_source"] == n and first["mode"] == mode,
        "journal identity",
    )
    check(
        first["monotonic_ns"] <= start["start_monotonic_ns"] <= start["monotonic_ns"]
        and start["ready_at_epoch_ns"] == record["ready_at_epoch_ns"]
        and end["observed_epoch_ns"] == record["candidate_observed_epoch_ns"]
        and end["elapsed_ns"] == samples[-1]["elapsed_ns"]
        and end["elapsed_ns"] / 1e9 == record["end_to_end_seconds"],
        "endpoints",
    )
    prior = 0
    previous_vm = start["vm_start"]
    for line in samples:
        check(all(line["vm"][k] >= previous_vm[k] for k in ("oom_kill", "pswpin", "pswpout")), "VM counters")
        previous_vm = line["vm"]
        check(
            prior < line["elapsed_ns"] <= line["monotonic_ns"] - start["start_monotonic_ns"]
            and line["state"] in ("WAITING_FOR_SCAN", "QUEUED", "RUNNING", "REVIEW_PENDING")
            and 0 <= line["staged"] <= record["different"],
            "invalid observation",
        )
        prior = line["elapsed_ns"]
    check(
        all(
            record["system_vm_deltas"][k] >= previous_vm[k] - start["vm_start"][k]
            for k in ("oom_kill", "pswpin", "pswpout")
        ),
        "VM delta",
    )
    check(
        samples[-1]["state"] == "REVIEW_PENDING"
        and samples[-1]["staged"] == record["different"]
        and all(r["state"] != "REVIEW_PENDING" for r in samples[:-1]),
        "candidate observation",
    )
    check(
        len(samples) == record["portal_samples"]
        and max(r["rss_bytes"] for r in samples) == record["rss_bytes"]
        and max(r["work_bytes"] for r in samples) == record["work_bytes_peak"],
        "resource peak",
    )
    for key in ("portal_page", "portal_ready"):
        durations = [r[key + "_seconds"] for r in samples]
        check(
            max(durations) == record[key + "_seconds_max"]
            and 1000 * qualify.percentile95(durations) == record[key + "_ms_p95"],
            "portal latency",
        )
    expected = qualify.input_totals(n, mode)
    check(
        (record["total_a_minor"], record["total_b_minor"]) == tuple(map(str, expected[:2]))
        and record["security_controls_verified"] == (11 if mode == "skew" else 10000)
        and record["count_a"] == record["count_b"] == n
        and record["only_a"] == record["only_b"] == 0
        and record["result"] == "DIFF"
        and record["conserved"] is True,
        "control totals",
    )
    check(
        done["peak_budget_met"] is (qualify.peak_ok(record) if n == 1500000 else None),
        "journal budget result",
    )
    return record, rows[0]["monotonic_ns"], rows[-1]["monotonic_ns"], end["attempt"]


def native_limits(package, meta):
    """Read the compact manifest without executing code supplied by a package."""
    check(
        meta["profile"] == "compact"
        and type(meta["journal_version"]) is int
        and meta["journal_version"] == 2,
        "native profile or journal",
    )
    directory = package / "deploy/k3s"
    workloads = {}
    try:
        overlay = yaml.safe_load(read(directory / "overlays/compact/kustomization.yaml", 8192))
        check(
            overlay
            == {
                "apiVersion": "kustomize.config.k8s.io/v1beta1",
                "kind": "Kustomization",
                "namespace": "recon",
                "resources": ["../../base"],
            },
            "unknown compact overlay",
        )
        for name in ("app/services.yaml", "db/database.yaml"):
            for doc in yaml.safe_load_all(read(directory / "base" / name, 256 * 1024)):
                if doc["kind"] not in ("Deployment", "StatefulSet"):
                    continue
                pod = doc["spec"]["template"]["spec"]
                (container,) = pod["containers"]
                key = container["name"]
                check(key == doc["metadata"]["name"] and key not in workloads, "controller mismatch")
                limits = container["resources"]["limits"]
                check(
                    re.fullmatch(r"[1-9]\d*Mi", limits["memory"])
                    and re.fullmatch(r"[1-9]\d*", str(limits["cpu"])),
                    "resource units",
                )
                ref = container["image"].replace("release-var", meta["version"])
                uid = pod["securityContext"]["runAsUser"]
                check(
                    uid == (999 if key == "db" else 10001)
                    and re.fullmatch("sha256:[0-9a-f]{64}", meta["images"][ref]),
                    "runtime UID or digest",
                )
                workloads[key] = {
                    "cpus": int(limits["cpu"]),
                    "max_bytes": int(limits["memory"][:-2]) << 20,
                    "swap_max_bytes": 0,
                    "uid": uid,
                    "image": meta["images"][ref],
                }
    except yaml.YAMLError as exc:
        raise ValueError("malformed compact manifest") from exc
    check(set(workloads) == {"worker", "api", "db", "portal", "dispatch"}, "incomplete workloads")
    return {
        "node_limits": {"cpus": 4, "max_bytes": 8 << 30, "swap_max_bytes": 0},
        "kubelet": read_json(package / "deploy/versions.lock")["k3s"],
        "workloads": workloads,
    }


def check_native(package, meta, root, failed):
    limits = native_limits(package, meta)
    check(
        json.dumps(meta["cgroup_v2"], sort_keys=True) == json.dumps(limits, sort_keys=True),
        "missing or inconsistent initial cgroups",
    )
    if not failed or (root / "verified.json").exists():
        expected = {
            "portal_candidates": 5,
            "pgbackrest": "full+diff",
            "outbox": 0,
            "final_cgroup_v2": limits,
            "pgdata_state": "shut down",
            "service_result": "success",
            "scan_schedule": "*/2 * * * *",
            "workload_restarts": 0,
        }
        check(
            json.dumps(read_json(root / "verified.json"), sort_keys=True)
            == json.dumps(expected, sort_keys=True),
            "missing or inconsistent final cgroups or post-run checks",
        )


def review(root, package, *, include_records=False):
    check(root.is_dir() and not root.is_symlink() and package.is_dir(), "directories required")
    days = sorted(p.stem for p in root.glob("????-??-??.json"))
    check(
        len(days) == len(qualify.PLAN)
        and sorted(p.name for p in root.glob("samples-*")) == [f"samples-{d}.ndjson" for d in days],
        "missing rounds",
    )
    meta = read_json(root / "release.json")
    check(
        meta["version"] == read(package / "version", 100).decode().strip()
        and meta["images"] == read_json(package / "images.lock.json")
        and meta["release_checksums_sha256"] == checksum(package / "CHECKSUMS"),
        "unrelated package",
    )
    env = meta["environment"]
    check(
        env in ("rootless-podman-native-loopback", "rootless-k3s-native-loopback", "isolated-k3s"),
        "environment",
    )
    if env == "isolated-k3s":
        check(
            read(root / "host", 256 * 1024) and meta["profile"] in ("compact", "standard"), "host inventory"
        )
    journal_version = meta.get("journal_version", 1)
    check(
        journal_version == 2 or (journal_version == 1 and env == "rootless-podman-native-loopback"),
        "journal version",
    )
    rounds = sorted((verify_day(root, day, journal_version) for day in days), key=lambda item: item[1])
    check(
        all(a[2] < b[1] for a, b in pairwise(rounds))
        and len({row[3] for row in rounds}) == 5
        and all(type(r[3]) is int and r[3] > 0 for r in rounds),
        "overlap or duplicate attempt",
    )
    results = [r[0] for r in rounds]
    have_sizes = [r.get("sort_peak_bytes") is not None for r in results]
    check(
        all(have_sizes) or (env == "rootless-podman-native-loopback" and not any(have_sizes)),
        "missing worker telemetry",
    )
    summary = qualify.peak_summary(results)
    check(
        read_json(root / "peaks.json") == summary
        and read_json(root / "slowest.json") == max(results[1:4], key=lambda r: r["end_to_end_seconds"]),
        "peak mismatch",
    )
    if env == "rootless-k3s-native-loopback":
        check_native(package, meta, root, bool(summary["failed_days"]))
    if env == "rootless-podman-native-loopback" and not summary["failed_days"]:
        check(
            read_json(root / "verified.json")
            == {"portal_candidates": 5, "pgbackrest": "full+diff", "outbox": 0},
            "missing post-run checks",
        )
    return (summary, results) if include_records else summary


if __name__ == "__main__":
    try:
        if len(sys.argv) != 3 or not all(sys.argv[1:]):
            raise SystemExit("BLOCKED supply QUALIFY_DIR and RELEASE_DIR")
        result = review(Path(sys.argv[1]), Path(sys.argv[2]))
        print(json.dumps(result, allow_nan=False))
        qualify.enforce_budget(result)
        print("Verified measurements only. No production approval.")
    except (ValueError, OSError, KeyError, TypeError, RecursionError, ArithmeticError):
        raise SystemExit("FAIL incomplete, inconsistent or unrelated evidence")
