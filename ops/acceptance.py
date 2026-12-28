#!/usr/bin/env python3
"""Run one check, group outstanding automatic checks, or issue a manual checklist."""
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time

if __package__:
    from . import signed_record, technical, lab_record, load_record, acceptance_pg, acceptance_core, release
else:
    import signed_record, technical, lab_record, load_record, acceptance_pg, acceptance_core, release

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence"
INDEX = ROOT / "tests/acceptance/index.yaml"  # JSON subset of YAML 1.2
STATUS = ("NOT_RUN", "PASS", "FAIL", "BLOCKED")
REVIEW_SCHEMA = "operator-1"
SAFE = {
    "local": {"test-core"},
    "postgres": {"test-scan", "test-ingest", "test-fault", "test-publish", "test-lease",
                 "test-cases", "test-delivery", "test-auth"},
}
MANUAL = {
    "A17": "需授权人员复核门户、下载、脱敏和日志",
    "A18": "需复核断网空机安装、重装和完整发行包的浏览器记录",
    "A19": "需版本负责人复核兼容旧版、变更单与隔离回退演练",
    "A20": "需在目标主机测量齐件至候选的完整链路",
    "A22": "需运维复核原盘重启、租约接管及漏批补跑时序",
    "A23": "需独立介质、连续 WAL 和异盘恢复证据",
    "A24": "需五个连续有效业务日的独立人工复核",
    "A25": "需授权变更窗口和单一输出者核对",
    "A26": "需另一位值班人员按手册独立演练并签收",
}

def dump(value):
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"

def digest(path):
    h = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1048576), b""):
            h.update(block)
    return h.hexdigest()

def cases():
    rows = json.loads(INDEX.read_text())
    ids = [row["id"] for row in rows]
    if ids != [f"A{i:02d}" for i in range(1,27)]:
        raise ValueError("A01–A26 编号不完整")
    return dict(zip(ids, rows))

def runner(row):
    cmd = row["runner"].split()
    if len(cmd) != 2 or cmd[0] != "make" or cmd[1] not in SAFE.get(row["environment"], set()):
        raise ValueError("仅允许执行本地或隔离库测试")
    return cmd


def group_command(index, ids):
    """Use indexed targets only. Never include a manual check or mix environments."""
    if (not isinstance(ids, list) or not ids
            or any(not isinstance(c, str) or c not in index or c in MANUAL for c in ids)
            or ids != sorted(set(ids)) or len({index[c]["environment"] for c in ids}) != 1):
        raise ValueError("自动验收分组无效")
    targets = dict.fromkeys(runner(index[c])[1] for c in ids)
    return ["make", "-j1", *targets]


def verify_command(row, item):
    if "batch_cases" in item:
        ids = item["batch_cases"]
        expected = group_command(cases(), ids)
        if row["id"] not in ids or runner(row)[1] not in expected[2:]:
            raise ValueError("分组未执行当前场景")
    else:
        expected = runner(row)
    if item.get("command") != " ".join(expected):
        raise ValueError("自动项缺少有效命令")

def commit():
    if not (ROOT/".git").exists():
        return None
    try:
        value = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], capture_output=True, text=True, cwd=ROOT)
    except FileNotFoundError:
        return None
    return value.stdout.strip() if value.returncode == 0 else None

class SourceInventoryError(ValueError):
    """Source identity unavailable or changed during this acceptance run."""


def source_digest():
    # Bind the tested tree to the same inventory the release builder uses.
    # Never rely on a previously generated manifest or a clean-looking Git HEAD.
    try:
        manifest = release.source_manifest(ROOT)
    except (OSError, SystemExit) as exc:
        raise SourceInventoryError("无法核对发行源码清单") from exc
    return sha256(manifest.encode("utf-8")).hexdigest()

def check_source(before):
    if before != source_digest():
        raise SourceInventoryError("验收过程中源码清单发生变化")

