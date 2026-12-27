#!/usr/bin/env python3
"""Isolated HTTPS browser acceptance. No direct API, PostgreSQL or cluster access."""
import datetime as dt
import hashlib
import json
import os
import re
from pathlib import Path
import ssl
import stat
import sys
import time
from urllib.request import HTTPSHandler, ProxyHandler, build_opener
import zipfile
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
INPUT = ROOT / "tests/fixtures/offset"
BASE = "https://127.0.0.1:8443/ops/"
DAY = dt.date.fromisoformat("2026-12-18")
ROLES = ("ADMIN", "OPS", "HANDLER", "REVIEWER", "SOURCE_A", "SOURCE_B", "RECIPIENT", "AUDITOR")


class LoginProbe:
    """Only stage, HTTP status and monotonic elapsed time may reach the console."""

    def __init__(self):
        self.started = time.monotonic()
        self.events = []

    def elapsed(self):
        return round((time.monotonic() - self.started)*1000)

    def response(self,url,status):
        if type(status) is not int or not 100 <= status <= 599 or len(self.events)>=8:
            return
        for operation in ("csrf","me","sessions"):
            if url==BASE+"gateway/"+operation:
                self.events.append((operation,status,self.elapsed()))
                return

    def summary(self):
        return ", ".join(f"{op} {status} at {elapsed} ms" for op,status,elapsed in self.events)


def block(reason):
    sys.exit("BLOCKED: " + reason)


def check(condition, reason):
    if not condition:
        raise AssertionError(reason)


def output_dir():
    raw = os.getenv("E2E_VIEW_DIR")
    if not raw:
        return None
    path = Path(raw)
    if (not path.is_absolute() or not path.is_dir() or path.resolve() != path
            or path.is_relative_to(ROOT) or path.stat().st_uid != os.getuid()
            or path.stat().st_mode & 0o077 or any(path.iterdir())):
        block("截图目录必须是工作树外本人所有的空私有目录")
    return path


def verify_totals(page, width, directory, tag):
    grid=page.locator("#control-list")
    line=grid.locator("tr[data-currency=CNY]")
    line.wait_for()
    check(grid.locator("tbody tr").count()==1 and line.locator("td").all_text_contents()==["CNY","30000","30000","0"],
          f"分币种总额不符 {tag}")
    check(grid.evaluate("el=>el.scrollWidth<=el.clientWidth") and
          page.locator("dialog").evaluate("el=>el.scrollWidth<=el.clientWidth"),
          f"分币种总额溢出 {tag} {width}")
    if directory:
        line.scroll_into_view_if_needed()
        page.screenshot(path=str(directory / f"totals-{tag}-{width}.png"), animations="disabled")


def review_versions(page, tab, width, directory):
    """Inspect both comparison paths with the read-only account."""
    latest = page.locator("#body .list tbody tr").first
    if tab == "reports":
        # The archived R1 is superseded, but must retain its original controls.
        page.locator("#body .list tbody tr").last.locator("button[data-op=totals]").click()
        verify_totals(page,width,directory,"audit-r1")
        check("2 = 0 + 2 + 0" in page.locator(".count-proof").inner_text(),
              "被替代版本的笔数平衡式不符")
        check(not page.locator("dialog #operation").count(),"分币种控制额允许写入")
        page.locator("#dismiss").click()
        page.locator("dialog").wait_for(state="hidden")
    if tab == "batches":
        text = latest.inner_text()
        check(all(x in text for x in ("目标 R2", "A1 · B2", "当前 #", "第 1 次", "已完成",
                                      "已写差异 0", "0 批", "首次等待")),
              f"最新批次缺少排队、尝试或版本信息 {width}")
        latest.locator("[data-op=attempts]").click()
        history = page.locator("#attempts li[data-attempt]")
        history.wait_for()
        check(history.count() == 1 and all(x in history.inner_text() for x in
              ("已完成", "领取前等待", "历时", "已写差异 0", "构建", "最近心跳", "租约截止")),
              "计算尝试记录不完整")
        check(not page.locator("dialog #operation").count() and
              page.locator("dialog").evaluate("el=>el.scrollWidth<=el.clientWidth"),
              f"只读尝试历史出现写入口或溢出 {width}")
        if directory:
            page.screenshot(path=str(directory / f"attempts-{width}.png"), animations="disabled")
        page.locator("#dismiss").click()
        page.locator("dialog").wait_for(state="hidden")
    latest.locator("[data-op=compare]").click()
    page.locator("#differences table").wait_for()
    check(page.locator("#compare option").count() == 1 and
          page.locator("#compare option").inner_text().startswith("R1 ·"),
          f"同日比较选项有误 {tab}")
    def values(key, changed):
        line=page.locator(f'#differences tr[data-field="{key}"]')
        check(line.count() == 1 and ("changed" in (line.get_attribute("class") or "")) == changed,
              f"字段高亮错误 {tab} {key}")
        return line.locator("pre").all_text_contents()
    check(values("revision",True) == ["2","1"], "修订顺序错误")
    check(values("result",True) == ["完全相符","存在差异"], "核算结果未变更")
    if tab == "batches":
        check(values("source_b_version",True) == ["2","1"] and
              values("source_a_version",False) == ["1","1"], "对比未绑定原始批次快照")
        digests=values("source_b_digest",True)
        check(len(digests)==2 and len(set(digests))==2 and all(re.fullmatch(r"[a-f0-9]{64}",d) for d in digests),
              "更正版清单摘要不符")
        check(values("report_state",True)==["当前版","已替代"],"批次与报告状态混淆")
    else:
        check(values("different",True)==["0","2"] and values("matched",True)==["2","0"],
              "正式版比较缺少守恒数据")
    check(not page.locator("dialog #operation").count() and
          page.locator("dialog").evaluate("el=>el.scrollWidth<=el.clientWidth") and
          page.locator("#differences .scroller").evaluate("el=>el.scrollWidth<=el.clientWidth"),
          f"比较窗口出现写入口或溢出 {tab} {width}")
    if directory:
        page.screenshot(path=str(directory / f"compare-{tab}-{width}.png"), animations="disabled")
    page.locator("#dismiss").click()
    page.locator("dialog").wait_for(state="hidden")


