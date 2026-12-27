"""Create a blank operator form or admit a separately endorsed record."""
from datetime import datetime, timezone
import fcntl
import os
from pathlib import Path
import secrets
import stat
import subprocess
import sys
import tempfile

if __package__:
    from . import acceptance as a, release, signed_record
else:
    import acceptance as a, release, signed_record


def validate_location(row, folder):
    if row["id"] not in a.MANUAL or row["environment"] != "operator":
        raise ValueError("仅适用于人工复核项")
    if (not folder.is_absolute() or folder.resolve() != folder or
            folder.is_relative_to(a.ROOT) or folder.is_relative_to(a.EVIDENCE)):
        raise ValueError("请使用工程和验收台账以外、无软链接的绝对路径")


def media(trust):
    return dict(version=trust["version"], build_digest=trust["release_sha256"],
                source_digest=trust["source_sha256"])


def prepare(row, folder, trust):
    validate_location(row, folder)
    data = dict(review_schema=a.REVIEW_SCHEMA, case_id=row["id"], task_ids=row["task_ids"],
                environment=row["environment"], expected=row["assertions"], status="NOT_RUN",
                commit=a.commit(), command=None, exit_code=None, input_sha256=None,
                started_at=None, elapsed_ms=None, observed={}, operator=None, reviewer=None,
                blocker=None, evidence=[], **media(trust))
    folder.mkdir(mode=0o700)
    fd = os.open(folder/"result.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(a.dump(data))


def copy_file(source_fd, target, max_bytes=None):
    # All submitted names are single path components. Pin the source directory
    # and open each file without following links or blocking on special files.
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(target.name, flags, dir_fd=source_fd)
    except OSError as exc:
        raise ValueError("缺少普通文件或遇到软链接") from exc
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_size or
                (max_bytes is not None and info.st_size > max_bytes)):
            raise ValueError("附件为空、不是独立普通文件或超出记录长度")
        output = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(output, "wb") as destination:
            remaining = info.st_size
            while remaining:
                block = source.read(min(remaining, 1 << 20))
                if not block:
                    raise ValueError("附件在接收时发生变化")
                destination.write(block)
                remaining -= len(block)
            if source.read(1):
                raise ValueError("附件在接收时发生变化")
            destination.flush()
            os.fsync(output)


def receive(row, source_fd, dest, trust, key):
    info = os.fstat(source_fd)
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise ValueError("复核目录应由当前用户独占，建议权限 0700")
    record, signature = dest/"result.json", dest/"review.sig"
    copy_file(source_fd, record, 4 << 20)
    copy_file(source_fd, signature, 65536)
    try:
        data = signed_record.record(signed_record.verified_bytes(record, signature, key))
    except (OSError, SystemExit, subprocess.SubprocessError) as exc:
        raise ValueError("签名核验失败或原文无效") from exc
    if (data.get("review_schema") != a.REVIEW_SCHEMA or data.get("case_id") != row["id"] or
            any(data.get(k) != v for k, v in media(trust).items())):
        raise ValueError("表单、场景、源码或已核准发行介质不符")
    names = a.attachment_names(data.get("evidence"))
    if set(os.listdir(source_fd)) != names | {"result.json", "review.sig"}:
        raise ValueError("复核目录缺少附件或存在清单外文件")
    for name in sorted(names):
        copy_file(source_fd, dest/name)
    a.checked(row, record, key)
    return a.digest(record)


def sync_folder(folder):
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def submit(row, folder, trust):
    validate_location(row, folder)
    key = Path(os.getenv("RECON_ACCEPTANCE_REVIEW_KEY") or "/etc/recon/acceptance-review.pub")
    if not key.is_absolute() or key.is_relative_to(folder) or key.is_relative_to(a.EVIDENCE):
        raise ValueError("可信公钥必须从签收目录和验收台账之外独立提供")
    if a.EVIDENCE.resolve() != a.EVIDENCE:
        raise ValueError("验收台账不接受软链接")
    a.EVIDENCE.mkdir(mode=0o700, exist_ok=True)
    # Extra nesting keeps partial submissions outside the report's run pattern.
    with tempfile.TemporaryDirectory(dir=a.EVIDENCE, prefix=".receive-") as tmp:
        staging = Path(tmp)/"new"
        staging.mkdir(mode=0o700)
        dest = staging/row["id"]
        dest.mkdir(mode=0o700)
        source_fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            digest = receive(row, source_fd, dest, trust, key)
        finally:
            os.close(source_fd)
        sync_folder(dest)
        sync_folder(staging)
        ledger_fd = os.open(a.EVIDENCE, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(ledger_fd, fcntl.LOCK_EX)
            if any(entry[3] == digest for entry in a.verified_records(a.cases())):
                raise ValueError("已收存相同原文，拒绝重复归档")
            rid = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ-") + secrets.token_hex(4)
            target = a.EVIDENCE/rid
            if os.path.lexists(target):
                raise ValueError("运行号已存在")
            staging.rename(target)
            os.fsync(ledger_fd)
        finally:
            os.close(ledger_fd)
    return target/row["id"]/"result.json"


def main(action):
    row = a.cases().get(os.getenv("CASE"))
    if row is None or not os.getenv("RELEASE_DIR") or not os.getenv("RECON_REVIEW_DIR"):
        raise ValueError("请指定 CASE、RELEASE_DIR 和 RECON_REVIEW_DIR")
    folder = Path(os.environ["RECON_REVIEW_DIR"])
    validate_location(row, folder)
    package = Path(os.environ["RELEASE_DIR"]).absolute()
    version = os.environ["VERSION"]
    if package.resolve() != package:
        raise ValueError("发行目录不能使用软链接")
    release.main("verify", package, version)
    release.check_sources(a.ROOT, package/"SOURCE.sha256")
    trust = dict(version=version, release_sha256=a.digest(package/"CHECKSUMS"),
                 source_sha256=a.digest(package/"SOURCE.sha256"))
    if action == "acceptance-form":
        prepare(row, folder, trust)
        print(row["id"], "NOT_RUN 已生成空表 result.json。需独立复核和外部签名。")
    elif action == "acceptance-import":
        path = submit(row, folder, trust)
        print(row["id"], "已核对签名、原文及附件", path.relative_to(a.ROOT))
    else:
        raise ValueError("未知复核动作")


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main(*sys.argv[1:])
    except (KeyError, TypeError, AttributeError, OSError, subprocess.SubprocessError) as exc:
        sys.exit("复核未完成，请核对目录、表单和工具。错误类型 " + type(exc).__name__)
    except ValueError as exc:
        sys.exit("复核未完成，" + str(exc))