def acquire(row, directory, result, stack=None):
    case = row["id"]
    if row["environment"] == "operator" or case in MANUAL:
        result["status"] = "BLOCKED"
        result["blocker"] = MANUAL.get(case, "需人工复核")
        checklist = f"""# {case} {row['scenario']}

- [ ] 核对授权范围、隔离实例、版本、日期和操作者
- [ ] {row['assertions']}
- [ ] 归档证据并记录摘要，至少包含{row['evidence']}
- [ ] 记录未决项、实际结果和独立复核人

本次仅生成核对清单。相关入口为 `{row['runner']}`。
"""
        (directory/"checklist.md").write_text(checklist)
        if os.getenv("RECON_LAB_RECORD") and case in ("A18","A19","A22","A23","A25"):
            proof=lab_record.proof_for(case,Path(os.environ["RECON_LAB_RECORD"]).absolute())
            result["technical"]=proof
            (directory/"technical.json").write_text(dump(proof))
            print(case,"隔离客机实测",proof["status"],proof["command"],proof["version"],"现场复核待办")
        if case=="A20" and os.getenv("QUALIFY_DIR"):
            proof=load_record.proof_for(os.environ["QUALIFY_DIR"])
            result["technical"]=proof
            (directory/"technical.json").write_text(dump(proof))
            if proof['status']=='FAIL':
                result.update(status="FAIL",blocker="三轮峰值中至少一轮未达到容量目标")
            print(case,proof['environment'],proof['status'],proof['version'],"现场复核待办")
        if case=="A17" or (case in ("A24","A26") and os.getenv("RECON_LOCAL_TECHNICAL")=="1"):
            proof = technical.run(case) if stack is None else stack[case]
            result["technical"]=proof
            (directory/"technical.json").write_text(dump(proof))
            if proof["status"] == "FAIL":
                result.update(status="FAIL",blocker="隔离技术检查失败，须定位并复验")
            print(case,"隔离技术实测",proof['status'],"独立复核待办")
        return
    cmd = runner(row)
    result["command"] = " ".join(cmd)
    result["source_digest"] = source_digest()
    # PG runners may execute the entire race suite plus fault isolation and
    # cleanup. This outer process deadline is independent of A20 measurements.
    timeout = 2400 if row["environment"] == "postgres" else 900
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          errors="replace", cwd=ROOT, timeout=timeout)
    observe_automatic(row, directory, result, proc)


def observe_automatic(row, directory, result, proc):
    case = row["id"]
    result["exit_code"] = proc.returncode
    # Store test identities and outcomes only. Business payloads and log
    # messages from other test cases do not belong to this evidence bundle.
    trace = [line.strip() for line in proc.stdout.splitlines() if re.match(
        r"^\s*(?:--- (PASS|FAIL|SKIP): Test[\w/]+ ?\(|(?:ok|FAIL)\s+recon/)", line)]
    (directory/"tests.log").write_text("\n".join(trace) + "\n")
    if proc.returncode:
        result["status"] = "BLOCKED" if "BLOCKED" in proc.stdout else "FAIL"
        result["blocker"] = "缺少测试前提，单独执行对应命令查看详情" if result["status"] == "BLOCKED" else None
        result["observed"] = {"test_exit": proc.returncode}
        return
    if row["environment"] == "local":
        result["observation_schema"]=acceptance_core.SCHEMA
        result["observed"],inputs = acceptance_core.capture(case,proc.stdout)
        (directory/"inputs.json").write_text(dump(inputs))
        if case == "A10":
            verify_cli(directory, result)
        acceptance_core.check(result,directory,{p.name for p in directory.iterdir()})
    else:
        # A group may include a standalone schema probe. Only the separate
        # service run emits the canonical workflow measurements for A07/A08.
        if proc.stdout.splitlines().count("PostgreSQL 16 service · Unix socket and separate clients · db") != 1:
            result.update(status="BLOCKED", blocker="缺少唯一的多连接 PostgreSQL 16 工作流")
            return
        # Each integration test emits the marker only after its business
        # assertions. A passing unrelated package or skipped test is insufficient.
        marked = re.findall(rf"^\s*\S+\.go:\d+: EVIDENCE {case}\s*$", proc.stdout, re.M)
        if len(marked) != 1:
            result["status"] = "BLOCKED"
            result["blocker"] = "测试集结束但缺少该场景完整断言的执行记录"
            return
        # A03 uses a separate single-user PG16 instance in internal/ingest.
        if case=="A03":
            result["environment"]="postgres-standalone"
        measurements = acceptance_pg.capture(case,proc.stdout)
        result["observation_schema"]="postgres-2"
        result["observed"] = {"marker": marked[0].strip(), "assertions": row["assertions"],
                              "measurements": measurements}
        if case=="A21":
            result["observation_schema"]=acceptance_pg.CAPACITY_SCHEMA
            result["observed"]["capacity"]=acceptance_pg.capture_capacity(proc.stdout)
    (directory/"observed.json").write_text(dump(result["observed"]))
    check_source(result["source_digest"])
    result["status"] = "PASS"

