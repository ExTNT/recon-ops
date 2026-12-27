"""Build the OpenAPI 3.1 contract and the Go router's exact operation allowlist."""
import argparse
import json
from pathlib import Path

schema = {
    "openapi": "3.1.0",
    "info": {"title": "日终核对内网 API", "version": "1.0.0",
             "description": "仅供内网门户网关调用。浏览器使用服务端会话。范围标识从查询参数或请求体提供，"
                            "每次按登录主体的有效角色核验。标记公共的探针仅在内部监听器提供。"},
    "paths": {},
    "components": {"securitySchemes": {"bearer": {"type": "http", "scheme": "bearer"}},
                   "schemas": {}},
    "security": [{"bearer": []}],
}
ops = {}
models = schema["components"]["schemas"]


def ref(name):
    return {"$ref": "#/components/schemas/" + name}


def nullable(spec):
    return {"anyOf": [spec, {"type": "null"}]}


def enum(values):
    return {"type": "string", "enum": values.split()}


def array(items, **options):
    return {"type": "array", "items": items, **options}


def obj(properties, optional=(), *, closed=False):
    required = [name for name in properties if name not in optional]
    result = {"type": "object", "properties": properties}
    if required:
        result["required"] = required
    if closed:
        result["additionalProperties"] = False
    return result


def answer(**fields):
    return obj(dict(request_id=key, **fields))


string = {"type": "string"}
boolean = {"type": "boolean"}
integer = {"type": "integer", "format": "int64"}
count = {**integer, "minimum": 0}
positive = {**integer, "minimum": 1}
date = {**string, "format": "date"}
timestamp = {**string, "format": "date-time"}
ident = {**string, "pattern": "^[A-Za-z0-9][A-Za-z0-9_-]{2,63}$"}
key = {**string, "pattern": "^[A-Za-z0-9._:-]{1,128}$"}
digest = {**string, "pattern": "^[0-9a-f]{64}$"}
clock = {**string, "pattern": "^([01][0-9]|2[0-3]):[0-5][0-9]$"}
reason = {**string, "pattern": r"\S", "maxLength": 2000, "description": "非空白，UTF-8 编码后至多 2000 字节。"}
role = enum("ADMIN OPS HANDLER REVIEWER RECIPIENT AUDITOR SOURCE_A SOURCE_B")
mode = enum("TEST SHADOW PRODUCTION")
source = enum("A B")
action = enum("ASSIGN SUBMIT CLOSE RETURN REOPEN COMMENT")
replay = enum("CORRECTION RETRY")
result = enum("MATCHED DIFF")
batch = enum("QUEUED RUNNING FAILED REVIEW_PENDING PUBLISHED REJECTED SUPERSEDED CANCELLED")
report = enum("CURRENT SUPERSEDED WITHDRAWN")
case = enum("OPEN ASSIGNED SUBMITTED CLOSED REOPENED DISAPPEARED")
delivery = enum("AVAILABLE ACKED FROZEN OVERDUE")
file_state = enum("RECEIVED VALIDATED QUARANTINED")
approval = enum("PENDING APPROVED REJECTED")
upload_name = {**string, "pattern": "^(manifest[.]json|[a-zA-Z0-9][a-zA-Z0-9._-]{0,119}[.]csv)$"}
source_version = {**positive, "maximum": 2147483647}
binary = {"type": "string", "format": "binary"}
free_object = {"type": "object"}
principal = dict(username=ident, grants=array(obj(dict(scope_id=ident, role=role)), minItems=1))

models["Problem"] = answer(code=string, message=string, retryable=boolean)
models["Grant"] = obj(dict(username=ident, role=role, enabled=boolean), closed=True)
models["Rule"] = obj(dict(
    timezone={**string, "minLength": 1, "description": "业务采用的时区名，禁用 Local"},
    start=date, arrival=clock, deadline=clock, owner=ident, mapping={"const": "trade-csv/v1"},
    calendar={"type": "object", "minProperties": 1, "propertyNames": date,
              "additionalProperties": {"oneOf": [enum("OPEN CLOSED"), clock]}},
    confirmed=boolean, retention_days=count,
), optional=("retention_days", "confirmed"), closed=True)
models["Rule"]["description"] = "未提供 confirmed 时视为 false。生产启用须有双方确认且保留天数大于零。"
models["Summary"] = obj(dict(
    result=result, count_a=count, count_b=count, matched=count, different=count, only_a=count,
    only_b=count, total_a_minor=string, total_b_minor=string, conserved={"const": True},
), optional=("total_a_minor", "total_b_minor"))
models["RecentBatch"] = obj(dict(
    id=positive, business_date=date, revision=positive, state=batch, deadline=timestamp,
    error_code=nullable(string), result=nullable(result), report_state=nullable(report)))
