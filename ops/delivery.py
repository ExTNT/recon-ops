"""Assemble and re-verify an offline handover without deploying or running shipped code."""
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

if __package__:
    from . import acceptance, evidence_bundle, installed_docs, release, source_tree
else:
    import acceptance, evidence_bundle, installed_docs, release, source_tree

ROOT = Path(__file__).resolve().parents[1]
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[a-zA-Z0-9.-]+)?")
BUNDLE = "recon-ops.bundle"
REPORT = "acceptance-results.md"
DESCRIPTION = "delivery.json"
START = "RECEIVE.md"
ADDITIONS = source_tree.GENERATED
GIT_ENV = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_ALLOW_PROTOCOL": "file", "GIT_TERMINAL_PROMPT": "0",
           "PATH": os.environ["PATH"], "LANG": "C.UTF-8"}


def need(ok, why):
    if not ok:
        raise ValueError(why)


def pkg(version):
    return "recon-ops-" + version + "-linux-amd64.tar.gz"


def component(version):
    return "recon-components-" + version + "-linux-amd64.tar.gz"


def names(version, previous, evidence):
    need(all(len(s) <= 64 and VERSION.fullmatch(s) for s in (version, previous))
         and version != previous, "请指定不同的发行版及回退版")
    need(re.fullmatch("recon-evidence-" + re.escape(version) + r"-[a-f0-9]{16}\.tar\.gz", evidence),
         "验收索引名称与版本不符")
    return {pkg(version), pkg(previous), component(version), component(version) + ".sha256",
            f"recon-maven-{version}.tar.gz", BUNDLE, evidence, REPORT, START, DESCRIPTION}


def sums(base, files):
    return "".join(release.checksum(base / name) + "  " + name + "\n"
                   for name in sorted(files)).encode()


def regular(path):
    return path.resolve() == path and path.is_file() and path.stat().st_nlink == 1


def check_outer(base, files):
    expected = files | {"SHA256SUMS"}
    need(base.resolve() == base and set(f.name for f in base.iterdir()) == expected
         and all(regular(base / name) for name in expected), "交付目录缺件、含链接或多余文件")
    manifest = base / "SHA256SUMS"
    need(manifest.stat().st_size < 16384 and manifest.read_bytes() == sums(base, files),
         "交付目录 SHA256SUMS 不符")


def unpack(archive, area, limit):
    """Only create private directories and ordinary files. Do not trust owners or modes."""
    root = archive.name.removesuffix(".tar.gz")
    dest = area / root
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    seen = set()
    with tarfile.open(archive, mode="r|gz") as tar:
        for m in tar:
            name = PurePosixPath(m.name)
            need(m.name == name.as_posix() and name.parts and name.parts[0] == root
                 and ".." not in name.parts and not name.is_absolute() and name not in seen
                 and (m.isdir() or (m.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and not m.sparse))
                 and not m.linkname and not any(ord(c) < 32 or c == "\\" for c in m.name)
                 and len(seen) < 50000 and 0 <= m.size <= limit and (not m.isdir() or not m.size),
                 "压缩包路径、类型、大小或重复文件异常")
            limit -= m.size
            seen.add(name)
            path = area / name
            if m.isdir():
                path.mkdir(mode=0o700, parents=True, exist_ok=True)
            else:
                need(len(name.parts) > 1, "包内缺少根目录")
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with tar.extractfile(m) as src, path.open("xb") as out:
                    shutil.copyfileobj(src, out, 1048576)
                need(path.stat().st_size == m.size, "包内文件截断")
                path.chmod(0o700 if m.mode & 0o100 else 0o600)
    need(seen, "压缩包为空")
    return dest


def git(folder, *args):
    return subprocess.check_output(["git", "-c", "core.hooksPath=/dev/null", *args],
                                   cwd=folder, env=GIT_ENV, timeout=180)


