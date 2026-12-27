import test from "node:test";
import assert from "node:assert/strict";
import {allowed, panels, compareTrades, details, route, candidateBody, receiptBody, uploadFiles, columns, badge, text, caseHistory} from "../main/webapp/assets/model.js";

test("分币种控制额只用整数字符串，正负差精确呈现，笔数独立复核",async ()=>{
    const {validCounts,validCurrencyTotals,currencyTable,summaryChecks}=await import("../main/webapp/assets/model.js");
    const a="99999999999999999999999999999999999998";
    const b="99999999999999999999999999999999999999";
    const list=[{currency:"CNY",amount_a:a,amount_b:b,delta:"-1"},{currency:"USD",amount_a:"1",amount_b:"0",delta:"1"}];
    assert.ok(validCurrencyTotals(list));
    assert.equal(validCurrencyTotals([]),false);
    assert.match(currencyTable([]),/缺少分币种控制总额/);
    const display=currencyTable(list);
    assert.match(display,new RegExp("CNY.*"+a+".*"+b+".*-1.*USD","s"));
    assert.doesNotMatch(display,/e\+|跨币种合计|1\.0/);
    for(const patch of [{amount_a:1},{currency:"<img>"},{delta:"0"},{amount_b:b+"9"},{delta:"-0"},{amount_b:"01"}]){
        const invalid=[{...list[0],...patch}];
        assert.equal(validCurrencyTotals(invalid),false);
        assert.doesNotMatch(currencyTable(invalid),/<img>|通过/);
    }
    assert.equal(validCurrencyTotals([list[1],list[0]]),false);
    assert.equal(validCurrencyTotals([list[0],list[0]]),false);
    const s={result:"DIFF",conserved:true,count_a:5,count_b:4,matched:2,different:1,only_a:2,only_b:1};
    assert.ok(validCounts(s));
    assert.match(summaryChecks(s),/5 = 2 \+ 1 \+ 2.*4 = 2 \+ 1 \+ 1/s);
    for(const patch of [{conserved:false},{result:"MATCHED"},{count_b:7},{only_b:"1"},{matched:-1}]){
        assert.equal(validCounts({...s,...patch}),false);
        assert.match(summaryChecks({...s,...patch}),/请核查/);
    }
    assert.ok(allowed(["AUDITOR"],"reportTotals"));
    assert.ok(allowed(["REVIEWER"],"reportTotals"));
    for(const role of ["OPS","ADMIN","HANDLER","RECIPIENT"]) assert.equal(allowed([role],"reportTotals"),false);
});