def audit_views(page, directory, assigned, assignment):
    # Use the read-only account against data produced by the two published revisions.
    # The signed review of the site and the archive of operational logs are separate.
    reviewed = 0
    page.locator("#body [data-batch]").first.wait_for()
    check(page.evaluate("location.hash === document.querySelector('nav a[aria-current=page]').hash"),
          "首次进入时导航和当前页地址不一致，再次点击首页会触发第二轮请求")
    for width, height in ((1440, 900), (390, 844)):
        page.set_viewport_size({"width":width, "height":height})
        for tab in ("home", "files", "batches", "cases", "reports", "admin"):
            selector = f'nav a[data-tab="{tab}"]'
            page.locator(selector).click()
            page.locator(selector+'[aria-current=page]').wait_for()
            page.locator("#body .tiles" if tab=="home" else "#body tbody tr").first.wait_for()
            if tab=="batches":
                check(page.locator('#body td[data-label="租约截止"]').count()==0,
                      "已发布批次仍显示历史租约")
            if tab=="cases" and width==1440:
                check(page.locator("#body .list").evaluate("el=>el.scrollWidth<=el.clientWidth"),
                      "常规成交键下最后一列被裁切")
            if tab=="home":
                recent=page.locator("#body [data-batch]")
                rendered=recent.all_inner_texts()
                check(len(rendered)==2 and "当前版" in rendered[0] and "已替代" in rendered[1]
                      and "R2" in rendered[0] and "R1" in rendered[1],
                      f"首页批次次序或报告状态有误，宽度 {width}，批次数 {len(rendered)}")
                check("business_date=" in recent.first.get_attribute("href"), "当日批次入口缺少业务日")
            page.evaluate("document.fonts.ready.then(()=>true)")
            if directory:
                page.screenshot(path=str(directory / f"{tab}-{width}.png"), animations="disabled")
            check(not page.locator("#notice.bad").count(), "列表查询报错 "+tab)
            check(page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"),
                  f"页面溢出 {tab} {width}")
            forbidden = ["upload", "replay", "cancel", "ack", "resolve", "candidate", "withdraw",
                         "receipt", "config", "grant", "approve"]
            check(not page.locator(",".join(f'[data-op="{op}"]' for op in forbidden)).count(),
                  "审计员可见写入操作 "+tab)
            check(not page.evaluate("localStorage.length || sessionStorage.length"), "浏览器存留业务数据")
            if tab in ("batches","reports"):
                review_versions(page,tab,width,directory)
            if tab == "cases":
                page.locator(f'#body tr[data-id="{assigned["id"]}"] button[data-op=case]').click()
                record=page.locator(f'#history li[data-event="{assignment["id"]}"]')
                record.wait_for()
                record.scroll_into_view_if_needed()
                rendered=record.inner_text()
                check(all(fragment in rendered for fragment in
                          ("R1",f'报告 #{assignment["report_id"]}',"未分派",assigned["assignee"],
                           "待处理","已分派","确认第一版的差异处理人")),
                      "审计员未看到更正前的责任链")
                check(not page.locator("dialog #operation").count() and
                      page.locator("dialog").evaluate("el=>el.scrollWidth<=el.clientWidth"),
                      f"审计员历史存在写入口或窗口溢出 {width}")
                if directory:
                    page.screenshot(path=str(directory / f"history-{width}.png"), animations="disabled")
                page.locator("#dismiss").click()
                page.locator("dialog").wait_for(state="hidden")
                for code, expected in (("CURRENCY", 0), ("AMOUNT_MINOR", 2)):
                    page.locator('#filter [name=reason]').select_option(code)
                    page.locator('#filter [name=state]').select_option("DISAPPEARED")
                    with page.expect_response(lambda r: "gateway/cases?" in r.url and
                                              "reason="+code in r.url and "state=DISAPPEARED" in r.url) as hit:
                        page.locator("#filter button").click()
                    check(hit.value.ok, "审计筛选请求失败")
                    page.locator("#body .empty" if expected == 0 else "#body tbody tr").first.wait_for()
                    check(page.locator("#body tbody tr").count()==expected, "差异筛选条数错误")
                    if expected:
                        check(page.get_by_text("金额不一致", exact=True).count()>=2, "原因名称缺失")
            reviewed += 1
    return reviewed