def check_git(bundle, comp, files, clone):
    git(bundle.parent, "clone", "--quiet", "--template=", "--no-local", str(bundle), str(clone))
    git(clone, "fsck", "--full", "--strict", "--no-progress")
    commit = git(clone, "rev-parse", "--verify", "HEAD").decode().strip()
    tracked = set(git(clone, "ls-files", "-z").decode().rstrip("\0").split("\0"))
    need(files == tracked, "工程包文件集合与 Git 提交不同")
    for name in sorted(tracked):
        left, right = clone / name, comp / name
        need(regular(left) and regular(right)
             and (left.stat().st_mode ^ right.stat().st_mode) & 0o100 == 0
             and release.checksum(left) == release.checksum(right), "工程包与 Git 内容不同 " + name)
    return commit


def same_schema(old, new):
    def schema(folder):
        return {f.name: release.checksum(f) for f in (folder / "db/migrations").glob("*.sql")}
    prior = schema(old)
    need(prior and prior == schema(new), "回退介质与发行介质的 SQL 迁移不同")
    return len(prior)


def compare_components(comp, current, version):
    hashes = release.inventory(comp, "CHECKSUMS")
    sbom = json.loads((comp / "sbom.json").read_bytes())
    need(sbom["kind"] == "engineering-components" and sbom["release_ready"] is False
         and sbom["version"] == version and ADDITIONS <= set(hashes), "工程包信息不符")
    for name in ("recon", "recon-load", "ops.war", "engine.tar"):
        need(sbom["artifacts"][name] == hashes[name], "工程包制品与物料清单不符")
    tag = "localhost/recon/engine:" + version
    need(release.config_digest(comp / "engine.tar", tag) == sbom["images"][tag], "工程镜像配置不符")
    for name in ("recon", "recon-load", "ops.war", "SOURCE.sha256", "go-modules.txt"):
        need(hashes[name] == release.checksum(current / name), "工程包与发行包字节不同 " + name)
    modules=(comp/"go-modules.txt").read_text().splitlines()
    need(modules and modules[0].startswith("recon: go") and sbom["go"]==modules,
         "工程包的 Go 清单与物料清单不一致")
    release.check_sources(comp, current / "SOURCE.sha256")
    source_tree.check_war(comp,comp/"ops.war")
    installed_docs.collect(comp)
    return set(hashes) - ADDITIONS


def inspect(base, area, version, previous, evidence):
    packages = []
    for v in (version, previous):
        root = unpack(base / pkg(v), area, 4 << 30)
        release.main("verify", root, v)
        installed_docs.collect(root)
        need(all((root / item).stat().st_mode & 0o100 for item in
                 ("ops/install.sh", "ops/rollback.sh", "ops/upgrade.sh", "k3s", "recon")),
             "部署或恢复文件缺少执行权限")
        packages.append(root)
    current, old = packages
    migrations = same_schema(old, current)
    comp = unpack(base / component(version), area, 512 << 20)
    need((base / (component(version) + ".sha256")).read_bytes() == sums(base, {component(version)}),
         "工程包外部摘要不符")
    sources = compare_components(comp, current, version)
    commit = check_git(base / BUNDLE, comp, sources, area / "checkout")
    maven = unpack(base / f"recon-maven-{version}.tar.gz", area, 512 << 20)
    need(not (maven / "CHECKSUMS").exists(), "Maven 包含非锁定文件")
    shutil.copyfile(comp / "deploy/maven.sha256", maven / "CHECKSUMS")
    dependencies = release.inventory(maven, "CHECKSUMS")
    need(release.checksum(maven / "CHECKSUMS") ==
         json.loads((current / "deploy/versions.lock").read_bytes())["maven_manifest_sha256"],
         "Maven 锁定摘要不符")
    trust = dict(version=version, release_sha256=release.checksum(current / "CHECKSUMS"),
                 source_sha256=release.checksum(current / "SOURCE.sha256"))
    for public, source in ((REPORT, "docs/acceptance-results.md"), (START, "runbooks/receive.md")):
        need(release.checksum(base / public) == release.checksum(comp / source), "交接文档与工程包不一致")
    history, report = evidence_bundle.read_verified(base / evidence, acceptance.cases(), trust,
                                                    published=base / REPORT)
    rollback = release.checksum(old / "CHECKSUMS")
    coverage = evidence_bundle.release_checks(history, report, trust["release_sha256"], rollback)
    checks = evidence_bundle.source_checks(history, report, trust["source_sha256"])
    return evidence_bundle.encoded(dict(format="recon-offline-delivery-3", **trust, git_commit=commit,
        source_checks=checks,
        rollback_version=previous, rollback_sha256=rollback, release_checks=coverage,
        migration_count=migrations, maven_file_count=len(dependencies), evidence=evidence,
        executions=len(history), latest=report["counts"]))


