"""Read-only acceptance audit plus an optional public, versioned completion log.

The signed-site matrix and raw result files are never modified here.
"""
import argparse
import functools
import io
import json
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ops import acceptance as a, delivery, evidence_bundle as eb, release, technical

# These are the only changes reviewed for the database-only targets. Never use
# this exception for a guest, a release measurement or an unrelated test file.
DRIVER = {"tests/lab/" + name for name in (
    "README.md", "guest.sh", "roster.sh", "run.py", "test_roster.py", "upgrade.py")}
LOCAL = {"A17", "A24", "A26"}
BINARIES = {"bin/recon": "recon", "portal/target/ops.war": "ops.war"}


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def delta(left, right):
    return {k for k in left.keys() | right.keys() if left.get(k) != right.get(k)}


def unaffected(case, status, changed):
    row = a.cases()[case]
    return (status == "OTHER_SOURCE" and row["environment"] == "postgres"
            and row["runner"] in {"make " + name for name in a.SAFE["postgres"]}
            and bool(changed) and changed <= DRIVER)


def measured(case, status, label):
    if case not in eb.MEDIA_CASES or status != "PASS":
        return False
    return label == ("CURRENT_AND_ROLLBACK" if case in eb.PAIR_CASES else "CURRENT")


def same_artifacts(case, observed, expected):
    keys = technical.artifacts(case).keys()
    return (keys == observed.keys() == expected.keys() and
            all(isinstance(v, str) and eb.HEX.fullmatch(v) for v in observed.values())
            and observed == expected)


@functools.lru_cache(maxsize=8)
def inputs(commit):
    """Read the tracked blobs, not the worktree of an earlier test."""
    need(re.fullmatch("[0-9a-f]{40}", commit), "未记录可复核的 Git 提交")
    git = functools.partial(delivery.git, ROOT, "--no-replace-objects")
    git("merge-base", "--is-ancestor", commit, "HEAD")
    data = git("archive", "--format=tar", commit, "--", *release.SOURCE_INPUTS)
    files = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
        for item in archive:
            path = Path(item.name)
            if item.isdir() or "__pycache__" in path.parts or path.suffix in (".log", ".pyc", ".ndjson"):
                continue
            need(item.isfile() and item.name not in files, "源码归档含链接或重复文件")
            files[item.name] = (item.mode & 0o111, eb.sha(archive.extractfile(item).read()))
    digest = eb.sha("".join(f"{files[p][1]}  {p}\n" for p in sorted(files)).encode())
    return digest, files


def previous_files(entry):
    digest, files = inputs(entry["commit"])
    need(digest == entry["source_digest"], "原记录无法由对应提交复算")
    return files


def release_manifest(media, version, expected):
    """Read the release manifest only after verifying the received kit."""
    name = "recon-ops-" + version + "-linux-amd64"
    if media is None:
        path = ROOT / "dist" / name / "CHECKSUMS"
        if not path.is_file():
            return {}
        need(a.digest(path) == expected, "发行清单变更")
        return release.checksum_entries(path.parent, "CHECKSUMS")
    with tarfile.open(media / (name + ".tar.gz"), mode="r|gz") as archive:
        for item in archive:
            if item.name == name + "/CHECKSUMS":
                need(item.isreg() and 0 < item.size <= 4 << 20, "无效发行清单")
                data = archive.extractfile(item).read()
                need(eb.sha(data) == expected, "发行清单与索引不符")
                with tempfile.TemporaryDirectory() as d:
                    (Path(d) / "CHECKSUMS").write_bytes(data)
                    return release.checksum_entries(Path(d), "CHECKSUMS")
    raise ValueError("发行包内缺少 CHECKSUMS")


def local_observations(entries, selected):
    result = {}
    for case, item, run, _ in entries:
        if case not in LOCAL or run != selected[case]:
            continue
        t = item.get("technical", {})
        if t.get("status") != "PASS":
            continue
        # Do not copy private evidence, browser bodies or free-form notes.
        observed = {k: t[k] for k in technical.artifacts(case)}
        need(same_artifacts(case, observed, observed), "实测摘要不完整")
        result[case] = observed
    return result


def evaluate(history, report, metadata, local, manifest, current):
    source = metadata["source_sha256"]
    auto = eb.source_checks(history, report, source)
    media = eb.release_checks(history, report, metadata["release_sha256"], metadata["rollback_sha256"])
    need(len(auto) == 17 and set(media) == set(eb.MEDIA_CASES), "验收编号不完整")
    if "source_checks" in metadata:
        need(auto == metadata["source_checks"] and media == metadata["release_checks"],
             "接收清单与实测不符")
    results = {}
    records = {(row["case"], row["run"]): row for row in history}
    for item in report["cases"]:
        case = item["id"]
        entry = records.get((case, item["run"]), {})
        status = item["status"]
        row = dict(run=item["run"], result_sha256=entry.get("result_sha256"), status=status,
                   technical=item["technical"], commit=entry.get("commit"))
        if case in auto:
            label = auto[case]
            row.update(source_check=label, tested_source=entry.get("source_digest"))
            done = label == "CURRENT_SOURCE"
            if label == "OTHER_SOURCE" and entry.get("commit"):
                changes = delta(previous_files(entry), current)
                if unaffected(case, label, changes):
                    row["unchanged_test_inputs"] = True
                    row["excluded_guest_changes"] = sorted(changes)
                    done = True
        elif case in media:
            row["release_check"] = media[case]
            done = (bool(metadata["release_sha256"]) and
                    (case not in eb.PAIR_CASES or bool(metadata["rollback_sha256"])) and
                    measured(case, item["technical"], media[case]))
        elif case in LOCAL:
            expected = {k: manifest.get(BINARIES[path]) if path in BINARIES else current[path][1]
                        for k, path in technical.artifacts(case).items()}
            observed = local.get(case, {})
            done = (item["technical"] == "PASS" and same_artifacts(case, observed, expected)
                    and bool(entry.get("commit")) and inputs(entry["commit"])[0] == source)
            if observed:
                row["artifacts"] = observed
        else:
            raise ValueError("未识别的编号 " + case)
        row["done"] = done and status in ("PASS", "BLOCKED")
        results[case] = row
    return results