models["Dashboard"] = answer(
    instance_id=ident, enabled=boolean, mode=mode, gate_frozen=boolean, server_time=timestamp,
    timezone=nullable(string), scan_at=nullable(timestamp), scan_age_seconds=nullable(integer),
    calendar=string, backup_at=nullable(timestamp), backup_point_at=nullable(timestamp),
    backup_age_seconds=nullable(integer), expected=count, late=count, due=count,
    processing=count, unacked=count, open_cases=count, pending_reviews=count, open_alerts=count,
    disk_free_bytes=count, disk_ready=boolean, recent_batches=array(ref("RecentBatch"), maxItems=5))
models["Dashboard"]["description"] = (
    "同一个数据库快照中的范围指标。系统冻结或实例、启动标识不符均返回 gate_frozen。"
    "backup_at 为文件同步后的登记时刻，backup_point_at 为 WAL 恢复标记时刻。"
    "backup_age_seconds 按数据库时钟计算，与后者相差的整秒数。仅返回当前实例及版本的最近登记，未查到均为空。"
    "领取人只统计本人待签收。磁盘检查针对报告卷，同时检查块和文件节点余量。")
scope_fields = dict(id=positive, scope_id=ident, created_at=timestamp)
dated = dict(**scope_fields, business_date=date)
versioned = dict(**dated, version=positive)
file_fields = dict(**dated, source=source, source_version=source_version, state=file_state,
                   actor=string, digest=digest, manifest=nullable(free_object), part_count=nullable(count),
                   error_code=nullable(string), part_no=nullable(integer), line=nullable(integer))
attempt_state = enum("RUNNING FAILED LEASE_LOST CANCELLED SUCCEEDED")
batch_fields = dict(**versioned, revision=positive, target_revision=positive, snapshot_id=positive,
                    snapshot_at=timestamp, rule_id=positive,
                    source_a_id=positive, source_a_version=source_version, source_a_digest=digest,
                    source_b_id=positive, source_b_version=source_version, source_b_digest=digest,
                    scope_queued=dict(count, description="该范围全部业务日排队中的批次数。包含退避中的任务，与本页筛选无关。"),
                    attempt_state=nullable(attempt_state), attempt_started_at=nullable(timestamp),
                    heartbeat_at=nullable(timestamp), finished_at=nullable(timestamp), progress=nullable(count),
                    last_failure_no=nullable(positive), last_failure_code=nullable(string),
                    last_failure_at=nullable(timestamp),
                    first_wait_ms=dict(nullable(count), description="从建批至首次领取的毫秒数。尚未领取且仍排队时计至本次查询。缺少时间或时钟倒退时为空。"),
                    state=batch, fence_token=count, deadline=timestamp, actor=string, reason=string,
                    frozen=boolean, current_report_id=nullable(positive), attempt_id=nullable(positive),
                    attempt_no=nullable(positive), lease_until=dict(nullable(timestamp),
                        description="仅展示未冻结业务日的目标修订中仍在运行且未过期的尝试租约。历史截止时间见尝试明细。"),
                    observed_at=nullable(timestamp), input_rows=nullable(count), sample_count=nullable(count),
                    projected_at=nullable(timestamp), beyond_window=nullable(boolean),
                    forecast_state=dict(nullable(enum("NO_HISTORY ON_TIME AT_RISK OUT_OF_WINDOW OVERDUE")),
                        description="相同构建及批次版本最近 150 秒的核算预测。无可用样本为 NO_HISTORY，超过 720 小时不返回具体时刻。待复核或已结束的批次无当前预测。"),
                    candidate_id=nullable(positive),
                    report_id=nullable(positive), report_state=nullable(report),
                    result=nullable(result), error_code=nullable(string))