def setup():
    raw = os.getenv("E2E_CONFIG")
    if not raw:
        block("需指定隔离实例的 E2E_CONFIG，见 docs/portal.md")
    path = Path(raw)
    if not path.exists():
        block("缺少指定的 E2E_CONFIG 文件")
    mode = path.lstat()
    if not stat.S_ISREG(mode.st_mode) or mode.st_mode & 0o077 or mode.st_uid != os.getuid():
        block("配置须是本人拥有的普通文件且权限不高于 0600")
    config = json.loads(path.read_text())
    if config.get("environment") != "isolated" or config.get("scope_id") != "TEST01" or config.get("mode") != "TEST":
        block("仅允许独立 TEST01 测试实例")
    if config.get("confirm") != "RUN-ISOLATED-E2E" or os.getenv("E2E_INSTANCE") != config.get("instance") or not config.get("instance"):
        block("隔离测试实例代号与显式确认不一致")
    users = {}
    for role in ROLES:
        accounts = [u for u in config["users"] if u["roles"] == [role]]
        if len(accounts) != 1:
            block("每个角色需独立账号 " + role)
        users[role] = accounts[0]
    if len(set(u["person"] for u in users.values())) != len(ROLES):
        block("测试身份必须相互独立")
    if dt.datetime.now(ZoneInfo("Asia/Shanghai")).date() < DAY:
        block("测试机日期早于夹具业务日")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        block("需安装 Playwright 和 Chromium 测试运行时")
    # The local CA must also be trusted by the isolated browser. Never bypass TLS validation.
    context = ssl.create_default_context(cafile=config["ca_file"])
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=context))
    with opener.open(BASE + "readyz", timeout=10) as probe:
        check(probe.status == 200, "门户尚未就绪")
    return sync_playwright, users


def backup_present(dashboard):
    """Compare the portal's age with database time, not the browser's clock."""
    fields=("backup_at","backup_point_at","backup_age_seconds")
    check(all(k in dashboard for k in fields),"首页缺少恢复点字段")
    if all(dashboard[k] is None for k in fields):
        return False
    check(type(dashboard["backup_age_seconds"]) is int,"恢复点年龄字段错误")
    try:
        registered,marker,now=(dt.datetime.fromisoformat(dashboard[k])
                               for k in ("backup_at","backup_point_at","server_time"))
    except (TypeError,ValueError,KeyError):
        raise AssertionError("恢复点时刻缺失或格式错误") from None
    check(all(t.tzinfo is not None for t in (registered,marker,now)) and registered>=marker
          and int(now.timestamp())-int(marker.timestamp())==dashboard["backup_age_seconds"],
          "恢复点时刻与数据库时钟不一致")
    return True


def fixture(side, revision):
    original = INPUT / side
    csv_path = INPUT / ("A" if revision == 2 else side) / "trades-001.csv"
    data = csv_path.read_bytes()
    manifest = json.loads((original / "manifest.json").read_bytes())
    if revision == 2:
        manifest.update(source_version=2, corrects_version=1)
        manifest["parts"][0].update(sha256=hashlib.sha256(data).hexdigest(), bytes=len(data))
    return [{"name": "manifest.json", "mimeType": "application/json", "buffer": json.dumps(manifest).encode()},
            {"name": csv_path.name, "mimeType": "text/csv", "buffer": data}]


def private_value(raw, secrets):
    return any(secret in raw for secret in secrets)


def safe_payload(payload, secrets):
    """Disallow authentication material in any nested browser response."""
    if isinstance(payload, dict):
        forbidden = {"token","tokenhash","password","sessiontoken","sessionid","sessioncookie",
                     "apitoken","authorization","bearer","csrftoken","privatekey","secret"}
        return all(key.casefold().replace("_","").replace("-","") not in forbidden and
                   not private_value(key.encode(),secrets) and safe_payload(value,secrets)
                   for key,value in payload.items())
    if isinstance(payload, list):
        return all(safe_payload(value,secrets) for value in payload)
    return not isinstance(payload,str) or not private_value(payload.encode(),secrets)


def check_receipt(receipts, assignment):
    fields=("delivery_id","report_id","revision","business_date","recipient","scope_id")
    selected = [row for row in receipts if row["delivery_id"] == assignment["delivery_id"]]
    check(len(selected) == 1 and all(selected[0][key]==assignment[key] for key in fields),
          "刷新后签收记录与原交付不一致或不唯一")


def query_rows(name, response, elapsed_ms):
    """Report the route class only. Never include URLs, payloads or JS errors."""
    paths = {"alerts", "assignments", "batches", "cases", "config-versions",
             "files", "pending-inputs", "receipts", "reports"}
    label = name if name in paths else "unknown"
    if re.fullmatch(r"cases/[0-9]+/events", name):
        label = "case-events"
    status, body = response if isinstance(response, list) and len(response) == 2 else (None, None)
    if type(status) is not int or not 100 <= status <= 599:
        status = "unavailable"
    items = body.get("items") if isinstance(body, dict) else None
    check(label != "unknown" and status == 200 and isinstance(items, list)
          and all(isinstance(item, dict) for item in items),
          f"Browser query {label} status {status} after {elapsed_ms} ms")
    return items


