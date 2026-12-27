import test from "node:test";
import assert from "node:assert/strict";
import {allowed, panels, compareTrades, details, route, candidateBody, receiptBody, uploadFiles} from "../main/webapp/assets/model.js";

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
    const ready={enabled:true,gate_frozen:false,calendar:"OPEN",scan_age_seconds:12,disk_ready:true};
    assert.equal(dutyStatus(ready).title,"运行中");
    assert.equal(dutyStatus({...ready,calendar:"CLOSED"}).calendar,"休市");
    assert.equal(dutyStatus({...ready,calendar:"11:00"}).calendar,"特殊时段 11:00");
    assert.equal(dutyStatus({...ready,scan_age_seconds:240}).warnings.length,0);
    assert.match(dutyStatus({...ready,scan_age_seconds:241}).warnings.join(""),/失联/);
    assert.match(dutyStatus({...ready,scan_age_seconds:null}).warnings.join(""),/扫描记录/);
    assert.match(dutyStatus({...ready,calendar:"MISSING"}).warnings.join(""),/日历/);
    assert.match(dutyStatus({...ready,disk_ready:false}).warnings.join(""),/报告卷/);
    const frozen=dutyStatus({...ready,gate_frozen:true,scan_age_seconds:400});
    assert.equal(frozen.title,"已冻结");
    assert.doesNotMatch(frozen.warnings.join(""),/失联/);
    assert.equal(dutyStatus({...ready,enabled:false}).title,"范围停用");
});