models["Trade"] = obj(dict(
    market=string, trade_id=string, sub_id=string, security_id=string, side=string,
    quantity=string, amount_minor=string, currency=string, status=string, part_no=positive, line=positive))
diff_fields = dict(key=string, kind=enum("D L R"), reasons=array(string),
                   a=nullable(ref("Trade")), b=nullable(ref("Trade")))
models["File"] = obj({k: v for k, v in file_fields.items() if k != "manifest"}, closed=True)
models["Batch"] = obj(batch_fields)
models["PendingInput"] = obj(dict(
    id=positive, scope_id=ident, business_date=date, source=source, source_version=source_version,
    channel=enum("inbox uploads"),
    state=enum("WAITING_MANIFEST PENDING_SCAN WAITING_PARTS WAITING_PREDECESSOR"),
    observed_parts=count, manifest_present=boolean, part_count=nullable(positive),
    missing_parts=array(positive, maxItems=1000), observed_at=timestamp, stale=boolean
), closed=True)
models["PendingInput"]["description"] = (
    "只表示已登记上传或扫描观察到的就绪分片。未读到有效清单之前，分片总数为空。"
    "缺失编号按清单顺序排列。超过五分钟或时间在未来的观察标有 stale。不能据此视为校验通过。")
models["ExpectedDelivery"] = obj(dict(
    **dated, source=source, state=enum("EXPECTED RECEIVED VALIDATED QUARANTINED"), rule_id=positive,
    file_type={"const": "trades"}, arrival=timestamp, deadline=timestamp,
    manifest_id=nullable(positive), source_version=nullable(source_version)))
models["Attempt"] = obj(dict(
    **dated, batch_id=positive, attempt_no=positive, fence_token=positive,
    state=attempt_state, lease_until=timestamp,
    wait_ms=dict(nullable(count), description="从建批或上次尝试结束至本次领取。含退避和人工等待。"),
    elapsed_ms=dict(nullable(count), description="从领取到本次尝试结束或查询时的毫秒数。时间缺失或倒退时为空。"),
    heartbeat_at=timestamp, progress=count, build=string, finished_at=nullable(timestamp),
    error_code=nullable(string)))
models["Candidate"] = answer(
    id=positive, batch_id=positive, attempt_id=positive, digest=digest, content_digest=digest,
    summary=ref("Summary"), version=positive, expected_current_report_id=count, revision=positive,
    snapshot_id=positive, business_date=date, state=batch, actor=string)
models["Difference"] = obj(diff_fields)
unit_amount = dict(string, pattern="^(0|[1-9][0-9]{0,37})$")
models["CurrencyTotal"] = obj(dict(
    currency=dict(string, pattern="^[A-Z]{3}$"), amount_a=unit_amount, amount_b=unit_amount,
    delta=dict(string, pattern="^(0|-?[1-9][0-9]{0,37})$")
), closed=True)
models["CurrencyTotal"]["description"] = "按币种最小单位列示两侧金额及 A 减 B 的差额。均为十进制整数字符串，禁止跨币种合计。"
models["Report"] = obj(dict(
    **versioned, batch_id=positive, candidate_id=positive, state=report, revision=positive,
    summary=ref("Summary"), result=result, digest=digest, content_digest=digest))
models["Assignment"] = obj(dict(
    **dated, delivery_id=positive, report_id=positive, revision=positive, report_state=report,
    recipient=ident, state=delivery, deadline=timestamp, downloaded_at=nullable(timestamp),
    download_status=enum("NOT_DOWNLOADED STREAMING WRITTEN UNKNOWN")))
models["Assignment"]["description"] = (
    "仅列本账号的领取记录。WRITTEN 表示服务端写完并刷新 ZIP，UNKNOWN 表示存在待核查传输。"
    "下载状态独立于签收状态，须在核实同一版本完整文件后明确签收。")
models["Receipt"] = obj(dict(
    **dated, revision=positive, recipient=ident, report_id=positive, delivery_id=positive))
models["Case"] = obj(dict(
    **versioned, **diff_fields, assignee=nullable(ident), submitter=nullable(ident), state=case,
    due=timestamp, report_id=positive, revision=positive, current_revision=positive, row_version=positive))