test("批次同屏区分目标、原始来源、当前报告和上一轮失败，耗时来自服务端",async ()=>{
    const {batchCell,attemptHistory,duration,revisionFields,revisionRows}=await import("../main/webapp/assets/model.js");
    assert.equal(duration(0),"0 毫秒");
    assert.equal(duration(287),"287 毫秒");
    assert.equal(duration(61002),"1 分 1.002 秒");
    assert.equal(duration(7212000),"2 小时 0 分 12 秒");
    assert.equal(duration(null),"—");
    assert.equal(duration(-1),"—");
    const row={id:4,scope_id:"X",business_date:"2026-12-18",revision:3,target_revision:4,
        current_report_id:1,report_id:1,source_a_version:4,source_b_version:8,scope_queued:7,
        attempt_no:2,attempt_state:"RUNNING",progress:34,last_failure_no:1,last_failure_code:"<lease>",first_wait_ms:287};
    assert.match(batchCell(row,"revision"),/R3.*目标 R4/);
    assert.match(batchCell(row,"revision"),/A4 · B8/);
    assert.match(batchCell(row,"attempt_no"),/第 2 次.*计算中.*已写差异 34/s);
    assert.match(batchCell(row,"attempt_no"),/上次失败.*&lt;lease&gt;/s);
    assert.doesNotMatch(batchCell(row,"attempt_no"),/<lease>|34%/);
    assert.match(batchCell(row,"current_report_id"),/当前 #1/);
    assert.match(batchCell(row,"scope_queued"),/7 批.*287 毫秒/);
    const history=attemptHistory([{id:3,attempt_no:2,build:"a<b",state:"SUCCEEDED",progress:34,elapsed_ms:107,wait_ms:23}],"UTC");
    assert.match(history,/第 2 次.*a&lt;b.*23 毫秒.*107 毫秒.*已写差异 34/s);
    assert.doesNotMatch(history,/a<b|34%/);
    assert.match(attemptHistory([], "UTC"),/没有领取记录/);
    const base={...row,id:3,revision:2,artifact:"private",summary:{different:2},source_b_digest:"b".repeat(64)};
    const values=[base,row,{...row,id:7,scope_id:"Y"},{...row,id:8,business_date:"2026-12-17"}];
    assert.deepEqual(revisionRows(row,values),[base]);
    assert.equal(revisionFields("batches",base).source_b_digest,base.source_b_digest);
    assert.equal(revisionFields("batches",base).different,undefined);
    assert.equal(revisionFields("reports",base).different,2);
    for(const path of ["batches","reports"]) assert.equal(revisionFields(path,base).artifact,undefined);
});

test("分片进度区分观察、声明和校验，归档显示来源版次与逐片摘要", async () => {
    const {inputProgress,archiveDetails}=await import("../main/webapp/assets/model.js");
    assert.equal(route("#files?view=pending-inputs").endpoint,"pending-inputs");
    assert.equal(text("WAITING_PARTS","state"),"待补分片");
    assert.equal(text("uploads","channel"),"门户上传");
    assert.equal(text([2,5],"missing_parts"),"2、5");
    assert.equal(text([],"missing_parts"),"—");
    const pending={observed_parts:3,part_count:5};
    assert.match(inputProgress(pending),/3 \/ 5.*<progress.*value="3".*max="5"/);
    assert.doesNotMatch(inputProgress({observed_parts:1,part_count:null}),/<progress/);
    assert.match(inputProgress({...pending,stale:true}),/待核实/);
    const html=archiveDetails({id:13,source_version:2,state:"VALIDATED",manifest:{
        corrects_version:1,zero_declared:false,parts:[{name:"<img src=x>",part_no:1,records:23,bytes:249,
        sha256:"a".repeat(64)}]}},"Asia/Shanghai");
    assert.doesNotMatch(html,/<img/);
    assert.match(html,/更正前版本.*1/);
    assert.match(html,/&lt;img src=x&gt;.*23.*249.*a{64}/s);
    assert.doesNotMatch(html,/错误分片号|错误逻辑行/);
    const failed=archiveDetails({error_code:"INVALID_RECORD",line:15,part_no:3});
    assert.match(failed,/记录格式无效.*错误分片号.*3.*错误逻辑行.*15/);
    assert.match(archiveDetails({state:"QUARANTINED",error_code:"INVALID_MANIFEST"}),/清单格式无效/);
});

test("批次按业务时区展示预计完工，区分暂无基准、预计超时和已逾期", () => {
    assert.equal(text("NO_HISTORY","forecast_state"),"暂无基准");
    assert.match(badge("AT_RISK","forecast_state"),/attention.*预计超时/);
    assert.match(badge("OVERDUE","forecast_state"),/bad.*逾期/);
    assert.equal(text("BATCH_AT_RISK","code"),"预计核算超时（BATCH_AT_RISK）");
    const html=details({projected_at:"2026-12-18T17:32:00Z",input_rows:250},"Asia/Shanghai");
    assert.match(html,/预计核算完成.*2026-12-19 01:32:00/);
    assert.match(html,/双边输入行数.*250/);
});

test("处置历史区分操作人和前后责任人，历史缺项保留未知并转义完整意见", () => {
    const entry={id:9,history_format:"TRANSITION",version:7,actor:"Lead",action:"ASSIGN",
        created_at:"2026-12-18T12:00:00Z",reason:"已核对\n<script>1</script>",report_id:22,revision:4,
        previous_state:"OPEN",result_state:"ASSIGNED",previous_assignee:"first",assignee:"second"};
    const html=caseHistory([entry],"Asia/Shanghai");
    assert.match(html,/分派.*Lead/);
    assert.match(html,/R4.*#22/);
    assert.match(html,/责任人.*first.*→.*second/);
    assert.match(html,/待处理.*→.*已分派/);
    assert.match(html,/20:00:00/);
    assert.match(html,/已核对\n&lt;script&gt;1&lt;\/script&gt;/);
    assert.doesNotMatch(html,/<script>/);
    const old=caseHistory([{...entry,history_format:"LEGACY"}]);
    assert.match(old,/早期记录/);
    assert.doesNotMatch(old,/first|second|R4/);
    assert.match(caseHistory([]),/没有处理记录/);
});

test("领取记录分别显示服务端写入、未知和签收状态", () => {
    assert.ok(columns.assignments.includes("download_status"));
    assert.ok(columns.assignments.includes("downloaded_at"));
    assert.deepEqual(["NOT_DOWNLOADED","STREAMING","WRITTEN","UNKNOWN"].map(v=>text(v,"download_status")),
        ["未下载","传输中","服务端已写完","待核查"]);
    assert.match(badge("UNKNOWN","download_status"),/attention.*待核查/);
    assert.doesNotMatch(badge("WRITTEN","download_status"),/签收/);
});

test("值班、处理、复核、领取、审计、管理权限分别控制按钮", () => {
    assert.equal(allowed(["OPS"],"replay"),true);
    assert.equal(allowed(["OPS"],"approve"),false);
    assert.equal(allowed(["HANDLER"],"submit"),true);
    assert.equal(allowed(["HANDLER"],"approve"),false);
    assert.equal(allowed(["REVIEWER"],"approve"),true);
    assert.equal(allowed(["RECIPIENT"],"download"),true);
    assert.equal(allowed(["ADMIN"],"download"),false);
    assert.equal(allowed(["AUDITOR"],"submit"),false);
    assert.equal(allowed(["SOURCE_B"],"uploadA"),false);
    assert.equal(allowed(["SOURCE_B"],"uploadB"),true);
    assert.equal(allowed(["ADMIN"],"unknown"),false);
});
test("业务日和游标可恢复，非法路由不可进入网关", () => {
    assert.equal(Object.keys(panels).length,6);
    const parsed = route("#cases?business_date=2026-12-18&cursor=234&token=x");
    assert.equal(parsed.filter.cursor,"234");
    assert.equal(parsed.filter.token,undefined);
    assert.equal(route("#reports?view=../../metrics").endpoint,"reports");
    assert.equal(route("#constructor?view=me").page,"home");
});
test("差异值保留前导零、空边与大整数，并抵御标记注入", () => {
    const html = compareTrades({security_id:"000001",amount_minor:"900719925474099399",status:"<svg>"},null);
    assert.match(html,/000001/);
    assert.match(html,/900719925474099399/);
    assert.match(html,/缺边/);
    assert.match(html,/changed/);
    assert.doesNotMatch(html,/<svg>/);
    assert.doesNotMatch(details({token:"secret",note:"<script>",password:"secret"}),/secret|<script>/);
});
test("审批绑定快照和当前指针，签收绑定报告与分配", () => {
    const candidate = {id:22,digest:"abc",expected_current_report_id:15,snapshot_id:7,version:4};
    assert.deepEqual(candidateBody(candidate),{digest:"abc",snapshot_id:7,version:4,expected_current_report_id:15});
    assert.throws(()=>candidateBody({id:11,digest:"x"}));
    assert.deepEqual(receiptBody({delivery_id:9,id:7,report_id:4}),{delivery_id:9,report_id:4});
});
test("清单最后上传，拒绝越界路径、超限和重复分片", () => {
    const f = {name:"trades-001.csv",size:21};
    const m = {name:"manifest.json",size:1};
    assert.deepEqual(uploadFiles([m,f]),[f,m]);
    for(const bad of [{...m,size:1048577},{...f,name:"../trades-1.csv"},{...f,size:0},f]) {
        assert.throws(()=>uploadFiles([f,bad]));
    }
});
test("待签收按领取身份区分统计范围，列表独立使用服务端业务时区", async () => {
    const {unackedLabel,time}=await import("../main/webapp/assets/model.js");
    assert.equal(unackedLabel(["RECIPIENT","OPS"]),"我的待签收");
    assert.equal(unackedLabel(["ADMIN"]),"范围待签收");
    assert.match(time("2026-12-18T18:30:00Z","Asia/Shanghai"),/^2026-12-19 02:30:00$/);
    assert.equal(time("2026-12-18T16:00:00Z","Asia/Shanghai"),"2026-12-19 00:00:00");
    assert.match(time("2026-12-18T18:30:00Z","UTC"),/^2026-12-18 18:30:00$/);
});

test("差异原因使用中文，状态菜单保留业务入口筛选并转义未知值", async () => {
    const {text,filterChoices} = await import("../main/webapp/assets/model.js");
    assert.equal(text(["AMOUNT_MINOR","CURRENCY"],"reasons"),"金额不一致、币种不一致");
    assert.equal(text(["ONLY_B"],"reasons"),"仅 B 侧有记录");
    assert.equal(text(["OTHER"],"reasons"),"OTHER");
    assert.match(filterChoices("cases","state","UNCLOSED"),/value="UNCLOSED" selected>未结案/);
    assert.match(filterChoices("batches","state","PROCESSING"),/已排队/);
    assert.match(filterChoices("deliveries","state","DUE"),/临近截止/);
    assert.match(filterChoices("cases","reason","AMOUNT_MINOR"),/金额不一致/);
    assert.doesNotMatch(filterChoices("reports","state","<svg>"),/<svg>|UNCLOSED/);
    assert.doesNotMatch(details({reasons:["<img>"]}),/<img>/);
});

test("值班状态按服务器时钟分辨冻结、休市、失联和停用", async () => {
    const {dutyStatus}=await import("../main/webapp/assets/model.js");
    const ready={enabled:true,gate_frozen:false,calendar:"OPEN",scan_age_seconds:12,disk_ready:true,
        backup_point_at:"2026-12-26T03:00:00Z",backup_age_seconds:10};
    assert.equal(dutyStatus(ready).title,"运行中");
    assert.equal(dutyStatus({...ready,calendar:"CLOSED"}).calendar,"休市");
    assert.equal(dutyStatus({...ready,calendar:"11:00"}).calendar,"特殊时段 11:00");
    assert.equal(dutyStatus({...ready,scan_age_seconds:240}).warnings.length,0);
    assert.match(dutyStatus({...ready,scan_age_seconds:241}).warnings.join(""),/失联/);
    assert.match(dutyStatus({...ready,scan_age_seconds:null}).warnings.join(""),/扫描记录/);
    assert.match(dutyStatus({...ready,calendar:"MISSING"}).warnings.join(""),/日历/);
    assert.match(dutyStatus({...ready,disk_ready:false}).warnings.join(""),/报告卷/);
    assert.equal(dutyStatus({...ready,backup_age_seconds:900}).warnings.length,0);
    assert.match(dutyStatus({...ready,backup_age_seconds:901}).warnings.join(""),/恢复点.*15 分钟/);
    assert.match(dutyStatus({...ready,backup_age_seconds:-1}).warnings.join(""),/恢复点.*授时/);
    assert.match(dutyStatus({...ready,backup_age_seconds:null,backup_point_at:null,
        backup_at:"2026-12-26T03:00:00Z"}).warnings.join(""),/缺少.*恢复点/);
    const frozen=dutyStatus({...ready,gate_frozen:true,scan_age_seconds:400});
    assert.equal(frozen.title,"已冻结");
    assert.doesNotMatch(frozen.warnings.join(""),/失联/);
    assert.equal(dutyStatus({...ready,enabled:false}).title,"范围停用");
});

import {readCalendar, calendarMonth, calendarRange, changedDays, dayName} from "../main/webapp/assets/model.js";

test("日历仅接受唯一日期，拒绝被 JSON 覆盖的重复键和不存在的日期",()=>{
    const data={"2026-12-21":"15:00","2026-12-20":"CLOSED","2026-12-19":"OPEN"};
    assert.deepEqual(readCalendar(JSON.stringify(data)),data);
    assert.equal(dayName("15:00"),"特殊到达 15:00");
    assert.equal(dayName(undefined),"未配置");
    assert.throws(()=>readCalendar('{"2026-12-20":"CLOSED","2026-12-20":"OPEN"}'),/重复.*2026-12-20/);
    assert.throws(()=>readCalendar('{"2026-12-20":null,"2026-12-2\\u0030":"OPEN"}'),/重复/);
    for(const invalid of ['null','{}','[]','{"2026-12-19":null}','{"__proto__":"CLOSED"}',
        '{"2026-02-29":"OPEN"}','{"0000-01-01":"CLOSED"}','{"2026-12-19":"9:17"}',
        '{"2026-12-19":"24:00"}','{"2026-12-19":["OPEN"]}','{"2026-12-19":"OPEN\\n"}',
        '{"2026-12-19":"OPEN",}','{"2026-12-19":"CLOSED","foo":"00:00"}'])
        assert.throws(()=>readCalendar(invalid));
    assert.deepEqual(readCalendar("{}",true),{});
});
test("月历以周一为首列，按公历处理闰年、年界和缺失日",()=>{
    const leap=calendarMonth("2024-02");
    assert.deepEqual([leap.offset,leap.days.length,leap.previous,leap.next],[3,29,"2024-01","2024-03"]);
    assert.equal(leap.days.at(-1),"2024-02-29");
    assert.equal(calendarMonth("2026-02").offset,6);
    assert.equal(calendarMonth("2026-12").next,"2027-01");
    assert.equal(calendarMonth("2027-01").previous,"2026-12");
    assert.equal(calendarMonth("0001-01").previous,null);
    assert.equal(calendarMonth("9999-12").next,null);
    assert.throws(()=>calendarMonth("2026-13"));
});
test("日历区间显式生效并逐日列出新增、覆盖和清除，原快照保持不变",()=>{
    const original={"2027-01-01":"CLOSED","2027-01-02":"OPEN"};
    const bulk=calendarRange(original,"2026-12-31","2027-01-01","08:15");
    const next=calendarRange(bulk,"2027-01-02","2027-01-02",null);
    assert.deepEqual(changedDays(original,next),[
        ["2026-12-31",undefined,"08:15"],["2027-01-01","CLOSED","08:15"],["2027-01-02","OPEN",undefined]
    ]);
    assert.deepEqual(changedDays(original,{"2027-01-02":"OPEN","2027-01-01":"CLOSED"}),[]);
    assert.equal(bulk["2027-01-02"],"OPEN");
    assert.deepEqual(Object.keys(next),["2026-12-31","2027-01-01"]);
    assert.throws(()=>calendarRange(original,"2027-01-02","2027-01-01","OPEN"));
    assert.throws(()=>calendarRange(original,"2027-01-02","2027-01-02",""));
    assert.throws(()=>calendarRange(original,"2027-02-29","2027-03-01","CLOSED"));
    assert.throws(()=>calendarRange(original,"0001-01-01","9999-12-31","OPEN"),/1 MiB/);
    assert.equal(calendarRange({},"9999-12-31","9999-12-31","23:59")["9999-12-31"],"23:59");
});

import {calendarCoverage} from "../main/webapp/assets/model.js";

test("告警历史区分检测、提醒、人工认领、旧时间缺失和恢复",async()=>{
    const {filterChoices,alertHistory}=await import("../main/webapp/assets/model.js");
    assert.match(filterChoices("alerts","state","UNCLOSED"),/value="UNCLOSED" selected>未结告警/);
    const rows=[
        {event_type:"RECOVERED",occurred_at:"2026-12-18T15:05:00Z",actor:"reviewer"},
        {event_type:"REMINDER",occurred_at:"2026-12-18T15:00:00Z",actor:"<operator>",reminder_no:2},
        {event_type:"ACKNOWLEDGED",legacy:true,occurred_at:null,actor:"<operator>"},
        {event_type:"OPEN",legacy:true,occurred_at:"2026-12-18T12:00:00Z"}];
    const html=alertHistory(rows,"Asia/Shanghai");
    assert.match(html,/确认恢复/);
    assert.match(html,/第 2 次提醒/);
    assert.match(html,/23:00:00/);
    assert.match(html,/早期记录/);
    assert.match(html,/时间未记录/);
    assert.match(html,/首次发现/);
    assert.match(html,/&lt;operator&gt;/);
    assert.doesNotMatch(html,/<operator>/);
    assert.match(alertHistory([]),/没有告警记录/);
    assert.equal(text("MISSING","code"),"缺少到件（MISSING）");
    assert.equal(text("DOWNLOAD_UNKNOWN","code"),"下载结果未知（DOWNLOAD_UNKNOWN）");
    assert.equal(text("MISSING","object_key"),"MISSING");
    assert.equal(text("NEW_CODE","code"),"NEW_CODE");
    assert.equal(text("constructor","code"),"constructor");
    assert.doesNotMatch(details({code:"<img src=x>"}),/<img/);
});
test("连续覆盖从启用日期开始，保留空缺，不猜测开休市",()=>{
    const data={"2027-01-01":"OPEN","2027-01-02":"CLOSED","2027-01-04":"09:00"};
    assert.deepEqual(calendarCoverage(data,"2027-01-01"),{through:"2027-01-02",missing:"2027-01-03"});
    assert.deepEqual(calendarCoverage(data,"2027-01-03"),{through:null,missing:"2027-01-03"});
    assert.deepEqual(calendarCoverage(data,"2027-01-04"),{through:"2027-01-04",missing:"2027-01-05"});
    assert.deepEqual(calendarCoverage({"9999-12-31":"OPEN"},"9999-12-31"),{through:"9999-12-31",missing:null});
    assert.equal(calendarCoverage(data,""),null);
});
