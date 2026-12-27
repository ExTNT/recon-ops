"""Reproducible acceptance index. Original attachments stay with their custodian."""

import gzip
import hashlib
import io
import json
import os
import re
import sys
import tarfile
import tempfile
import zlib
from collections import Counter
from pathlib import Path

if __package__:
    from . import acceptance as a
    from . import release
else:
    import acceptance as a
    import release

LIMIT = 32 << 20
RUN = re.compile(r"[0-9]{8}T[0-9]{6}[.][0-9]{6}Z-[a-f0-9]{8}")
HEX = re.compile("[a-f0-9]{64}")
PAYLOADS = {"history.json", "report.json", "results.md", "registry.json"}
FORMAT = "recon-acceptance-index-v1"
MEDIA_CASES = ("A18","A19","A20","A22","A23","A25")
PAIR_CASES = ("A19","A25")


def require(condition):
    if not condition:
        raise ValueError("验收索引内容、版本、条数或摘要不符")


def encoded(obj):
    return (
        json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        + "\n"
    ).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def public_row(case, item, run, digest):
    entry = {
        "case": case,
        "run": run,
        "status": item["status"],
        "started_at": a.run_order(item, run)[0].isoformat(),
        "result_sha256": digest,
    }
    for key in ("source_digest", "build_digest", "commit"):
        value = item.get(key)
        if value is not None:
            require(
                isinstance(value, str)
                and (
                    HEX.fullmatch(value)
                    or (key == "commit" and re.fullmatch("[a-f0-9]{40}", value))
                )
            )
            entry[key] = value
    proof = item.get("technical")
    if proof:
        entry["technical_status"] = proof["status"]
        if proof.get("release_sha256"):
            entry["tested_release_sha256"] = proof["release_sha256"]
        if proof.get("prior_sha256"):
            entry["tested_prior_sha256"] = proof["prior_sha256"]
    return entry


def source_checks(history, report, current):
    """Compare automatic runs to SOURCE.sha256 separately from the live media tests."""
    require(isinstance(current, str) and HEX.fullmatch(current))
    records = {(row["case"], row["run"]): row for row in history}
    checks = {}
    # check_summary has already verified the selected run and its observations.
    for item in report["cases"]:
        case = item["id"]
        if case in a.MANUAL:
            continue
        entry = records.get((case, item["run"]), {})
        tested = entry.get("source_digest")
        if item["status"] == "FAIL":
            value = "FAILED"
        elif (item["status"] != "PASS" or entry.get("status") != "PASS"
              or not item.get("measurements") or not tested):
            value = "UNMEASURED"
        else:
            value = "CURRENT_SOURCE" if tested == current else "OTHER_SOURCE"
        checks[case] = value
    return checks


def release_checks(history, report, current, rollback):
    """Attribute the latest technical result only to the exact media exercised."""
    records = {(row['case'],row['run']):row for row in history}
    checks = {}
    for item in report["cases"]:
        case = item['id']
        if case not in MEDIA_CASES:
            continue
        entry = records.get((case,item['run']),{})
        status = entry.get("technical_status")
        if status != "PASS":
            value = "FAILED" if status == "FAIL" else "UNMEASURED"
        elif (entry.get("tested_release_sha256") != current or
              case in PAIR_CASES and entry.get("tested_prior_sha256") != rollback):
            value = "OTHER_MEDIA"
        else:
            value = "CURRENT_AND_ROLLBACK" if case in PAIR_CASES else "CURRENT"
        checks[case] = value
    return checks


def check_observations(item):
    case = item["id"]
    public = item["measurement"]
    if item["technical"] == "PASS":
        require(case in (*MEDIA_CASES, "A17", "A24", "A26") and isinstance(public,str)
                and 0 < len(public) <= 256 and public.isprintable() and "|" not in public)
    else:
        require(public is None)
    if "measurements" not in item:
        return
    values=item["measurements"]
    require(item["status"]=="PASS" and isinstance(values,dict))
    if case in a.acceptance_core.RUNS:
        expected=a.acceptance_core.expected_observation(case)
        require(encoded(values)==encoded(a.acceptance_core.measurements(case,expected)))
    else:
        if "capacity" in values:
            require(case=="A21")
            values=values.copy()
            a.acceptance_pg.check_capacity(values.pop("capacity"))
        a.acceptance_pg.check(case,values)


