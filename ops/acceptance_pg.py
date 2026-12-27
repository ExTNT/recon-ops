"""Validate safe observations from the private integration fixture at each assertion."""
import re

if __package__:
    from . import signed_record
else:
    import signed_record

# These expectations describe tests/fixtures and the transactions in the
# integration test. The evidence is always parsed from the actual run.
HEX = re.compile("[0-9a-f]{64}")
EXPECTED = {
    "A01": dict(business_date="2026-12-18", scan_at="2026-12-19T00:00:00Z", due_next_day=2, closed_day_due=0),
    "A02": dict(missing_closed=1, zero_manifests=1, count_b=0, only_a=2),
    "A03": dict(incomplete_received=0, missing_part_alerts=1, version_conflicts=1,
                invalid_manifests=1, bad_digests=1, archive_sha256=HEX),
    "A04": dict(duplicate_line=range(2,4), part=1, invalid_records=2, current_report=2),
    "A05": dict(versions=2, first_sha256=HEX, second_sha256=HEX),
    "A06": dict(watermark="2027-04-05", expected_rows=8, missing_open=6, calendar_gaps=0),
    "A07": dict(queued_at_target=1, total_batches=3, current_report=2, target_revision=3),
    "A08": dict(separate_backends=True, stale_token=1, current_token=2,
                stale_progress=0, stale_candidates=0, candidates=1),
    "A12": dict(storage_failures=1, stale_rows=0, retry_candidates=1, current_report=2),
    "A13": dict(before_approval=1, current_report=2, current=1, superseded=1, published_outbox=2),
    "A14": dict(reopened=2, case_events=8, first_receipts=2, published_cases=2, closed_cases=0),
    "A15": dict(receipts=2, distinct_deliveries=2, downloads=2, incomplete=1),
    "A16": dict(denials=5, extra_roles=0, auditor_approvals=0),
    "A21": dict(limited_bytes=1, restored_bytes=64<<20, capacity_alerts=1,
                source_manifests=3, failed_attempts=1, successful_attempts=1),
}


def check(case, data):
    rule = EXPECTED.get(case)
    if not rule or not isinstance(data,dict) or set(data)!=set(rule):
        raise ValueError("数据库实测字段不符")
    for key, want in rule.items():
        value = data[key]
        if isinstance(want, re.Pattern):
            ok = isinstance(value,str) and want.fullmatch(value)
        elif isinstance(want,range):
            ok = type(value) is int and value in want
        else:
            ok = type(value) is type(want) and value == want
        if not ok:
            raise ValueError(f"{case} 数据库实测与合同断言不符 {key}")
    if case=="A05" and data["first_sha256"]==data["second_sha256"]:
        raise ValueError("未区分更正前后清单")


def capture(case, text):
    origin = "database_test" if case=="A03" else "workflow_test"
    rows = re.findall(rf"^\s*{origin}\.go:\d+: OBSERVED {case} (\{{.+\}})$", text, re.M)
    if len(rows)!=1 or len(rows[0])>2048:
        raise ValueError("缺少唯一的数据库现场断言")
    try:
        data = signed_record.record(rows[0].encode("utf-8"))
    except SystemExit as exc:
        raise ValueError("数据库实测格式无效") from exc
    check(case,data)
    return data


# Additional real kernel failures run against two fresh databases. Keep
# the original 1-byte application quota observation for separate comparison.
CAPACITY_SCHEMA = "postgres-3"


def check_capacity(series):
    if not isinstance(series,dict) or set(series)!={"bytes","inodes"}:
        raise ValueError("缺少容量或文件节点复测")
    fixed=dict(cli_exit=3,cli_retries=2,capacity_alerts=1,failed_attempts=1,
               successful_attempts=1,source_manifests=3)
    samples={phase+"_"+unit for phase in ("initial","remaining","restored") for unit in ("bytes","inodes")}
    numeric=set(fixed) | samples | {"full_us","restored_us"}
    for mode,row in series.items():
        if (not isinstance(row,dict) or set(row)!=numeric|{"kernel_limit"} or row["kernel_limit"]!=mode
                or any(type(row[key]) is not int for key in numeric)
                or any(row[key]!=value for key,value in fixed.items())
                or not 0<row["full_us"]<row["restored_us"]<=300_000_000):
            raise ValueError("容量复测字段、顺序或业务断言错误")
        for unit,limit in (("bytes",8<<20),("inodes",512)):
            initial=row["initial_"+unit]
            remaining=row["remaining_"+unit]
            if (not 0<initial<=limit or row["restored_"+unit]!=initial
                    or not 0<=remaining<=initial or (remaining==0)!=(unit==mode)):
                raise ValueError("未耗尽指定资源或未完整恢复")


def capture_capacity(text):
    rows=re.findall(r"^\s*workflow_test\.go:\d+: KERNEL_FAULT A21 (\{.+\})$",text,re.M)
    if len(rows)!=2 or any(len(line)>2048 for line in rows):
        raise ValueError("缺少独立的内核容量观测")
    try:
        parsed=[signed_record.record(line.encode("utf-8")) for line in rows]
    except SystemExit as exc:
        raise ValueError("容量观测格式错误") from exc
    result=dict(zip(("bytes","inodes"),parsed,strict=True))
    check_capacity(result)
    return result