models["CaseEvent"] = obj(dict(
    **versioned, case_id=positive, actor=string, action=action, reason=string,
    history_format=enum("LEGACY TRANSITION"), report_id=nullable(positive), revision=nullable(positive),
    row_version=nullable(positive), previous_state=nullable(case), result_state=nullable(case),
    previous_assignee=nullable(ident), assignee=nullable(ident),
    previous_submitter=nullable(ident), submitter=nullable(ident)))
models["CaseEvent"]["description"] = (
    "TRANSITION 记录当时有效的报告和修订、处置前后状态、责任人与最近提交人。"
    "version 为处置前工作台版本，row_version 为处置后差异行版本。"
    "LEGACY 仅保留早期事件原有信息，新增字段为空。")
models["Alert"] = obj(dict(
    **versioned, state=enum("OPEN ACKNOWLEDGED CLOSED"), code=string, object_key=string,
    actor=nullable(string), last_seen=timestamp, closed_at=nullable(timestamp),
    acknowledged_at=nullable(timestamp), recovered_at=nullable(timestamp), resolved_by=nullable(ident),
    last_reminded_at=nullable(timestamp), reminder_count=count, reviewable=boolean))
models["Alert"]["description"] = ("UNCLOSED 筛选包含未认领和已认领的所有未结事项。reviewable 表示当前条件允许独立复核，"
                                   "提交时重新检查身份、版本与冻结。最近检测与最近提醒分开计时。")
models["AlertEvent"] = obj(dict(id=positive, alert_id=positive, scope_id=ident, business_date=date,
    event_type=enum("OPEN ACKNOWLEDGED REMINDER RECOVERED CLOSED"), occurred_at=nullable(timestamp),
    actor=nullable(string), reminder_no=count, legacy=boolean))
models["AlertEvent"]["description"] = ("事件按编号倒序。旧告警仅保留可确认的事实，早期认领缺失的时间为空。"
    "提醒事件的 actor 是当时的认领人，自动恢复时 actor 为空。")
models["AuditEvent"] = obj(dict(
    **scope_fields, actor=string, request_id=string, action=string, detail=free_object))
models["PolicyVersion"] = obj(dict(
    **scope_fields, version=positive, config=nullable(ref("Rule")), grant_change=nullable(ref("Grant")),
    reason=reason, actor=ident, state=approval))
models["Withdrawal"] = obj(dict(
    **versioned, report_id=positive, actor=ident, reason=reason, state=approval))
models["ReplayPreview"] = answer(
    **versioned, snapshot_id=positive, mode=replay, actor=ident, expected_current_report_id=count)
models["ReplayRequest"] = obj(dict(
    **versioned, preview_id=positive, actor=ident, reason=reason, state=approval, mode=replay,
    snapshot_id=positive, expected_current_report_id=count))

pages = {
    "deliveries": "ExpectedDelivery", "files": "File", "pending-inputs": "PendingInput", "batches": "Batch",
    "batches/{id}/attempts": "Attempt", "reports": "Report", "alerts": "Alert", "alerts/{id}/events": "AlertEvent",
    "cases": "Case", "cases/{id}/events": "CaseEvent", "audit": "AuditEvent",
    "withdrawals": "Withdrawal", "replay-requests": "ReplayRequest",
    "config-versions": "PolicyVersion", "assignments": "Assignment", "receipts": "Receipt",
    "candidates/{id}/differences": "Difference",
    "candidates/{id}/totals": "CurrencyTotal", "reports/{id}/totals": "CurrencyTotal",
}
reads = {
    "me": answer(**principal),
    "dashboard": ref("Dashboard"), "candidates/{id}": ref("Candidate"),
    "batches/{id}": answer(**batch_fields), "files/{id}": answer(**file_fields),
    "requests/{id}": answer(status=integer, operation=string, response=free_object, created_at=timestamp),
    "reports/{id}/download": binary,
}
pending = answer(id=positive, version=positive, state={"const": "PENDING"})
approved = answer(id=positive, state={"const": "APPROVED"})
writes = {
    "sessions": answer(**principal, token=digest), "sessions/current": answer(),
    "uploads": answer(id=positive, name=upload_name, digest=digest, source_version=source_version, created_at=timestamp),
    "config-versions": pending,
    "config-versions/{id}/approve": answer(id=positive, state={"const": "APPROVED"}, version=positive),
    "cases/{id}/events": answer(id=positive, state=case, version=positive),
    "receipts": answer(id=positive, delivery_id=positive, created_at=timestamp),
    "replay-previews": ref("ReplayPreview"), "replay-requests": pending,
    "replay-requests/{id}/approve": approved,
    "reports/{id}/withdrawals": pending,
    "withdrawals/{id}/approve": answer(id=positive, state={"const": "WITHDRAWN"}),
    "batches/{id}/cancel": answer(id=positive, state={"const": "CANCELLED"}),
    "alerts/{id}/ack": answer(id=positive, state={"const": "ACKNOWLEDGED"}),
    "alerts/{id}/resolve": answer(id=positive, state={"const": "CLOSED"}),
    "candidates/{id}/approve": answer(id=positive, report_id=positive, revision=positive, state={"const": "PUBLISHED"}),
    "candidates/{id}/reject": answer(id=positive, state={"const": "REJECTED"}),
}