def test_flow(browser, users):
    security = []
    secrets = [u["password"].encode() for u in users.values()]
    observed = {"gateway_json":0, "report_parts":0, "cookie_checks":0, "receipt_reloads":0}
    unread = {}
    finished = set()
    failed = set()

    directory = output_dir()
    starts = []
    submissions = []

    def completed(page, response):
        deadline = time.monotonic() + 20
        request = response.request
        while request not in finished and request not in failed and time.monotonic() < deadline:
            page.wait_for_timeout(20)
        check(request in finished and request not in failed,
              f"浏览器响应未完成 HTTP {response.status}，请求失败 {request in failed}")

    def inspect(page):
        # Keep response bodies available until inspection has finished.
        # Issuing an RPC in a requestfinished callback races with a reload
        # or a context close while the driver resolves the pending response.
        while unread[page]:
            responses,unread[page] = unread[page],[]
            for response in responses:
                completed(page, response)
                try:
                    payload = response.json()
                except Exception as exc:
                    endpoint=response.url.split("/gateway/")[-1].split("?")[0].split("/")[0]
                    security.append("网关返回不可读 JSON "+endpoint+" "+str(response.status)+" "+type(exc).__name__)
                    continue
                if not safe_payload(payload,secrets):
                    security.append("网关返回敏感字段")
                observed["gateway_json"] += 1
                if response.url.endswith("/gateway/sessions") and response.ok:
                    if set(payload) - {"username", "request_id", "grants"}:
                        security.append("登录响应存在多余字段")

        check(not security, "网关响应检查失败 " + "、".join(sorted(set(security))))

    def login(role):
        context = browser.new_context(accept_downloads=True, locale="zh-CN")
        page = context.new_page()
        page.set_default_timeout(20000)
        unread[page]=[]

        page.on("request", lambda r: security.append("检测到外部请求") if not r.url.startswith(BASE) else None)
        page.on("pageerror", lambda _: security.append("页面脚本异常"))

        probe=LoginProbe()

        def guard(response):
            probe.response(response.url,response.status)
            if not response.url.startswith(BASE+"gateway/"):
                return
            if response.status != 204 and "application/json" in response.headers.get("content-type",""):
                unread[page].append(response)
            if "no-store" not in response.headers.get("cache-control",""):
                security.append("网关响应允许缓存")
            if private_value(response.url.encode(), secrets) or response.request.headers.get("authorization"):
                security.append("浏览器请求泄漏凭据")
            if csrf := response.headers.get("x-csrf-token"):
                if csrf.encode() not in secrets:
                    secrets.append(csrf.encode())

        page.on("response", guard)
        page.on("requestfinished", finished.add)
        page.on("requestfailed", failed.add)
        stage="navigation"
        try:
            page.goto(BASE)
            stage="form"
            page.locator("input[name=username]").fill(users[role]["username"])
            page.locator("input[name=password]").fill(users[role]["password"])
            stage="submit"
            # The gateway has its own 25 s upstream deadline. Observe its
            # response, including 504, before starting the DOM visibility
            # check. Closing the browser first produces a misleading 499.
            pressed=probe.elapsed()
            with page.expect_response(lambda r: r.url==BASE+"gateway/sessions"
                                      and r.request.method=="POST",timeout=30000) as session:
                page.locator("#login button").click()
            check(session.value.status==200,"登录响应状态错误")
            submissions.append(probe.elapsed()-pressed)
            stage="workspace"
            page.locator("#workspace").wait_for()
            stage="identity"
            page.get_by_text(users[role]["username"], exact=True).first.wait_for()
        except Exception as exc:
            raise AssertionError(f"Browser login {len(starts)+1} failed at {stage}, "
                                 f"{type(exc).__name__} after {probe.elapsed()} ms. "
                                 f"Response timings {probe.summary()}") from None
        check(any(op=="sessions" and status==200 for op,status,_ in probe.events),
              "缺少成功的登录响应")
        starts.append(probe.elapsed())
        cookies = [c for c in context.cookies() if c["name"] == "RECONSESSION"]
        check(len(cookies) == 1 and cookies[0]["secure"] and cookies[0]["httpOnly"]
              and cookies[0]["sameSite"] == "Strict", "门户会话 Cookie 属性不完整")
        secrets.append(cookies[0]["value"].encode())
        observed["cookie_checks"] += 1
        check(not private_value(page.locator("body").inner_text().encode(),secrets), "页面显示凭据")
        inspect(page)
        check(not page.evaluate("() => localStorage.length || sessionStorage.length"), "浏览器不应持久化业务数据")
        return page

    def logout(page):
        page.locator("#body").get_by_text("正在查询…",exact=True).wait_for(state="hidden")
        with page.expect_response(lambda r: r.url==BASE+"gateway/csrf") as csrf:
            page.locator("#logout").click()
        page.locator("#access").wait_for()
        check(csrf.value.status==204, "退出后未重新取得匿名会话")
        completed(page, csrf.value)
        inspect(page)
        page.context.close()
        check(not unread.pop(page), "退出时有未检查的网关响应")

    def click(page, op):
        page.locator(f'button[data-op="{op}"]').first.click()

    def submit(page, reason=None):
        if reason:
            page.locator("#operation textarea[name=reason]").fill(reason)
        page.locator("#operation [type=submit]").click()
        page.locator("dialog").wait_for(state="hidden")
        page.locator("#notice:not(.bad)").wait_for()

    def nav(page, name):
        page.locator(f'nav a[data-tab="{name}"]').click()

    def query(page, name, state=None):
        started = time.monotonic_ns()
        try:
            response = page.evaluate("""async ({name,state}) => {
              const query = new URLSearchParams({scope_id:"TEST01"});
              if(state) query.set("state",state);
              const res=await fetch("gateway/"+name+"?"+query);
              const body=res.status===200 ? await res.json().catch(()=>null) : null;
              return [res.status, body];
            }""", {"name": name, "state": state})
        except Exception:
            response = None
        return query_rows(name, response, (time.monotonic_ns()-started)//1_000_000)

    def wait_for(page, name, predicate, timeout=480, interval=3):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for row in query(page, name):
                if predicate(row):
                    return row
            time.sleep(interval)
        raise RuntimeError("等待超时 " + name)

    def upload(side, revision):
        page = login("SOURCE_" + side)
        nav(page, "files")
        def send(files):
            click(page, "upload")
            form = page.locator("#operation")
            form.locator("[name=business_date]").fill(DAY.isoformat())
            form.locator("[name=source]").select_option(side)
            form.locator("[name=source_version]").fill(str(revision))
            form.locator("#parts").set_input_files(files)
            submit(page)
        files=fixture(side, revision)
        if side=="A" and revision==1:
            # Submit the CSV on its own. There is no completion list yet.
            send(files[1:])
            page.get_by_role("link",name="分片进度",exact=True).click()
            pending=page.locator("#body tr").filter(has_text="待交清单")
            pending.get_by_text("1 片 · 总数未知",exact=True).wait_for()
            check(pending.count()==1,"待收进度重复")
            before=pending.get_attribute("data-id")
            inspect(page)
            page.reload()
            page.locator("#workspace").wait_for()
            pending.get_by_text("1 片 · 总数未知",exact=True).wait_for()
            check(pending.get_attribute("data-id")==before and not query(page,"files"),
                  "未完成清单的分片丢失或被提前登记")
            if directory:
                page.screenshot(path=str(directory/"pending-input.png"),animations="disabled")
            send(files[:1])
        else:
            send(files)
        logout(page)

    def approve_candidate(page, revision, result):
        batch = wait_for(page, "batches", lambda b: b["revision"] == revision and b["state"] == "REVIEW_PENDING")
        check(batch["result"] == result, "候选结果错误")
        nav(page, "batches")
        page.locator("#refresh").click()
        page.locator(f'tr[data-id="{batch["id"]}"] button[data-op=candidate]').click()
        verify_totals(page,page.viewport_size["width"],directory,f"candidate-r{revision}")
        balance="2 = 0 + 2 + 0" if result=="DIFF" else "2 = 2 + 0 + 0"
        check(page.locator(".count-proof").inner_text().count(balance)==2,"候选两侧平衡式有误")
        page.locator("select[name=decision]").select_option("approve")
        if result == "DIFF":
            check(page.locator("#review-lines details").count() == 2, "候选明细未显示两笔差异")
            page.locator("#review-lines summary").first.click()
            page.locator("#review-lines .changed").first.wait_for()
            page.locator("input[name=known]").check()
        with page.expect_response(lambda r: r.url.endswith("/approve") and r.request.method == "POST") as reply:
            submit(page, "独立复核通过，已核对差异和控制总额")
        check(reply.value.ok, "发布审批失败")
        req = reply.value.request
        return {"data": req.post_data_json, "url": req.url, "id": req.header_value("Idempotency-Key")}

    def collect(revision, result):
        page = login("RECIPIENT")
        nav(page, "reports")
        page.get_by_role("link", name="我的领取").click()
        assignment = wait_for(page, "assignments", lambda d: d["revision"] == revision and d["state"] in ("AVAILABLE", "OVERDUE"))
        check(assignment["download_status"] == "NOT_DOWNLOADED" and not assignment.get("downloaded_at"),
              "新交付已有下载标记")
        page.locator("#refresh").click()
        page.get_by_text("未下载", exact=True).first.wait_for()
        page.locator(f'#body tr[data-id="{assignment["delivery_id"]}"] button[data-op=totals]').click()
        verify_totals(page,page.viewport_size["width"],directory,f"delivery-r{revision}")
        page.locator("#dismiss").click()
        page.locator("dialog").wait_for(state="hidden")
        current=next(x for x in query(page,"assignments") if x["delivery_id"]==assignment["delivery_id"])
        check(current["download_status"]=="NOT_DOWNLOADED" and not current.get("downloaded_at"),
              "控制总额查询不应产生下载事件")
        with page.expect_download() as event:
            page.get_by_text("下载报告", exact=True).first.click()
        with zipfile.ZipFile(event.value.path()) as archive:
            check(archive.testzip() is None, "报告 ZIP 读取失败")
            check(set(archive.namelist())=={"manifest.json","control-totals.csv","summary.json","differences.csv"}
                  and len(archive.namelist())==4, "下载包含额外文件或缺少报告内容")
            for name in archive.namelist():
                check(not private_value(archive.read(name),secrets), "制品包含会话材料")
                observed["report_parts"] += 1
            manifest = json.loads(archive.read("manifest.json"))
            check(manifest["revision"] == revision, "报告修订不符")
            for part in manifest["files"]:
                content = archive.read(part["name"])
                check(hashlib.sha256(content).hexdigest() == part["sha256"] and len(content) == part["bytes"],
                      "报告字节或摘要错误")
            summary = json.loads(archive.read("summary.json"))
            check(summary["conserved"] and summary["result"] == result, "报告控制结果错误")
            check(summary["different"] == (2 if revision == 1 else 0), "明细差异笔数不符")
        written = wait_for(page, "assignments", lambda d: d["delivery_id"] == assignment["delivery_id"]
                           and d["download_status"] == "WRITTEN" and d.get("downloaded_at"),
                           timeout=10, interval=0.25)
        check(written["state"] in ("AVAILABLE", "OVERDUE"), "写完后交付状态错误")
        page.locator("#refresh").click()
        page.locator(f'tr[data-id="{assignment["id"]}"]').get_by_text("服务端已写完",exact=True).wait_for()
        check(not any(r["report_id"] == assignment["report_id"] for r in query(page, "receipts")), "下载产生了回执")
        click(page, "receipt")
        page.locator("#operation input[type=checkbox]").check()
        # Keep the real HTTPS requests and the real commit. Add transport
        # latency at the browser so a refresh cannot rely on loopback speed.
        transport = None
        if os.environ.get("RECON_STACK_PRIVACY") == "1":
            transport = page.context.new_cdp_session(page)
            transport.send("Network.enable")
            transport.send("Network.emulateNetworkConditions", {
                "offline": False, "latency": 1100, "downloadThroughput": -1, "uploadThroughput": -1,
            })
        row = page.locator(f'tr[data-id="{assignment["id"]}"]')
        confirmed = row.get_by_text("已确认",exact=True)
        with page.expect_response(lambda r: r.request.method=="GET" and
                                  r.url.startswith(BASE+"gateway/assignments?")) as refreshed:
            submit(page)
        response = refreshed.value
        check(response.status==200,"签收后领取列表未完整返回")
        completed(page, response)
        confirmed.wait_for()
        inspect(page)
        check(row.locator('[data-op="receipt"]').count()==0,
              "签收后最新状态未核验，禁止刷新 " + "、".join(sorted(set(security))))
        if transport:
            transport.detach()
        page.reload()
        page.locator("#workspace").wait_for()
        confirmed.wait_for()
        receipts = query(page, "receipts")
        check(len(receipts) == revision, "刷新后签收历史不完整")
        check_receipt(receipts, assignment)
        observed["receipt_reloads"] += 1
        logout(page)
        return assignment["report_id"]

    admin = login("ADMIN")
    target = admin.evaluate("""async () => {
      const res=await fetch("gateway/dashboard?scope_id=TEST01");
      return res.ok ? await res.json() : {};
    }""")
    if target.get("mode") != "TEST" or target.get("instance_id") != os.getenv("E2E_INSTANCE"):
        block("实际连接的数据库实例或范围模式与隔离目标不一致")
    has_point=backup_present(target)
    if os.getenv("RECON_LAB_VERIFY_POINT")=="1":
        check(has_point,"客机首份备份未在同一实例和版本中登记")
    if os.getenv("RECON_STACK_PRIVACY")=="1":
        check(not has_point,"空库测试出现未执行的备份")
    nav(admin, "admin")
    today = dt.datetime.now(ZoneInfo("Asia/Shanghai")).date()
    calendar = {(DAY + dt.timedelta(days=i)).isoformat(): ("OPEN" if i == 0 else "CLOSED")
                for i in range((today - DAY).days + 10)}
    versions = query(admin, "config-versions")
    resume = os.getenv("E2E_APPROVED_CONFIG_ID")
    if resume:
        expected = dict(start=DAY.isoformat(), timezone="Asia/Shanghai", arrival="18:00", deadline="22:00",
                        retention_days=30, owner=users["OPS"]["username"], mapping="trade-csv/v1",
                        confirmed=False, calendar=calendar)
        check(len(versions) == 1 and str(versions[0]["id"]) == resume and versions[0]["state"] == "APPROVED"
              and versions[0]["actor"] == users["ADMIN"]["username"] and versions[0]["config"] == expected
              and versions[0]["reason"] == "隔离实例合成测试日历", "已批准夹具与原场景不一致")
        print("RESUME verified existing isolated calendar. Initial configuration steps excluded.")
        logout(admin)
    else:
        check(not versions, "只允许空测试范围，禁止复用现有业务实例")
        click(admin, "config")
        for field, value in {"start": DAY.isoformat(), "arrival": "18:00", "deadline": "22:00",
                             "retention_days": "30", "owner": users["OPS"]["username"]}.items():
            admin.locator(f"#operation [name={field}]").fill(value)
        admin.locator("#calendar-raw summary").click()
        raw=admin.locator("#operation [name=calendar]")
        raw.fill('{"2026-12-18":"CLOSED","2026-12-18":"OPEN"}')
        admin.locator("#operation textarea[name=reason]").fill("隔离实例合成测试日历")
        admin.locator("#operation [type=submit]").click()
        check("重复日期" in admin.locator("#modal-error").inner_text(), "重复日期被静默覆盖")
        check(not query(admin, "config-versions"), "无效日历已写入数据库")
        raw.fill(json.dumps(calendar))
        admin.locator("#calendar-raw summary").click()
        start=admin.locator(f'[data-day="{DAY}"]')
        check("开市" in start.get_attribute("aria-label"), "月历未同步 JSON")
        start.click()
        admin.keyboard.press("ArrowRight")
        end=DAY+dt.timedelta(days=1)
        check(admin.locator("#calendar-from").input_value()==str(end), "键盘选择日期有误")
        start.click()
        admin.locator("#calendar-to").fill(str(end))
        kind=admin.locator("#day-kind")
        apply_change=admin.locator("#calendar-apply")
        kind.select_option("SPECIAL")
        admin.locator("#special-time").fill("11:30")
        admin.locator("#operation [type=submit]").click()
        check("尚未应用" in admin.locator("#modal-error").inner_text(), "未应用修改被忽略")
        apply_change.click()
        check(json.loads(raw.input_value())=={**calendar,str(DAY):"11:30",str(end):"11:30"},
              "特殊到达未按区间修改")
        for width,height in ((1440,900),(390,844)):
            admin.set_viewport_size({"width":width,"height":height})
            admin.locator(".calendar").evaluate("el=>el.scrollIntoView({block:'center'})")
            check(admin.locator("#modal").evaluate("el=>el.scrollWidth<=el.clientWidth"),
                  f"交易日历溢出 {width}")
            if directory:
                admin.screenshot(path=str(directory / f"calendar-{width}.png"), animations="disabled")
        admin.locator("#month-next").click()
        check(admin.locator("#month").input_value()=="2027-01", "跨年翻月未生效")
        admin.locator("#month-back").click()
        kind.select_option("REMOVE")
        apply_change.click()
        check(all(day not in json.loads(raw.input_value()) for day in (str(DAY),str(end))),
              "清除未配置日期失败")
        check("启用日缺少配置" in admin.locator(".calendar-coverage").inner_text(), "清空后未提示日历空缺")
        for day in (DAY,end):
            admin.locator(f'[data-day="{day}"]').click()
            kind.select_option(calendar[str(day)])
            apply_change.click()
        check(json.loads(raw.input_value())==calendar, "单日修改影响了其他日期")
        submit(admin, "隔离实例合成测试日历")
        logout(admin)
        reviewer = login("REVIEWER")
        nav(reviewer, "admin")
        click(reviewer, "approve")
        changes=reviewer.locator("#review-calendar tbody tr")
        changes.first.wait_for()
        check(max(calendar) in reviewer.locator("#review-calendar .calendar-coverage").inner_text(),
              "复核视图中日历覆盖截止日错误")
        check(str(DAY) in changes.first.inner_text() and "开市" in changes.first.inner_text()
              and "未配置" in changes.first.inner_text() and "休市" in changes.nth(1).inner_text(),
              "独立复核没显示逐日变更")
        submit(reviewer, "确认仅用于隔离测试")
        approved=query(reviewer,"config-versions")
        check(len(approved)==1 and approved[0]["state"]=="APPROVED"
              and approved[0]["config"]["calendar"]==calendar, "批准后的日历与草稿不一致")
        logout(reviewer)
    ops = login("OPS")
    ops.get_by_role("heading", name="运行状态", exact=False).wait_for()
    for name in ("共同恢复点","备份登记"):
        value=ops.get_by_text(name,exact=True)
        text=value.locator("xpath=following-sibling::dd[1]").inner_text()
        if os.getenv("RECON_LAB_VERIFY_POINT")=="1":
            check(text!="暂无记录","客机首份备份未显示")
        if os.getenv("RECON_STACK_PRIVACY")=="1":
            check(text=="暂无记录","未备份首页出现时刻")
    if os.getenv("RECON_STACK_PRIVACY")=="1":
        ops.get_by_text("当前实例和版本缺少共同恢复点记录",exact=False).first.wait_for()
    # The scheduler creates two separate incidents before receiving any
    # files. A claim must not hide the unresolved side from the next shift.
    missing=wait_for(ops,"alerts",lambda a:a["code"]=="MISSING" and a["object_key"]=="A"
                     and a["business_date"]==str(DAY) and a["state"]!="CLOSED")
    ops.locator("#refresh").click()
    outstanding=ops.get_by_role("link",name="未结告警 (2)",exact=True)
    outstanding.click()
    alert_row=f'#body tr[data-id="{missing["id"]}"]'
    check(ops.locator('#filter [name=state]').input_value()=="UNCLOSED","首页遗漏已认领的告警")
    if missing["state"]=="OPEN":
        ops.locator(alert_row+' button[data-op=ack]').click()
        submit(ops,"核对隔离日期两侧清单，跟进 A 侧到件")
    owned=ops.locator(alert_row)
    owned.get_by_text("已认领",exact=True).wait_for()
    check(len(query(ops,"alerts","UNCLOSED"))==2 and not owned.locator("[data-op=ack]").count(),
          "认领提前解除缺件或允许二次认领")
    owned.locator("[data-op=alertHistory]").click()
    ops.locator('#alert-events [data-event=ACKNOWLEDGED]').get_by_text(users["OPS"]["username"],exact=True).wait_for()
    if directory:
        ops.screenshot(path=str(directory/"alert-claim.png"),animations="disabled")
    ops.locator("#dismiss").click()
    nav(ops,"home")
    outstanding.wait_for()
    nav(ops, "batches")
    ops.locator("button[data-op=replay]").wait_for()
    check(not query(ops, "batches"), "测试范围已有批次")
    if resume:
        check(not query(ops, "files"), "测试范围已有登记文件")
    logout(ops)
    upload("A", 1)
    upload("B", 1)
    reviewer = login("REVIEWER")
    original = approve_candidate(reviewer, 1, "DIFF")
    logout(reviewer)
    first = collect(1, "DIFF")
    handler = login("HANDLER")
    nav(handler, "cases")
    check(len(query(handler, "cases")) == 2, "差异单未生成")
    click(handler, "case")
    handler.locator("#operation select[name=action]").select_option("ASSIGN")
    handler.locator("#operation input[name=assignee]").fill(users["HANDLER"]["username"])
    submit(handler, "确认第一版的差异处理人")
    logout(handler)
    upload("B", 2)
    reviewer = login("REVIEWER")
    wait_for(reviewer, "batches", lambda b: b["revision"] == 2 and b["state"] == "REVIEW_PENDING")
    check([r["id"] for r in query(reviewer, "reports", "CURRENT")] == [first], "新候选提前切换指针")
    approve_candidate(reviewer, 2, "MATCHED")
    replay = reviewer.evaluate("""async ({data,url,id}) => {
      const nonce=await fetch("gateway/csrf");
      const res=await fetch(url,{method:"POST",body:JSON.stringify(data),headers:{
        "Content-Type":"application/json","X-CSRF-Token":nonce.headers.get("X-CSRF-Token"),
        "X-Request-ID":crypto.randomUUID(),"Idempotency-Key":id}});
      return {status:res.status, payload:await res.json()};
    }""", original)
    check(200 <= replay["status"] < 300 and replay["payload"]["report_id"]==first
          and replay["payload"]["revision"]==1,"旧审批同键重放未返回首次结果")
    reports = query(reviewer, "reports")
    check(len(reports) == 2 and [r["revision"] for r in reports if r["state"] == "CURRENT"] == [2],
          "旧审批重放改变当前指针")
    cases = query(reviewer, "cases")
    check(len(cases) == 2 and all(c["state"] == "DISAPPEARED" for c in cases), "旧差异未转待确认")
    assigned = next(c for c in cases if c["assignee"] == users["HANDLER"]["username"])
    events = query(reviewer, f"cases/{assigned['id']}/events")
    history=[e for e in events if e["action"]=="ASSIGN" and e.get("history_format")=="TRANSITION"]
    check(len(history)==1 and history[0]["revision"]==1 and history[0]["report_id"]==first and
          history[0]["previous_assignee"] is None and history[0]["assignee"]==assigned["assignee"] and
          history[0]["previous_state"]=="OPEN" and history[0]["result_state"]=="ASSIGNED",
          "更正后原版责任链丢失")
    nav(reviewer,"home")
    reviewer.locator("#body .tiles").wait_for()
    reviewer.get_by_role("link",name="告警队列",exact=True).click()
    resolved=reviewer.locator(alert_row)
    resolved.get_by_text("已关闭",exact=True).wait_for()
    check(not resolved.locator("[data-op=resolve]").count(),"缺件告警可手工豁免")
    resolved.locator("[data-op=alertHistory]").click()
    reviewer.locator('#alert-events [data-event=CLOSED]').wait_for()
    sequence=reviewer.locator("#alert-events [data-event]").evaluate_all(
        "items=>items.map(el=>el.dataset.event).filter(event=>event!=='REMINDER')")
    check(sequence==["CLOSED","RECOVERED","ACKNOWLEDGED","OPEN"],"告警生命周期不完整")
    if directory:
        reviewer.screenshot(path=str(directory/"alert-closed.png"),animations="disabled")
    reviewer.locator("#dismiss").click()
    print("HTTPS missing-side alert remained visible after acknowledgment and closed only after valid intake")
    nav(reviewer,"files")
    reviewer.get_by_role("link",name="接收与归档",exact=True).click()
    archived=next(x for x in query(reviewer,"files") if x["source"]=="B" and x["source_version"]==2)
    reviewer.locator(f'#body tr[data-id="{archived["id"]}"] [data-op=detail]').click()
    part=reviewer.locator("#modal-body .manifest-parts li")
    part.first.wait_for()
    check(part.count()==1 and "trades-001.csv" in part.inner_text() and
          hashlib.sha256((INPUT/"A"/"trades-001.csv").read_bytes()).hexdigest() in part.inner_text(),
          "归档详情没有显示更正后的分片摘要")
    check(reviewer.locator('#modal-body dt').filter(has_text="更正前版本").locator("xpath=following-sibling::dd[1]").inner_text()=="1",
          "更正前版本错误")
    if directory:
        part.scroll_into_view_if_needed()
        reviewer.screenshot(path=str(directory/"archive-parts.png"),animations="disabled")
    reviewer.locator("#dismiss").click()
    check(not query(reviewer,"pending-inputs"),"归档后仍有未登记分片")
    print("HTTPS input progress survived reload, archive SHA-256 and superseded source version verified")
    logout(reviewer)
    second = collect(2, "MATCHED")
    check(second != first, "两次修订错误地复用同一报告")
    auditor = login("AUDITOR")
    views = audit_views(auditor, directory, assigned, history[0])
    logout(auditor)
    check(not security and not unread and observed["report_parts"]==8 and observed["gateway_json"]>0
          and observed["receipt_reloads"]==2,
          "敏感信息检查失败 "+"、".join(sorted(set(security))))
    if os.environ.get("RECON_STACK_PRIVACY") == "1":
        # Additional checks only in the disposable local test process.
        from local_privacy import verify
        observed.update(verify(users,secrets))
    print(f"Browser logins {len(starts)}, first {starts[0]} ms, slowest {max(starts)} ms")
    print(f"Browser submissions {len(submissions)}, first {submissions[0]} ms, slowest {max(submissions)} ms")
    print(json.dumps({"revisions": 2, "receipts": 2, "first": "DIFF", "second": "MATCHED",
                      "audited_views": views, "privacy": observed, "stale_approval_guarded": True, "resumed": bool(resume), "browser": browser.version}))


if __name__ == "__main__":
    try:
        playwright, accounts = setup()
        with playwright() as engine:
            executable = os.getenv("E2E_CHROMIUM")
            if executable and (not Path(executable).is_absolute() or not Path(executable).is_file() or not os.access(executable, os.X_OK)):
                block("需指定 Chromium 可执行文件的绝对路径")
            browser = engine.chromium.launch(executable_path=executable)
            try:
                test_flow(browser, accounts)
            finally:
                browser.close()
    except AssertionError as exc:
        sys.exit("FAIL: " + str(exc))
    except Exception as exc:
        # Playwright errors may contain the last filled password or sensitive row.
        import traceback
        last = next((f.lineno for f in reversed(traceback.extract_tb(exc.__traceback__)) if f.filename == __file__), 0)
        sys.exit(f"FAIL: {type(exc).__name__} at portal.py:{last}")