def check_summary(history, report, index, trust=None):
    require(isinstance(report, dict) and set(report) == {"cases", "counts"})
    require(isinstance(history, list) and isinstance(report["cases"], list))
    latest = {}
    seen = set()
    for entry in history:
        case, run = entry["case"], entry["run"]
        require(case in index and RUN.fullmatch(run) and (case, run) not in seen)
        seen.add((case, run))
        require(entry["status"] in a.STATUS and HEX.fullmatch(entry["result_sha256"]))
        require(
            set(entry)
            <= {
                "case",
                "run",
                "status",
                "started_at",
                "result_sha256",
                "source_digest",
                "build_digest",
                "commit",
                "technical_status",
                "tested_release_sha256",
                "tested_prior_sha256",
            }
        )
        for key in ("source_digest", "build_digest", "commit", "tested_release_sha256", "tested_prior_sha256"):
            if key in entry:
                require(
                    HEX.fullmatch(entry[key])
                    or (key == "commit" and re.fullmatch("[a-f0-9]{40}", entry[key]))
                )
        require(entry.get("technical_status") in (*a.STATUS, None))
        if entry.get("technical_status") == "PASS":
            require(("tested_release_sha256" in entry) == (case in MEDIA_CASES))
            require(("tested_prior_sha256" in entry) == (case in PAIR_CASES))
            if case in PAIR_CASES:
                require(entry["tested_prior_sha256"]!=entry["tested_release_sha256"])
        order = a.run_order(entry, run)
        require(entry["started_at"] == order[0].isoformat())
        if case not in latest or order > latest[case][0]:
            latest[case] = (order, entry)
    require([item["id"] for item in report["cases"]] == list(index))
    counts = Counter()
    for item in report["cases"]:
        case = item["id"]
        require(
            item["scenario"] == index[case]["scenario"]
            and item["runner"] == index[case]["runner"]
        )
        require(
            set(item) - {"measurements"}
            == {
                "id",
                "scenario",
                "status",
                "runner",
                "environment",
                "technical",
                "measurement",
                "run",
            }
        )
        require(
            item["environment"] == index[case]["environment"]
            or (
                index[case]["environment"] == "postgres"
                and item["environment"] == "postgres-standalone"
            )
        )
        if case in latest:
            entry = latest[case][1]
            require(
                (item["run"], item["status"], item["technical"])
                == (entry["run"], entry["status"], entry.get("technical_status"))
            )
            if trust is not None and case in a.MANUAL and item["status"] == "PASS":
                # A historical endorsement cannot approve a new release.
                require(entry.get("build_digest") == trust["release_sha256"])
                require(entry.get("source_digest") == trust["source_sha256"])
        else:
            require(
                item["status"] == "NOT_RUN"
                and item["run"] is None
                and item["technical"] is None
            )
        check_observations(item)
        counts[item["status"]] += 1
    require(encoded(report["counts"]) == encoded({s: counts[s] for s in a.STATUS}))


def manifest(trust, files):
    return encoded(
        {"format": FORMAT, **trust, "files": {k: sha(files[k]) for k in PAYLOADS}}
    )


def snapshot(index, trust):
    entries = list(a.verified_records(index))
    md, report, _ = a.summarize(index, entries)
    history = [public_row(*entry) for entry in entries]
    check_summary(history, report, index, trust)
    files = {
        "results.md": md.encode(),
        "history.json": encoded(history),
        "report.json": encoded(report),
        "registry.json": encoded(list(index.values())),
    }
    files["manifest.json"] = manifest(trust, files)
    return files


def plain_tar(files):
    buf = io.BytesIO()
    require(
        set(files) == PAYLOADS | {"manifest.json"}
        and sum(map(len, files.values())) < LIMIT
    )
    with tarfile.open(mode="w", fileobj=buf, format=tarfile.USTAR_FORMAT) as archive:
        for name, data in sorted(files.items()):
            entry = tarfile.TarInfo(name)
            entry.mode = 0o644
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
    require(buf.tell() <= LIMIT)
    return buf.getvalue()


