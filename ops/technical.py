"""Collect automated measurements alongside an independent release checklist."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
STACK_CASES = ("A17", "A26")


def command(case, *, stack=False):
    # Inputs never supply executable names or an installed instance address.
    if type(stack) is not bool or (stack and case not in STACK_CASES):
        raise ValueError("场景不支持联合浏览器检查")
    if stack:
        return ["make", "handover-local", "test-stack"]
    if case=="A17":
        return ["make","test-stack"]
    if case=="A24":
        return ["make","test-shadow"]
    if case=="A26":
        return ["make","handover-local","test-stack"]
    raise ValueError("没有对应的本地自动检查")


def browser(record):
    if not isinstance(record, dict):
        raise ValueError("缺少浏览器记录")
    if (record.get('revisions') != 2 or record.get('receipts') != 2 or
            record.get('first') != 'DIFF' or record.get('second') != 'MATCHED' or
            record.get('stale_approval_guarded') is not True or record.get('resumed') is not False or
            record.get('audited_views') != 12 or not isinstance(record.get('browser'),str) or
            not re.fullmatch(r'[0-9]+(?:[.][0-9]+){1,3}',record['browser'])):
        raise ValueError('未核实完整双修订浏览器流程')
    privacy = record.get('privacy')
    if not isinstance(privacy,dict):
        raise ValueError('缺少脱敏检查')
    observed = {}
    for name in ('gateway_json','cookie_checks','report_parts','log_files','log_lines'):
        count = privacy.get(name)
        if type(count) is not int or count < 1:
            raise ValueError('实际检查范围为空')
        observed[name] = count
    if observed['report_parts'] != 8 or observed['cookie_checks'] < 8:
        raise ValueError("未核实两份完整报告或独立账号")
    if 'receipt_reloads' in privacy:
        if type(privacy['receipt_reloads']) is not int or privacy['receipt_reloads']!=2:
            raise ValueError("两份签收刷新核对不完整")
        observed['receipt_reloads']=privacy['receipt_reloads']
    for name in ('api_logout_checked','unauthorized_download_denied'):
        if privacy.get(name) is not True:
            raise ValueError("令牌撤销或下载授权检查缺失")
        observed[name] = True
    safe = {k:record[k] for k in ('browser','revisions','receipts','first','second','stale_approval_guarded',
                                  'resumed','audited_views')}
    return dict(safe,privacy=observed)


def synthetic(data, required):
    if not isinstance(data,dict) or any(type(data.get(k)) is not type(v) or data[k]!=v
                                        for k,v in required.items()):
        raise ValueError("合成数据核对不完整")
    return {k:data[k] for k in required}


def shadow(data):
    return synthetic(data,dict(synthetic=True,valid_days=5,first_day="2024-01-04",last_day="2024-01-10",
                               differences=10,shadow_reports=1,dispatched=0,receipts=0,
                               reviewed_mapping=True,eligible_after_invalidation=3))


def handover(data, *, legacy=False):
    return synthetic(data,dict(synthetic=True,test_batches=2,duplicate=1,wrong_version=0,
                               wrong_mode=0,premature=0,document_count=26 if legacy else 27))


def environment(case):
    return "isolated-shadow" if case=="A24" else "isolated-stack"


def artifacts(case):
    if case=="A24":
        return {"query_sha256":"db/shadow.sql","check_sha256":"ops/shadow.py",
                "fixture_sha256":"tests/integration/shadow_check.py",
                "test_sha256":"tests/integration/shadow_test.go"}
    files={"go_sha256":"bin/recon","war_sha256":"portal/target/ops.war"}
    if case=="A26":
        files["query_sha256"]="deploy/backup/handover.sql"
        files["handover_sha256"]="ops/handover.sh"
    return files


def one(pattern,text):
    matches=re.findall(pattern,text,re.M)
    if len(matches)!=1:
        raise ValueError("缺少唯一实测记录")
    return matches[0]


def measure(case,text):
    if case=="A24":
        one(r"^--- PASS: TestShadowChain [(][0-9.]+s[)]$",text)
        return shadow(json.loads(one(r"^\s*shadow_test\.go:\d+: OBSERVED A24 (\{.+\})$",text))), {}
    measured=browser(json.loads(one(r'^(\{"revisions":.+\})$',text)))
    logs=measured['privacy']
    if logs.get("receipt_reloads")!=2:
        raise ValueError("本轮未实际刷新核对两份签收")
    if (f"isolated log privacy checks passed for {logs['log_files']} files, {logs['log_lines']} lines" not in text
            or "original assignments, assignment events = 2|2|1|2|2|1|1" not in text):
        raise ValueError('缺少对应日志核对或数据库核验')
    if case=="A26":
        count,inventory=one(r"^handover files present ([0-9]+) inventory ([a-f0-9]{64})$",text)
        values=json.loads(one(r"^OBSERVED A26 (\{.+\})$",text))
        if not isinstance(values,dict):
            raise ValueError('交接记录格式错误')
        return handover(values|{"document_count":int(count)}), {"inventory_sha256":inventory,"browser":measured}
    return measured, {}


def run(case):
    return run_checks((case,))[case]


def run_checks(ids):
    stack = ids == STACK_CASES
    if not stack and len(ids) != 1:
        raise ValueError("不支持的技术检查组合")
    args = command(ids[0], stack=stack)
    start = time.monotonic()
    stamp = datetime.now(timezone.utc).isoformat()
    records = {c: dict(case=c, status="FAIL", command=" ".join(args), environment=environment(c),
                       started_at=stamp, exit_code=None) for c in ids}
    if stack:
        for record in records.values():
            record["stack_pair"] = True
    try:
        env = {k:v for k,v in os.environ.items() if not k.startswith("E2E_") or k=="E2E_CHROMIUM"}
        p = subprocess.run(args,cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                           text=True, errors="replace", timeout=900)
    except (OSError, subprocess.SubprocessError) as exc:
        # Never retain command output, browser bodies or error text.
        for record in records.values():
            record["failure"] = type(exc).__name__
    else:
        for case, record in records.items():
            record["exit_code"] = p.returncode
            if p.returncode:
                record["status"] = "BLOCKED" if "BLOCKED" in p.stdout else "FAIL"
                continue
            try:
                measured,extra=measure(case,p.stdout)
                for filename,artifact in artifacts(case).items():
                    with (ROOT/artifact).open('rb') as fd:
                        record[filename] = hashlib.file_digest(fd,'sha256').hexdigest()
                record.update(status="PASS", observed=measured, **extra)
            except (OSError, ValueError) as exc:
                record["failure"] = type(exc).__name__
    elapsed = int((time.monotonic()-start)*1000)
    for record in records.values():
        record["elapsed_ms"] = elapsed
    return records


def checked(record, path):
    """Technical results can never satisfy the signed operator check."""
    proof = record.get('technical')
    if proof is None:
        return
    if __package__:
        from . import lab_record, load_record, signed_record
    else:
        import lab_record, load_record, signed_record
    item=path.parent/'technical.json'
    if not isinstance(proof,dict) or item.is_symlink() or not item.is_file() or item.stat().st_size>1048576:
        raise ValueError("隔离实测文件缺失")
    raw=item.read_bytes()
    try:
        stored=signed_record.record(raw)
    except SystemExit as exc:
        raise ValueError("隔离实测文件无效") from exc
    if ([e['sha256'] for e in record['evidence'] if e['file']==item.name] !=
            [hashlib.sha256(raw).hexdigest()] or json.dumps(stored,sort_keys=True)!=json.dumps(proof,sort_keys=True)):
        raise ValueError("隔离实测文件摘要或内容不符")
    case=record['case_id']
    if proof.get("case")!=case or (proof.get("status")=="FAIL" and record.get("status")!="FAIL"):
        raise ValueError("实测场景或失败状态不匹配")
    if case=="A20":
        load_record.validate(proof)
        return
    if proof.get("environment")=="isolated-guest":
        data=proof.copy()
        data.pop("case")
        if case not in lab_record.ACTIONS[lab_record.validate(data)]:
            raise ValueError("客机证据场景不匹配")
        return
    expected_command = command(case, stack=proof.get("stack_pair", False))
    if (proof.get('status') not in ('PASS','BLOCKED','FAIL') or
            proof.get('environment')!=environment(case) or proof.get('command')!=" ".join(expected_command)):
        raise ValueError("技术实测身份不符")
    if proof['status']=='PASS':
        expected=set(artifacts(case))
        check={"A17":browser,"A24":shadow,"A26":handover}[case]
        if case=="A26":
            if "handover_sha256" not in proof:
                # Preserve the original 26-file observations on replay only.
                expected.remove("handover_sha256")
                def check(data):
                    return handover(data,legacy=True)
            expected.add("inventory_sha256")
            if browser(proof.get("browser"))!=proof.get("browser"):
                raise ValueError("缺少交接测试的浏览器记录")
        if (type(proof.get('exit_code')) is not int or proof['exit_code']!=0 or
                not isinstance(proof.get('started_at'),str) or
                datetime.fromisoformat(proof['started_at']).tzinfo is None or
                type(proof.get('elapsed_ms')) is not int or proof['elapsed_ms']<1 or
                any(not isinstance(proof.get(key),str) or not re.fullmatch('[a-f0-9]{64}',proof[key])
                    for key in expected) or check(proof.get('observed'))!=proof['observed']):
            raise ValueError("缺少执行结果或可复核的制品摘要")
