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


def command(case):
    # Inputs never supply executable names or an installed instance address.
    if case=="A17":
        return ["make","test-stack"]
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
    for name in ('api_logout_checked','unauthorized_download_denied'):
        if privacy.get(name) is not True:
            raise ValueError("令牌撤销或下载授权检查缺失")
        observed[name] = True
    safe = {k:record[k] for k in ('browser','revisions','receipts','first','second','stale_approval_guarded',
                                  'resumed','audited_views')}
    return dict(safe,privacy=observed)


def run(case):
    args = command(case)
    start = time.monotonic()
    record = dict(case=case, status="FAIL", command=" ".join(args), environment="isolated-stack",
                  started_at=datetime.now(timezone.utc).isoformat(), exit_code=None)
    try:
        env = {k:v for k,v in os.environ.items() if not k.startswith("E2E_") or k=="E2E_CHROMIUM"}
        p = subprocess.run(args,cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                           text=True, errors="replace", timeout=900)
        record["exit_code"] = p.returncode
        if p.returncode:
            record["status"] = "BLOCKED" if "BLOCKED" in p.stdout else "FAIL"
        else:
            rows = [line for line in p.stdout.splitlines() if line.startswith('{"revisions":')]
            if len(rows) != 1:
                raise ValueError('没有唯一的浏览器结果')
            measured = browser(json.loads(rows[0]))
            logs = measured['privacy']
            if (f"isolated log privacy checks passed for {logs['log_files']} files, {logs['log_lines']} lines" not in p.stdout
                    or "original assignments, assignment events = 2|2|1|2|2|1|1" not in p.stdout):
                raise ValueError('缺少对应日志核对或数据库核验')
            for filename,artifact in [('go_sha256','bin/recon'), ('war_sha256','portal/target/ops.war')]:
                with (ROOT/artifact).open('rb') as fd:
                    record[filename] = hashlib.file_digest(fd,'sha256').hexdigest()
            record.update(status="PASS", observed=measured)
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        # Never retain command output, browser bodies or error text.
        record["failure"] = type(exc).__name__
    record['elapsed_ms'] = int((time.monotonic()-start)*1000)
    return record


def checked(record, path):
    """Technical results can never satisfy the signed operator check."""
    proof = record.get('technical')
    if proof is None:
        return
    if isinstance(proof,dict) and (proof.get('environment')=='isolated-guest' or proof.get('case')=='A20'):
        if __package__:
            from . import lab_record, load_record, signed_record
        else:
            import lab_record, load_record, signed_record
        item=path.parent/'technical.json'
        if item.is_symlink() or not item.is_file() or item.stat().st_size>1048576:
            raise ValueError("隔离实测文件缺失")
        raw=item.read_bytes()
        try:
            stored=signed_record.record(raw)
        except SystemExit as exc:
            raise ValueError("隔离实测文件无效") from exc
        if ([e['sha256'] for e in record['evidence'] if e['file']==item.name] !=
                [hashlib.sha256(raw).hexdigest()] or json.dumps(stored,sort_keys=True)!=json.dumps(proof,sort_keys=True)):
            raise ValueError("隔离实测文件摘要或内容不符")
        if proof.get('case')=='A20':
            load_record.validate(proof)
            if record["case_id"]!='A20' or (proof['status']=='FAIL' and record['status']!='FAIL'):
                raise ValueError("容量证据场景或失败状态不匹配")
            return
        data=proof.copy()
        case=data.pop("case",None)
        if case!=record["case_id"] or case not in lab_record.ACTIONS[lab_record.validate(data)]:
            raise ValueError("客机证据场景不匹配")
        return
    if (not isinstance(proof,dict) or proof.get('status') not in ('PASS','BLOCKED','FAIL') or
            proof.get('case') != record['case_id'] or proof.get('environment') != "isolated-stack" or
            proof.get('command') != " ".join(command(record['case_id']))):
        raise ValueError("技术实测身份不符")
    item=path.parent/'technical.json'
    if (item.is_symlink() or not item.is_file() or
            [e['sha256'] for e in record['evidence'] if e['file']==item.name] !=
            [hashlib.sha256(item.read_bytes()).hexdigest()] or json.loads(item.read_bytes()) != proof):
        raise ValueError("技术实测证据与记录不一致")
    if proof['status']=='PASS':
        if (proof.get('exit_code') != 0 or not proof.get('started_at') or
                type(proof.get('elapsed_ms')) is not int or proof['elapsed_ms'] < 1 or
                any(not isinstance(proof.get(key),str) or not re.fullmatch('[a-f0-9]{64}',proof[key])
                    for key in ('go_sha256','war_sha256')) or
                browser(proof.get('observed')) != proof['observed']):
            raise ValueError("缺少执行结果或可复核的制品摘要")