# Keep the register of paths and the allowlist in one place. Fields and roles
# are order-sensitive inputs to code generation, even when order is immaterial to JSON.
params = dict(scope_id=ident, source=source, source_version=source_version, name=upload_name,
              business_date=date, reason=reason, config=ref("Rule"), grant=ref("Grant"),
              action=action, assignee=ident, mode=replay, username=ident,
              password={**string, "format": "password", "writeOnly": True, "minLength": 1},
              digest=digest, expected_current_report_id={**count, "description": "尚无当前版时传 0。"})
for field in ("version", "snapshot_id", "preview_id", "delivery_id", "report_id"):
    params[field] = positive

events = {
    "sessions": ["LOGIN", "LOGIN_DENIED"], "sessions/current": ["LOGOUT"],
    "reports/{id}/download": ["DOWNLOAD_STARTED", "DOWNLOAD", "DOWNLOAD_UNKNOWN"],
    "receipts": ["ACKED"], "candidates/{id}/approve": ["PUBLISHED"],
    "candidates/{id}/reject": ["REJECTED"], "withdrawals/{id}/approve": ["WITHDRAWN"],
    "cases/{id}/events": ["ASSIGN", "SUBMIT", "CLOSE", "RETURN", "REOPEN", "COMMENT"],
    "alerts/{id}/ack": ["ACKNOWLEDGED"],
    "alerts/{id}/resolve": ["RESOLVED", "RECOVERED", "CLOSED"],
}
conditions = {
    "config-versions/{id}/approve": "独立审批。范围版本必须相符，生产范围启用时系统须冻结。撤权使已有会话失效。",
    "replay-requests/{id}/approve": "独立审批待处理的补跑申请，检查修订、快照和当前报告后入队。",
    "withdrawals/{id}/approve": "独立审批，报告仍是当前版。未核实的投递需先人工核查。保留历史领取与签收。",
    "reports/{id}/withdrawals": "仅当前版可申请撤回。同一报告只接受一项待复核申请。",
    "batches/{id}/cancel": "仅目标修订且批次为排队、执行中或待复核时可取消。",
    "alerts/{id}/ack": "仅版本相符的 OPEN 告警可确认。确认后仍须处置原因。",
    "alerts/{id}/resolve": "独立复核已认领且可复核的业务告警。禁止代替补件、签收、下载核查、业务日解冻或代办审批。",
    "candidates/{id}/approve": "独立审批，绑定目标修订、候选摘要、快照、预期当前版和控制版本。发布与待发登记同事务。影子范围禁投递。",
    "candidates/{id}/reject": "独立退回待审候选，绑定修订、摘要、快照、预期当前版和版本，保留旧版指针。",
    "reports/{id}/download": "仅允许本人获配的有效报告。先登记开始，结束后登记成功或未知。HEAD 被拒绝且不登记领取。下载后仍需签收。",
    "requests/{id}": "按本人的范围和最初的请求号查询已提交结果。查询不到不代表操作失败，先核账再决定是否同键重试。",
}
errors = {
    400: "参数或请求格式错误", 401: "身份或会话无效", 403: "无对象授权或违反职责分离",
    404: "对象不存在或前置条件已变化", 409: "版本、门禁、状态或幂等冲突",
    413: "超过容量限制", 422: "业务校验失败", 503: "依赖不可用，写入结果未知时先按请求号查询",
}
trace = {"description": "当前调用的跟踪号。重放时响应体保留首次请求号。", "schema": key}