def packed(files):
    return gzip.compress(plain_tar(files), compresslevel=6, mtime=0)


def write(target, files):
    data = packed(files)
    require(target.resolve() == target and not target.is_symlink())
    with tempfile.NamedTemporaryFile(dir=target.parent) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
        # A new snapshot cannot overwrite an earlier release's review package.
        os.link(tmp.name, target)
    directory = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def read_verified(target, index, trust, published=None):
    require(
        target.resolve() == target
        and target.is_file()
        and 0 < target.stat().st_size <= LIMIT
    )
    decoder = zlib.decompressobj(wbits=31)
    with target.open("rb") as compressed:
        try:
            plain = decoder.decompress(compressed.read(LIMIT + 1), LIMIT + 1)
        except zlib.error as exc:
            raise ValueError("压缩内容损坏") from exc
    require(len(plain) <= LIMIT and decoder.eof and not decoder.unused_data)
    files = {}
    with tarfile.open(fileobj=io.BytesIO(plain), mode="r:") as archive:
        for member in archive:
            require(
                member.isreg()
                and member.name in PAYLOADS | {"manifest.json"}
                and member.name not in files
                and 0 < member.size <= LIMIT
            )
            files[member.name] = archive.extractfile(member).read()
    require(plain == plain_tar(files))
    require(
        files["manifest.json"] == manifest(trust, files)
        and files["registry.json"] == encoded(list(index.values()))
    )
    history, report = [
        json.loads(files[name]) for name in ("history.json", "report.json")
    ]
    require(
        encoded(history) == files["history.json"]
        and encoded(report) == files["report.json"]
    )
    check_summary(history, report, index, trust)
    md, _, _ = a.render(report["cases"], Counter(entry["status"] for entry in history))
    require(files["results.md"] == md.encode())
    if published is not None:
        prefix = sha(files["manifest.json"])[:16]
        require(target.name == f"recon-evidence-{trust['version']}-{prefix}.tar.gz")
        require(published.read_bytes() == files["results.md"])
    return history,report


def verify(target, index, trust, published=None):
    history,report = read_verified(target,index,trust,published)
    return len(history), report["counts"]


def main(action, version, directory):
    package = Path(directory).absolute()
    require(package.is_dir() and package.resolve() == package)
    release.main("verify", package, version)
    trust = {
        "version": version,
        "release_sha256": a.digest(package / "CHECKSUMS"),
        "source_sha256": a.digest(package / "SOURCE.sha256"),
    }
    index = a.cases()
    if action == "evidence-package":
        release.check_sources(a.ROOT, package / "SOURCE.sha256")
        require(a.EVIDENCE.is_dir())
        files = snapshot(index, trust)
        folder = a.ROOT / "dist"
        folder.mkdir(exist_ok=True)
        require(folder.resolve() == folder)
        target = folder / (
            "recon-evidence-"
            + version
            + "-"
            + sha(files["manifest.json"])[:16]
            + ".tar.gz"
        )
        if not target.exists():
            write(target, files)
        require(
            target.is_file()
            and target.resolve() == target
            and target.stat().st_size <= LIMIT
            and target.read_bytes() == packed(files)
        )
    else:
        require(action == "verify-evidence" and os.getenv("EVIDENCE_PACKAGE"))
        target = Path(os.environ["EVIDENCE_PACKAGE"]).absolute()
    count, totals = verify(target, index, trust)
    print(
        f"验收索引已核对，共 {count} 次记录，按场景统计",
        json.dumps(totals, sort_keys=True),
    )
    print(a.digest(target), target.name)
    print(
        "已核对所列发行清单和汇总一致性。现场凭据、原始附件和授权仍由独立复核方保管。"
    )


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main(*sys.argv[1:])
    except (
        ValueError,
        OSError,
        TypeError,
        KeyError,
        RecursionError,
        tarfile.TarError,
        EOFError,
    ):
        raise SystemExit("FAIL 无法验证验收索引、发行清单或原始记录")
