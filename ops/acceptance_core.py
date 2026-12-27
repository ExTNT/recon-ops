"""Reproduce A09–A11 from the small, public, synthetic trade files."""
import csv
from hashlib import sha256
import json
from pathlib import Path
import re

if __package__:
    from . import signed_record
else:
    import signed_record

TESTS = Path(__file__).resolve().parents[1]/"tests"
FIXTURES = TESTS/"fixtures"
SCHEMA = "local-2"
RUNS = {"A09": "TestReorderedMatched", "A10": "TestOffset", "A11": "TestMatch"}
CLI_ARGS = ["check","--scope","TEST01","--business-date","2026-12-18","--input","tests/fixtures/offset"]


def record(raw):
    try:
        return signed_record.record(raw)
    except SystemExit as err:
        raise ValueError("验收附件不是唯一字段的 JSON 对象") from err


def equal(actual, expected, reason):
    # Numeric 1, 1.0 and true must never stand in for each other in evidence.
    if json.dumps(actual,sort_keys=True,allow_nan=False) != json.dumps(expected,sort_keys=True,allow_nan=False):
        raise ValueError(reason)


def compact(value):
    return json.dumps(value, separators=(",",":")).encode()


def fixed(name):
    return {f"{side}/{file}": sha256((FIXTURES/name/side/file).read_bytes()).hexdigest()
            for side in ("A","B") for file in ("manifest.json","trades-001.csv")}


def expected_inputs(case):
    if case != "A09":
        name = {"A10":"offset","A11":"multicurrency"}[case]
        return {name:fixed(name)}
    # The report test creates a matched B from A twice and recomputes the
    # manifest checksum after reversing the physical order in the second run.
    base = FIXTURES/"offset"/"A"
    manifest = record((base/"manifest.json").read_bytes())
    manifest["source"] = "B"
    header, first, second = (base/"trades-001.csv").read_bytes().splitlines(keepends=True)
    side_a = {k:v for k,v in fixed("offset").items() if k.startswith("A/")}
    expected = {}
    for label, data in (("ordered",first+second),("reordered",second+first)):
        digest = sha256(header + data).hexdigest()
        manifest["parts"][0]["sha256"] = digest
        expected[label] = side_a | {"B/manifest.json":sha256(compact(manifest)).hexdigest(),
                                   "B/trades-001.csv":digest}
    return expected


def rows(name,side):
    with (FIXTURES/name/side/"trades-001.csv").open(newline="") as file:
        return list(csv.DictReader(file))


def controls(a,b,matched):
    # For A09 every record matches. For A11 every record contributes to the
    # differences. Sum each currency/security independently with Python integers.
    rules = [("AMOUNT","currency","amount_minor","MINOR"),
             ("QUANTITY","security_id","quantity","UNIT")]
    result = []
    for kind,field,value,unit in rules:
        for key in sorted({t[field] for t in a+b}):
            left,right = (sum(int(t[value]) for t in records if t[field]==key) for records in (a,b))
            result.append(dict(kind=kind,key=key,unit=unit,a=str(left),b=str(right),
                               diff_a="0" if matched else str(left),diff_b="0" if matched else str(right),
                               delta=str(left-right)))
    return result


def expected_observation(case):
    if case=="A09":
        a = rows("offset","A")
        total = str(sum(int(t["amount_minor"]) for t in a))
        summary = dict(result="MATCHED",count_a=len(a),count_b=len(a),matched=len(a),different=0,
                       only_a=0,only_b=0,total_a_minor=total,total_b_minor=total,conserved=True)
        records = [[a[0]["scope_id"],a[0]["business_date"],"v1"], *controls(a,a,True), summary]
        content = sha256(b"".join(compact(row)+b"\n" for row in records)).hexdigest()
        return {"content_digests":[content,content],"runs":[summary,summary]}
    if case=="A10":
        result = record((TESTS/"golden/offset.json").read_bytes())
        for side in ("A","B"):
            for n,(diff,trade) in enumerate(zip(result["differences"],rows("offset",side),strict=True),2):
                diff[side.lower()] = {k:v for k,v in trade.items() if k not in {"scope_id","business_date"}}
                diff[side.lower()].update(part_no=1,line=n)
        return result
    if case=="A11":
        a,b = (rows("multicurrency",side) for side in ("A","B"))
        def indexed(trades):
            fields = ("scope_id","business_date","market","trade_id","sub_id")
            return {tuple(t[field] for field in fields):t for t in trades}
        left,right = indexed(a),indexed(b)
        common = left.keys() & right.keys()
        if len(left)!=len(a) or len(right)!=len(b) or any(left[k]==right[k] for k in common):
            raise ValueError("多币种样例存在重复键或相同明细")
        summary = dict(result="DIFF",count_a=len(a),count_b=len(b),matched=0,different=len(common),
                       only_a=len(left)-len(common),only_b=len(right)-len(common),conserved=True)
        return {"summary":summary,"controls":controls(a,b,False)}
    raise ValueError("未知本地对账项目")


def validate(case,observed,inputs,legacy=False):
    expected = fixed("offset") if legacy else expected_inputs(case)
    equal(inputs,expected,"对账样例文件摘要不符")
    equal(observed,expected_observation(case),"对账明细、内容摘要或控制表与样例不一致")


def capture(case,output):
    def value(label):
        lines = re.findall(rf"^\s*[\w.]+\.go:\d+: {label} {case} (.*)$",output,re.M)
        if len(lines)!=1:
            raise ValueError("缺少唯一的对账输入或观测结果")
        return record(lines[0])
    observed,inputs = value("OBSERVED"),value("INPUTS")
    validate(case,observed,inputs)
    return observed,inputs


def check(item,base,files):
    case = item["case_id"]
    legacy = "observation_schema" not in item
    if not legacy and item["observation_schema"] != SCHEMA:
        raise ValueError("对账观测记录版本不符")
    if item.get("environment")!="local" or "inputs.json" not in files or not re.fullmatch(
            r"[a-f0-9]{64}",str(item.get("source_digest"))):
        raise ValueError("本地执行环境、源代码或输入文件摘要缺失")
    tests = (base/"tests.log").read_text()
    hits = re.findall(rf"^--- (\w+): {RUNS[case]} \([0-9.]+s\)$",tests,re.M)
    if hits != ["PASS"]:
        raise ValueError("对账测试未唯一通过")
    validate(case,item["observed"],record((base/"inputs.json").read_bytes()),legacy)
    if case=="A10":
        if "cli.json" not in files or not re.fullmatch(r"[a-f0-9]{64}",str(item.get("build_digest"))):
            raise ValueError("缺少可执行文件摘要或命令行结果")
        equal(record((base/"cli.json").read_bytes()),
              {"args":CLI_ARGS,"exit_codes":{"offset":0,"bad-scope":2,"scratch-limit":3}},
              "命令行参数或退出码不符")


def measurements(case, data):
    summary = data["runs"][0] if case=="A09" else data["summary"] if case=="A11" else data
    result = {k:summary[k] for k in ("count_a","count_b","matched","different","only_a","only_b","conserved")}
    if case=="A09":
        result.update(content_digest=data["content_digests"][0],runs=len(data["runs"]))
    elif case=="A10":
        result.update(deltas_minor=[d["delta_minor"] for d in data["differences"]])
    else:
        result.update(control_groups=len(data["controls"]))
    return result