def route(method, endpoint, roles="", fields="", state="按登录主体的有效授权范围读取。"):
    path = "/v1/" + endpoint
    query = []

    def param(name, model, where="query", required=True):
        query.append({"name": name, "in": where, "required": required, "schema": model})

    param("X-Request-ID", key, "header", False)
    if "{id}" in endpoint:
        param("id", key if endpoint == "requests/{id}" else positive, "path")
    if (method == "GET" and endpoint != "me") or endpoint == "uploads":
        param("scope_id", ident)
    paged = method == "GET" and endpoint in pages
    if paged:
        param("limit", {**positive, "maximum": 100, "default": 50}, required=False)
        if endpoint.endswith("/totals"):
            param("cursor",dict(string,pattern="^([A-Z]{3})?$",description="按币种代码升序。传入上页 next_cursor，空串表示已到末页。"),required=False)
        else:
            param("cursor", {**string, "description": "沿用上页 next_cursor。空串为末页，差异按成交键升序，其余按编号降序。"}, required=False)
        if endpoint != "candidates/{id}/differences" and not endpoint.endswith("/totals"):
            if endpoint != "config-versions":
                detail = "按范围时区筛选操作日期，未配置前按 Asia/Shanghai。" if endpoint == "audit" else "核对业务日。"
                param("business_date", {**date, "description": detail}, required=False)
            if endpoint not in ("audit", "receipts", "cases/{id}/events", "alerts/{id}/events"):
                param("state", string, required=False)
        if endpoint == "cases":
            param("reason", string, required=False)
    description = conditions.get(endpoint, state)
    if method == "GET" and paged:
        description = "按授权范围和游标分页读取。"
        if endpoint == "reports/{id}/totals":
            description += "复核人、审计员可查本范围历史报告的分币种控制额。领取人仅能查询未冻结当日已投递给自己的当前版。查询不产生下载和签收记录。"
        elif endpoint == "candidates/{id}/totals":
            description += "仅复核人可查询候选封存时写入的分币种控制额。"
    op = {"parameters": query, "description": description, "x-roles": roles, "x-fields": fields}
    if endpoint == "sessions":
        op["security"] = []
    if method != "GET" or endpoint.endswith("/download"):
        op["x-events"] = list(events.get(endpoint, ()))
    if method == "POST":
        if endpoint != "sessions":
            param("Idempotency-Key", key, "header")
            op["description"] += (" 按主体、范围、方法、路径和键重放首次结果，异体返回 409。"
                                  "建议同一次操作将 X-Request-ID 与幂等键设成同一新值。审计与业务写入同事务。")
            op["x-events"].append(method + " " + path)
        if endpoint == "uploads":
            for name in ("name", "business_date", "source", "source_version"):
                param(name, params[name])
            content = {"application/octet-stream": {"schema": binary}}
        else:
            request = obj({name: params[name] for name in fields.split()},
                          optional=("config", "grant", "assignee"), closed=True)
            if endpoint == "config-versions":
                request["oneOf"] = [{"required": ["grant"]}, {"required": ["config"]}]
            if endpoint == "cases/{id}/events":
                request["if"] = {"properties": {"action": {"const": "ASSIGN"}}}
                request["then"] = {"required": ["assignee"]}
            content = {"application/json": {"schema": request}}
        op["requestBody"] = {"required": True, "content": content}

    status = "202" if endpoint == "replay-requests" and method == "POST" else "200"
    if paged:
        model = answer(items=array(ref(pages[endpoint]), maxItems=100), next_cursor=string, timezone=string)
    else:
        model = (reads if method == "GET" else writes)[endpoint]
    media = "application/zip" if endpoint.endswith("/download") else "application/json"
    headers = {"X-Request-ID": trace}
    if media == "application/zip":
        headers["Content-Disposition"] = {"schema": string}
    replies = {status: {"description": "已受理" if status == "202" else "成功",
                        "headers": headers, "content": {media: {"schema": model}}}}
    failures = errors.copy()
    if endpoint == "sessions":
        failures[429] = "登录频率超过限制"
    if endpoint.endswith("/download"):
        failures[405] = "仅 GET 可下载，HEAD 不登记投递且无响应体"
    for code, message in failures.items():
        replies[str(code)] = {"description": message, "headers": {"X-Request-ID": trace},
                              "content": {"application/json": {"schema": ref("Problem")}}}
    op["responses"] = replies
    schema["paths"].setdefault(path, {})[method.lower()] = op
    ops[method + " " + path] = {"roles": roles, "fields": fields,
                               "query": {p["name"]: p["required"] for p in query if p["in"] == "query"}}