def inventory(version):
    if version is None:
        return None
    need(delivery.VERSION.fullmatch(version), "无效版本号")
    root = ROOT / "dist" / ("recon-ops-" + version + "-linux-amd64")
    if not root.exists():
        return None
    need(root.resolve() == root and (root / "version").read_text().strip() == version,
         "发行版或路径不符")
    return a.digest(root / "CHECKSUMS")


def check(opts):
    head = a.commit()
    need(head is not None, "请使用完整的 Git 工作副本")
    source, current = inputs(head)
    need(source == a.source_digest(), "工作区与提交的构建输入不一致")
    index = a.cases()
    media = opts.media.resolve() if opts.media else None
    if media:
        need(not (opts.record or opts.version or opts.prior), "接收核验不能更新标记或覆盖版本")
        d = json.loads((media / "delivery.json").read_bytes())
        need(d["git_commit"] == head and d["source_sha256"] == source, "请在收到的干净副本中核验")
        need(re.fullmatch(r"recon-evidence-[0-9a-zA-Z.-]+-[a-f0-9]{16}\.tar\.gz", d["evidence"]),
             "验收索引文件名不符")
        trust = {k: d[k] for k in ("version", "source_sha256", "release_sha256")}
        history, report = eb.read_verified(media / d["evidence"], index, trust,
                                           published=media / delivery.REPORT)
    else:
        need(opts.version and delivery.VERSION.fullmatch(opts.version), "请提供 --version")
        need(opts.prior != opts.version, "发行和回退版本不能相同")
        d = dict(version=opts.version, rollback_version=opts.prior, source_sha256=source,
                 release_sha256=inventory(opts.version), rollback_sha256=inventory(opts.prior))
        if not d["release_sha256"]:
            need("VERSION ?= " + opts.version in (ROOT / "Makefile").read_text().splitlines(),
                 "缺少该版本的发行目录，构建前只能登记项目指定的版本")
        need(not opts.prior or d["rollback_sha256"], "缺少指定的回退版本")
        entries = list(a.verified_records(index))
        need(entries, "没有原始运行记录，请保留既有标记。接收方使用 --media")
        _, report, _ = a.summarize(index, entries)
        history = [eb.public_row(*e) for e in entries]
        eb.check_summary(history, report, index)
    version = d["version"]
    need(delivery.VERSION.fullmatch(version), "发行号无效")
    dest = ROOT / "docs/results" / ("tested-" + version + ".json")
    need(dest.resolve() == dest, "标记目录存在链接")
    if media:
        saved = json.loads(dest.read_bytes())
        local = {c: r["artifacts"] for c, r in saved["tests"].items() if "artifacts" in r}
    else:
        local = local_observations(entries, {x["id"]: x["run"] for x in report["cases"]})
    manifest = release_manifest(media, version, d["release_sha256"])
    if manifest:
        need(manifest.get("SOURCE.sha256") == source, "当前提交与发行包构建源码不一致")
        if not media:
            folder = ROOT / "dist" / ("recon-ops-" + version + "-linux-amd64")
            for artifact in (*BINARIES.values(), "SOURCE.sha256"):
                need(manifest[artifact] == a.digest(folder / artifact), "本地文件与发行清单不符")
    tests = evaluate(history, report, d, local, manifest, current)
    data = {k: d[k] for k in ("version", "rollback_version", "source_sha256",
                               "release_sha256", "rollback_sha256")}
    data["tests"] = tests
    encoded = eb.encoded(data)
    if media:
        need(encoded == dest.read_bytes(), "复算结果与移交的完成标记不一致")
    if opts.record:
        need(not dest.exists() or dest.is_file(), "标记不是普通文件")
        if not dest.exists() or dest.read_bytes() != encoded:
            a.publish_summary(dest, encoded.decode(), 0o644)
    pending = []
    for case in [opts.case] if opts.case else tests:
        row = tests[case]
        if not row["done"]:
            pending.append(case)
        label = "完成" if row["done"] else "待核"
        if row.get("unchanged_test_inputs"):
            label += "（复用，数据库测试输入无变化）"
        print(case, label, row.get("source_check") or row.get("release_check") or "LOCAL",
              row["run"] or "-")
    print("版本", version, "验收原始状态", report["counts"])
    print("工程测试已核对", sum(r["done"] for r in tests.values()), "项，共", len(tests), "项")
    if pending:
        print("需要复查", " ".join(pending))
        return 3
    return 0


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--version")
    p.add_argument("--prior")
    p.add_argument("--record", action="store_true", help="只写脱敏的完成标记")
    p.add_argument("--media", type=Path, help="在 verify-delivery 通过后的 Git 副本复核")
    p.add_argument("--case", choices=sorted(a.cases()), help="只针对指定项判定退出码")
    try:
        return check(p.parse_args())
    except (KeyError, OSError, TypeError, ValueError, subprocess.CalledProcessError, tarfile.TarError) as e:
        print("无法确认完成标记", str(e), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