def validate(base, version, previous, evidence, generating=False):
    files = names(version, previous, evidence)
    if not generating:
        check_outer(base, files)
    with tempfile.TemporaryDirectory(prefix="recon-verify-", dir=os.getenv("DELIVERY_TMP") or None) as scratch:
        info = inspect(base, Path(scratch).resolve(), version, previous, evidence)
    if generating:
        (base / DESCRIPTION).write_bytes(info)
        (base / "SHA256SUMS").write_bytes(sums(base, files))
    need((base / DESCRIPTION).read_bytes() == info, "交付版本信息或核验统计不一致")
    check_outer(base, files)
    return info


def create(dist, out, version, previous, evidence):
    files = names(version, previous, evidence.name)
    need(dist.resolve() == dist and dist.is_dir() and not out.exists() and not out.is_symlink(),
         "交付目录已存在或不是本地目录")
    need(not git(ROOT, "status", "--porcelain", "--untracked-files=normal"),
         "请先提交与工程包一致的源文件和验收结果")
    branch = git(ROOT, "symbolic-ref", "HEAD").decode().strip()
    with tempfile.TemporaryDirectory(prefix=".transfer-", dir=dist) as tmp:
        folder = Path(tmp) / out.name
        folder.mkdir(mode=0o700)
        extras = {evidence.name: evidence, REPORT: ROOT / "docs/acceptance-results.md",
                  START: ROOT / "runbooks/receive.md"}
        for name in sorted(files - {BUNDLE, DESCRIPTION}):
            source = extras.get(name, dist / name)
            need(regular(source), "缺少受控普通文件 " + name)
            shutil.copyfile(source, folder / name)
        git(ROOT, "bundle", "create", str(folder / BUNDLE), "HEAD", branch)
        info = validate(folder, version, previous, evidence.name, generating=True)
        need(json.loads(info)["git_commit"] == git(ROOT, "rev-parse", "HEAD").decode().strip(),
             "移交期间提交发生变化")
        need(not out.exists() and not out.is_symlink(), "交付目录发生变化")
        folder.rename(out)
        return info


def main(action, version, previous):
    os.umask(0o077)
    need(os.geteuid() != 0, "请使用非特权账号")
    dist = ROOT / "dist"
    default = dist / ("recon-delivery-" + version + "-linux-amd64")
    if action == "delivery-package":
        need(os.getenv("EVIDENCE_PACKAGE"), "请指定脱敏验收索引 EVIDENCE_PACKAGE")
        base = default
        info = create(dist, base, version, previous, Path(os.environ["EVIDENCE_PACKAGE"]).absolute())
    else:
        need(action == "verify-delivery", "未知动作")
        base = Path(os.getenv("DELIVERY_DIR") or default).absolute()
        evidence = [f.name for f in base.glob("recon-evidence-*.tar.gz")]
        need(len(evidence) == 1, "交付目录内应有一个验收索引")
        info = validate(base, version, previous, evidence[0])
    print(info.decode().strip())
    print(release.checksum(base / "SHA256SUMS"), base.name + "/SHA256SUMS")
    print("交付内容与版本已核对。生产授权、现场验收和应用回退演练分别核实。")


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError, tarfile.TarError) as exc:
        print("BLOCKED", str(exc)[:360], file=sys.stderr)
        raise SystemExit(3)