route("POST", "sessions", "", "username password", "按账号及总频率限速，签发 30 分钟会话，口令和令牌不入幂等表。")
route("GET", "me")
route("DELETE", "sessions/current", state="撤销当前会话并留痕，失效会话再次请求返回 401。")
for path in ("deliveries", "files", "files/{id}", "pending-inputs", "batches", "batches/{id}", "batches/{id}/attempts",
             "reports", "dashboard", "alerts", "alerts/{id}/events", "replay-requests", "withdrawals"):
    route("GET", path)
for path, allowed in (
    ("config-versions", "ADMIN,REVIEWER,AUDITOR"), ("audit", "ADMIN,AUDITOR"),
    ("cases", "HANDLER,REVIEWER,AUDITOR"), ("cases/{id}/events", "HANDLER,REVIEWER,AUDITOR"),
    ("candidates/{id}", "REVIEWER"), ("assignments", "RECIPIENT"), ("receipts", "RECIPIENT"),
    ("reports/{id}/download", "RECIPIENT"), ("requests/{id}", ""), ("candidates/{id}/differences", "REVIEWER"),
    ("candidates/{id}/totals", "REVIEWER"), ("reports/{id}/totals", "REVIEWER,AUDITOR,RECIPIENT"),
):
    route("GET", path, allowed)
route("POST", "uploads", "SOURCE_A,SOURCE_B", "",
      "按来源角色接收同一版本的分片，单片上限 256 MiB。最后上传 manifest.json，上限 1 MiB。同版本异体被隔离。")
for path, allowed, fields, rule in (
    ("config-versions", "ADMIN", "config grant reason", "配置或授权二选一，等待独立审批。"),
    ("cases/{id}/events", "HANDLER,REVIEWER", "action assignee version reason", "处置需匹配差异单前态和版本，复核须独立。"),
    ("receipts", "RECIPIENT", "delivery_id report_id", "本人已完成下载且投递仍有效，每份投递唯一签收。"),
    ("replay-previews", "OPS", "business_date mode", "RETRY 复用可重试批次的原快照，CORRECTION 绑定合法更新输入。"),
    ("replay-requests", "OPS", "business_date mode snapshot_id preview_id expected_current_report_id reason",
     "本人 15 分钟内的有效预览，申请时重新核对控制版本和当前报告。"),
):
    route("POST", path, allowed, "scope_id " + fields, rule)
for path in ("config-versions/{id}/approve", "replay-requests/{id}/approve", "withdrawals/{id}/approve",
             "reports/{id}/withdrawals", "batches/{id}/cancel", "alerts/{id}/ack", "alerts/{id}/resolve",
             "candidates/{id}/approve", "candidates/{id}/reject"):
    fields = "scope_id version reason"
    if path.startswith("candidates"):
        fields += " snapshot_id digest expected_current_report_id"
    route("POST", path, "REVIEWER" if path.endswith(("approve", "reject", "resolve")) else "OPS", fields)
for path in ("/healthz", "/readyz", "/version", "/metrics"):
    payload = {"application/json": {"schema": obj({"version": string})}} if path == "/version" else {"text/plain": {"schema": string}}
    schema["paths"][path] = {"get": {"security": [], "responses": {
        "200": {"description": "内部探针", "content": payload}, "503": {"description": "依赖故障"}}}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    for name, data in (("openapi.yaml", schema), ("operations.json", ops)):
        dst = Path(__file__).with_name(name)
        rendered = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        if args.check:
            if dst.read_text() != rendered:
                raise SystemExit(f"regenerate {name} with python3 contracts/openapi.py")
        else:
            dst.write_text(rendered)


if __name__ == "__main__":
    main()