def verify_cli(directory, result):
    args = acceptance_core.CLI_ARGS
    with tempfile.TemporaryDirectory() as root:
        binary = Path(root)/"recon"
        build = ["go","build","-buildvcs=false","-trimpath","-o",str(binary),"./cmd/recon"]
        subprocess.run(build, cwd=ROOT, timeout=300, check=True, capture_output=True)
        result["build_digest"] = digest(binary)
        checks = {}
        for name, extra, expected in [("offset",[],0), ("bad-scope",["--scope","INVALID"],2),
                                      ("scratch-limit",["--disk-bytes","1"],3)]:
            proc = subprocess.run([binary]+args+extra, cwd=ROOT, timeout=30, capture_output=True)
            checks[name] = proc.returncode
            if proc.returncode != expected:
                raise ValueError("退出码错误")
            if name == "offset":
                acceptance_core.equal(acceptance_core.record(proc.stdout),result["observed"],"命令行输出与引擎结果不符")
        (directory/"cli.json").write_text(dump({"args":args, "exit_codes":checks}))

def execute(row):
    return execute_rows([row])


def execute_rows(rows, source=None):
    start = datetime.now(timezone.utc)
    tick = time.monotonic()
    rid = start.strftime("%Y%m%dT%H%M%S.%fZ") + "-" + secrets.token_hex(4)
    head = commit()
    failure = None
    stack = None
    if source is not None:
        ids = [row["id"] for row in rows]
        cmd = group_command(cases(), ids)
        print(rid, *cmd, "覆盖", *ids, flush=True)
        try:
            check_source(source)
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                  errors="replace", cwd=ROOT,
                                  timeout=2400 if rows[0]["environment"] == "postgres" else 900)
            check_source(source)
        except (OSError, subprocess.SubprocessError, ValueError) as err:
            failure = err
    elif (tuple(row["id"] for row in rows) == technical.STACK_CASES
          and os.getenv("RECON_LOCAL_TECHNICAL") == "1"):
        stack = technical.run_checks(technical.STACK_CASES)
    elif len(rows) != 1:
        raise ValueError("批量验收须绑定源码清单")
    statuses = set()
    for row in rows:
        case = row["id"]
        d = EVIDENCE/rid/case
        d.mkdir(parents=True, mode=0o700)
        res = dict(case_id=case, task_ids=row["task_ids"], status="NOT_RUN", environment=row["environment"],
                   commit=head, build_digest=None, command=None, observed=None, expected=row["assertions"],
                   exit_code=None, started_at=start.isoformat(), elapsed_ms=None, evidence=[], reviewer=None, blocker=None)
        try:
            if source is None:
                acquire(row,d,res,stack)
            else:
                res.update(batch_cases=ids, command=" ".join(cmd), source_digest=source)
                if failure is not None:
                    raise failure
                observe_automatic(row,d,res,proc)
        except (OSError, subprocess.SubprocessError, ValueError) as err:
            res.update(status="FAIL", observed={"error_type":type(err).__name__})
            if isinstance(err, SourceInventoryError):
                res["blocker"] = "发行源码清单缺失、异常或在测试期间发生变化"
            if isinstance(err, subprocess.CalledProcessError):
                res.update(exit_code=err.returncode)
        res["elapsed_ms"] = int((time.monotonic()-tick)*1000)
        res["evidence"] = [{"file":p.name, "sha256":digest(p)} for p in sorted(d.iterdir())]
        publish_summary(d/"result.json",dump(res),0o600)
        print(f"{case} {res['status']}  {d.relative_to(ROOT)}/result.json")
        if res["blocker"]:
            print(res["blocker"])
        statuses.add(res["status"])
    return 1 if "FAIL" in statuses else 3 if "BLOCKED" in statuses else 0

def attachment_names(items):
    names = set()
    if not isinstance(items, list):
        raise ValueError("证据清单格式无效")
    for item in items:
        if not isinstance(item, dict) or set(item) != {"file", "sha256"}:
            raise ValueError("证据清单字段无效")
        name = item["file"]
        if (not isinstance(name, str) or not name or Path(name).name != name or
                name in names or name in ("..", "result.json", "review.sig") or
                "\\" in name or any(ord(c) < 32 or ord(c) == 127 for c in name) or
                not isinstance(item["sha256"], str) or not re.fullmatch("[a-f0-9]{64}", item["sha256"])):
            raise ValueError("证据文件名或摘要不符")
        names.add(name)
    return names


def verify_endorsement(row, path, raw, data, files, review_key):
    if not data.get("reviewer"):
        raise ValueError("人工项缺少复核人")
    key = Path(review_key or os.getenv("RECON_ACCEPTANCE_REVIEW_KEY") or "/etc/recon/acceptance-review.pub")
    try:
        signed_record.reviewers(data.get("operator"), data["reviewer"])
        if raw != signed_record.verified_bytes(path, path.parent/"review.sig", key):
            raise ValueError("人工签收原文发生变化")
    except (OSError, SystemExit, subprocess.SubprocessError) as err:
        raise ValueError("人工项缺少有效独立复核签名或人员标识") from err
    if not files - {"checklist.md", "technical.json"}:
        raise ValueError("人工签收需要独立附件，清单和自动测量不足")
    if "review_schema" not in data:
        return  # Original signed ledger entries retain their original format.
    if (data["review_schema"] != REVIEW_SCHEMA or data.get("environment") != "operator" or
            data.get("expected") != row["assertions"] or data["status"] == "NOT_RUN" or
            not isinstance(data.get("observed"), dict) or not data["observed"] or
            type(data.get("elapsed_ms")) is not int or data["elapsed_ms"] <= 0 or
            not isinstance(data.get("version"), str) or
            not re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+(-[a-zA-Z0-9.-]+)?", data["version"])):
        raise ValueError("人工复核表缺少现场结果、时间或版本")
    for field in ("build_digest", "source_digest", "input_sha256"):
        value = data.get(field)
        if field == "input_sha256" and value is None:
            continue
        if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{64}", value):
            raise ValueError("人工复核摘要无效")
    if data.get("technical", {}).get("release_sha256", data["build_digest"]) != data["build_digest"]:
        raise ValueError("技术实测与签收介质不一致")
    started, _ = run_order(data, "")
    remaining = datetime.now(timezone.utc) - started
    if data["elapsed_ms"] > remaining.total_seconds() * 1000:
        raise ValueError("复核完成时间在未来")
    blocker = data.get("blocker")
    if data["status"] == "PASS":
        if blocker is not None:
            raise ValueError("仍有未决项，无法接收通过记录")
    elif not isinstance(blocker, str) or not blocker.strip():
        raise ValueError("失败或受阻须记录原因")


def checked(row,path,review_key=None):
    raw = path.read_bytes()
    try:
        r = signed_record.record(raw)
    except SystemExit as e:
        raise ValueError("验收记录格式异常或含有重复字段") from e
    if r["status"] not in STATUS or r["case_id"] != path.parent.name or r["case_id"] != row["id"] or r["task_ids"] != row["task_ids"]:
        raise ValueError("验收记录身份或状态不匹配")
    # Preserve the failed and blocked attempts with the same integrity checks.
    items = r.get("evidence", [])
    files = attachment_names(items)
    for item in items:
        p = path.parent/item["file"]
        if (not p.is_file() or p.is_symlink() or (r["status"] == "PASS" and not p.stat().st_size)
                or digest(p) != item["sha256"]):
            raise ValueError("证据缺失或摘要不匹配")
    technical.checked(r,path)
    manual = row["environment"] == "operator"
    if "review_schema" in r and not manual:
        raise ValueError("自动项不得作为人工复核表")
    if manual and (r["status"] == "PASS" or "review_schema" in r):
        verify_endorsement(row, path, raw, r, files, review_key)
    if r["status"] == "PASS":
        if row["id"] in ("A07","A08") and r.get("environment") != "postgres":
            raise ValueError("并发项必须在多连接环境执行")
        if not (r.get("observed") and r.get("evidence") and r.get("started_at")):
            raise ValueError("通过记录缺少实际结果、时间或证据")
        if not manual:
            verify_command(row, r)
            if type(r.get("exit_code")) is not int or r.get("exit_code") != 0:
                raise ValueError("自动项缺少有效命令或成功退出码")
            if not {"tests.log","observed.json"}.issubset(files) or "--- PASS: Test" not in (path.parent/"tests.log").read_text():
                raise ValueError("自动验收缺少测试记录")
            acceptance_core.equal(acceptance_core.record((path.parent/"observed.json").read_bytes()),
                                  r["observed"],"结果和证据不一致")
            if row["environment"]=="local":
                acceptance_core.check(r,path.parent,files)
            elif row["environment"]=="postgres":
                observed=r["observed"]
                if (not isinstance(observed,dict) or observed.get("assertions")!=row["assertions"] or
                        not isinstance(observed.get("marker"),str) or
                        not re.fullmatch(r"[a-zA-Z0-9_]+[.]go:[0-9]+: EVIDENCE "+row["id"],observed["marker"])):
                    raise ValueError("数据库断言缺失或场景不符")
                # Earlier executions only recorded a test marker and assertion.
                # Do not manufacture retrospectively measured values for them.
                if "observation_schema" in r or "measurements" in observed:
                    if r.get("observation_schema")==acceptance_pg.CAPACITY_SCHEMA and row["id"]=="A21":
                        acceptance_pg.check_capacity(observed.get("capacity"))
                    elif r.get("observation_schema")!="postgres-2" or "capacity" in observed:
                        raise ValueError("数据库观测记录版本不符")
                    acceptance_pg.check(row["id"],observed.get("measurements"))
    return r

def run_order(item,run):
    stamp=item.get("started_at")
    if not isinstance(stamp,str):
        raise ValueError("执行时间缺失")
    started=datetime.fromisoformat(stamp)
    if started.tzinfo is None:
        raise ValueError("执行时间需要时区")
    return started.astimezone(timezone.utc),run


def technical_result(t):
    if not t or t["status"]!="PASS":
        return None
    m=t["observed"]
    if t["case"]=="A17":
        return f"隔离浏览器 · {m['privacy']['gateway_json']} 次 JSON 响应，{m['privacy']['log_lines']} 行日志"
    if t["case"]=="A24":
        return f"合成 {m['valid_days']} 日 · 差异 {m['differences']} 条，发件 {m['dispatched']} 条"
    if t["case"]=="A26":
        return f"合成 TEST · 交接文件 {m['document_count']} 份，已签收批次 {m['test_batches']} 个"
    if t["case"]=="A20":
        kind={"rootless-podman-native-loopback":"原生 Podman",
              "rootless-k3s-native-loopback":"本机非特权 K3s",
              "isolated-k3s":"隔离安装 K3s"}[t["environment"]]
        return f"{kind} {t['version']} · 峰值最慢 {m['slowest_candidate_seconds']:.3f} 秒"
    label=f"隔离客机 {t['profile']} · {t['version']}"
    if t["case"]=="A18":
        return label+f" · {m['controllers']} 个控制器，{m['browser']['receipts']} 条签收"
    if t["case"]=="A22":
        return label+f" · 补跑核验 {m['catchup_seconds']:.2f} 秒"
    if t["case"]=="A23":
        return label+f" · 共享宿主介质，耗时 {m['elapsed_seconds']:.2f} 秒"
    return label+f" · 上一版 {t['previous']}"


def summary(row,item,run):
    # Only the case registry and typed technical fields can enter the public
    # report. A reviewer may have supplied sensitive details in a private note.
    environment=row["environment"]
    if environment=="postgres" and item.get("environment")=="postgres-standalone":
        environment="postgres-standalone"
    proof=item.get("technical",{})
    result=dict(id=row['id'],status=item["status"],run=run,environment=environment,
                scenario=row["scenario"],runner=row["runner"],technical=proof.get("status"),
                measurement=technical_result(proof))
    if item["status"]=="PASS" and item.get("observation_schema") in ("postgres-2",acceptance_pg.CAPACITY_SCHEMA):
        values=item["observed"]["measurements"]
        acceptance_pg.check(row["id"],values)
        result["measurements"]=values
        if item["observation_schema"]==acceptance_pg.CAPACITY_SCHEMA:
            capacity=item["observed"]["capacity"]
            acceptance_pg.check_capacity(capacity)
            result["measurements"]=values|{"capacity":capacity}
    if item["status"]=="PASS" and item.get("observation_schema")==acceptance_core.SCHEMA:
        result["measurements"]=acceptance_core.measurements(row["id"],item["observed"])
    return result


def verified_records(index):
    """Yield verified records. Keep the original bytes private."""
    if EVIDENCE.is_symlink() or EVIDENCE.resolve()!=EVIDENCE:
        raise ValueError("不接受证据目录软链接")
    for path in sorted(EVIDENCE.glob("*/*/result.json")):
        case=path.parent.name
        if case not in index:
            continue
        run=path.parent.parent.name
        if (path.resolve()!=path or not path.is_file() or
                not re.fullmatch(r"\d{8}T\d{6}[.]\d{6}Z-[a-f0-9]{8}",run)):
            raise ValueError("运行编号无效或证据路径不是普通文件")
        before=digest(path)
        result=checked(index[case],path)
        if digest(path)!=before:
            raise ValueError("验收记录在汇总过程中发生变化")
        yield case,result,run,before


def summarize(index, entries):
    latest = {}
    history = Counter()
    for case,result,run,_ in entries:
        order=run_order(result,run)
        if case not in latest or order>run_order(*latest[case]):
            latest[case] = (result,run)
        history[result["status"]] += 1
    records = []
    for case,row in index.items():
        item,run = latest.get(case,({"status":"NOT_RUN"},None))
        records.append(summary(row,item,run))
    return render(records, history)


def render(records, history):
    counts = Counter(rec["status"] for rec in records)
    totals = " · ".join(f"{name} {counts[name]}" for name in STATUS)
    lines = ["# A01–A26 最新验收记录","",totals,"",
             "postgres-standalone 表示真实 PostgreSQL 16 单用户串行执行。postgres 多连接项须独立启动服务。","",
             f"共保留 {sum(history.values())} 次执行记录，含 {history['FAIL']} 次失败。下表按有时区的执行时间逐项取最新运行，独立于生产签收。",
             "", "受控证据位于 `evidence/<运行号>/<编号>/result.json`。执行 `make acceptance CASE=A10` 可单项复测。",
             "", "技术实测栏是人工验收前另行执行的自动检查。签收项仍需独立复核，详细测量见同一运行目录的 technical.json。",
             "", "|编号|环境|场景|状态|技术实测|运行号|","|---|---|---|---|---|---|"]
    lines.extend(f"|{r['id']}|{r['environment']}|{r['scenario']}|{r['status']}|{r['technical'] or '—'}|{r['run'] or '—'}|" for r in records)
    measurements=[r for r in records if r["measurement"]]
    if measurements:
        lines.extend(["","## 隔离检查范围","","下表仅列技术检查已完成的场景。合成业务日、虚拟磁盘与测试签收均不计作现场证据。",
                      "","|编号|技术检查范围与结果|","|---|---|"])
        lines.extend(f"|{r['id']}|{r['measurement']}|" for r in measurements)
    if any('measurements' in r for r in records):
        lines.extend(["","本地对账和数据库用例的分项实测保存在 `observed.json`，脱敏计数与摘要列入 `evidence/report.json` 的 measurements 字段。"])
    return "\n".join(lines)+"\n",{"counts":{s:counts[s] for s in STATUS},"cases":records},totals


def publish_summary(path,text,mode):
    """A crash may leave the previous report, never a partially rewritten one."""
    if path.resolve()!=path or path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("汇总目标必须为普通文件")
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        temp=Path(f.name)
        try:
            f.write(text.encode("utf-8"))
            f.flush()
            os.fchmod(f.fileno(),mode)
            os.fsync(f.fileno())
            os.replace(temp,path)
            directory=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            temp.unlink(missing_ok=True)


def report(index):
    md,summary_data,totals=summarize(index,verified_records(index))
    publish_summary(ROOT/"docs/acceptance-results.md",md,0o644)
    publish_summary(EVIDENCE/"report.json",dump(summary_data),0o600)
    print(totals)
    return 0


def pending_auto(index, records, source):
    """Use only the latest verified result, from these exact build inputs."""
    latest = {}
    for case, result, run, _ in records:
        if case in MANUAL:
            continue
        if case not in latest or run_order(result, run) > run_order(*latest[case]):
            latest[case] = (result, run)
    pending = []
    for case, row in index.items():
        if case in MANUAL or row["environment"] == "operator":
            continue
        item, run = latest.get(case, ({}, None))
        if (item.get("status") != "PASS" or item.get("source_digest") != source
                or not summary(row, item, run).get("measurements")):
            pending.append(case)
    return pending


def automatic(index):
    source = source_digest()
    pending = pending_auto(index, verified_records(index), source)
    print("构建源码", source)
    for case in index:
        if case not in MANUAL and case not in pending:
            print(case, "已有同版实测，跳过")
    codes = set()
    for env in ("local", "postgres"):
        group = [index[case] for case in pending if index[case]["environment"] == env]
        if not group:
            continue
        code = execute_rows(group, source)
        check_source(source)
        remaining = pending_auto(index, verified_records(index), source)
        if not code and any(row["id"] in remaining for row in group):
            raise ValueError("自动验收结果未通过复核")
        codes.add(code)
    if not codes:
        print("自动验收已完成，未启动测试")
    return 1 if 1 in codes else 3 if 3 in codes else 0

def main():
    os.umask(0o077)
    EVIDENCE.mkdir(mode=0o700,exist_ok=True)
    if EVIDENCE.is_symlink() or EVIDENCE.resolve() != EVIDENCE:
        raise ValueError("不接受证据软链接")
    idx=cases()
    if sys.argv[1:] == ["report"]:
        return report(idx)
    if len(sys.argv)!=2 or (sys.argv[1] not in idx and sys.argv[1] not in ("auto","stack")):
        raise ValueError("请指定 A01–A26")
    # Lock the existing private directory. No stale lock file on interruption.
    fd = os.open(EVIDENCE, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as err:
            raise ValueError("已有验收执行中，请待其结束后检查已完成项") from err
        if sys.argv[1] == "auto":
            return automatic(idx)
        if sys.argv[1] == "stack":
            return execute_rows([idx[case] for case in technical.STACK_CASES])
        return execute(idx[sys.argv[1]])
    finally:
        os.close(fd)

if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError,KeyError,ValueError) as err:
        sys.exit(f"验收中止，{err}")
