export const panels = {
    home:     {dashboard:"值班概览",alerts:"告警队列"},
    files:    {deliveries:"应到清单","pending-inputs":"分片进度",files:"接收与归档"},
    batches:  {batches:"批次记录","replay-requests":"补跑申请"},
    cases:    {cases:"差异单"},
    reports:  {reports:"正式与历史版",assignments:"我的领取",receipts:"我的回执",withdrawals:"撤回申请"},
    admin:    {"config-versions":"配置与授权",audit:"审计记录"}
};
export const roleNames = {OPS:"运维",ADMIN:"管理员",AUDITOR:"审计员",HANDLER:"业务处理人",
    REVIEWER:"复核人",RECIPIENT:"领取人",SOURCE_A:"A 侧供方",SOURCE_B:"B 侧供方"};
const writers = {
    reportTotals:["REVIEWER","AUDITOR"],
    uploadA:["SOURCE_A"],uploadB:["SOURCE_B"],replay:["OPS"],cancel:["OPS"],ack:["OPS"],
    approve:["REVIEWER"],assign:["HANDLER","REVIEWER"],submit:["HANDLER"],review:["REVIEWER"],
    cases:["HANDLER","REVIEWER","AUDITOR"],audit:["ADMIN","AUDITOR"],
    "config-versions":["ADMIN","AUDITOR","REVIEWER"],receipts:["RECIPIENT"],assignments:["RECIPIENT"],
    comment:["HANDLER","REVIEWER"],withdraw:["OPS"],download:["RECIPIENT"],config:["ADMIN"]
};
export function allowed(roles, action) {
    return Object.hasOwn(writers,action) && roles.some(role=>writers[action].includes(role));
}
export function unackedLabel(roles) {
    return allowed(roles,"assignments") ? "我的待签收" : "范围待签收";
}
export function route(hash) {
    const [raw, query=""] = hash.slice(1).split("?");
    const page = Object.hasOwn(panels, raw) ? raw : "home";
    const q = new URLSearchParams(query);
    const view = q.get("view");
    const endpoint = Object.hasOwn(panels[page], view) ? view : Object.keys(panels[page])[0];
    const filter = {};
    for(const field of ["business_date","state","cursor","reason"]) {
        if(q.get(field) && (field!=="reason" || endpoint==="cases")) filter[field] = q.get(field);
    }
    return {page,endpoint,filter};
}
export function link(page,view,params={}) {
    return "#" + page + "?" + new URLSearchParams({view,...params});
}
export const fields = {
    observed_parts:"已见分片",manifest_present:"已见清单",missing_parts:"缺片编号",channel:"接入通道",
    stale:"记录待核实",corrects_version:"更正前版本",zero_declared:"声明零成交",generated_at:"清单生成时间",
    schema_version:"清单版本",totals:"分币种控制总额",part_progress:"分片进度",
    manifest_digest:"清单摘要",error_part:"错误分片号",error_line:"错误逻辑行",
    id:"编号",scope_id:"核对范围",business_date:"业务日",source:"来源",source_version:"来源版本",
    file_type:"文件类型",state:"状态",status:"成交状态",due_at:"到件截止",deadline:"交付截止",digest:"制品摘要",
    parts:"分片",part_count:"分片数",manifest_id:"清单编号",name:"文件名",
    sha256:"文件摘要",bytes:"字节",records:"笔数",part_no:"分片号",line:"逻辑行",error_code:"错误码",
    code:"原因码",object_key:"告警对象",severity:"级别",created_at:"创建时间",updated_at:"更新时间",
    acknowledged_at:"认领时间",last_reminded_at:"最近提醒",reminder_count:"提醒次数",recovered_at:"核实恢复",
    closed_at:"关闭时间",resolved_by:"恢复复核人",reviewable:"允许独立核查",
    actor:"操作人",action:"动作",detail:"详情",reason:"说明",reasons:"差异原因",assignee:"责任人",key:"成交键",
    a:"A 侧",b:"B 侧",attempt_id:"尝试编号",attempt_no:"尝试序号",lease_until:"租约截止",heartbeat_at:"最近心跳",
    scope_queued:"范围排队",attempt_started_at:"本次领取",attempt_state:"尝试状态",snapshot_at:"快照时间",
    source_a_id:"A 侧清单",source_a_version:"A 侧版本",source_a_digest:"A 侧清单摘要",
    source_b_id:"B 侧清单",source_b_version:"B 侧版本",source_b_digest:"B 侧清单摘要",
    last_failure_no:"上次失败序号",last_failure_code:"上次失败原因",last_failure_at:"上次失败时间",
    first_wait_ms:"首次等待",wait_ms:"领取前等待",elapsed_ms:"尝试历时",
    observed_at:"记录时间",input_rows:"双边输入行数",sample_count:"历史样本数",projected_at:"预计核算完成",
    beyond_window:"预计超过 30 天",forecast_state:"时限预警",
    fence_token:"防旧令牌",revision:"修订",batch_id:"批次编号",target_revision:"目标修订",candidate_id:"候选编号",
    snapshot_id:"快照编号",result:"核算结果",version:"控制版本",report_id:"报告编号",delivery_id:"领取编号",
    report_state:"报告状态",current_report_id:"当前报告",expected_current_report_id:"预期当前报告",summary:"对账摘要",content_digest:"内容摘要",
    recipient:"接收方",download_status:"下载状态",downloaded_at:"上次写完时间",acked_at:"签收时间",kind:"分类",actor_id:"操作人编号",request_id:"请求号",
    approved_by:"复核人",submitted_by:"提交人",mode:"补跑模式",config:"配置",grant:"授权变更",username:"账号",
    timezone:"业务时区",arrival:"到达时限",mapping:"字段映射",start:"启用日期",calendar:"交易日历",confirmed:"口径确认",
    market:"市场",trade_id:"成交编号",sub_id:"子编号",security_id:"证券代码",side:"方向",quantity:"数量",
    amount_minor:"金额（最小单位）",currency:"币种",matched:"匹配",different:"同键差异",only_a:"仅 A",only_b:"仅 B",
    count_a:"A 侧笔数",count_b:"B 侧笔数",total_a_minor:"A 侧金额",total_b_minor:"B 侧金额",conserved:"守恒校验",
    scheduled_at:"排队时间",started_at:"开始时间",finished_at:"结束时间",next_attempt_at:"下次尝试",
    alert_id:"告警编号",receipt_id:"回执编号",received_at:"接收时间",validated_at:"校验时间",published_at:"发布时间",
    scan_at:"最近扫描",disk_free_bytes:"磁盘剩余",backup_at:"备份登记",backup_point_at:"共同恢复点",backup_age_seconds:"恢复点距今（秒）",owner:"值班负责人",retention_days:"留存天数",grant_change:"授权变更",due:"结案截止",
    submitter:"提交人",rule_id:"规则编号",manifest:"清单",last_seen:"最近出现",
    available_at:"可领取时间",progress:"已写差异笔数",build:"构建版本",frozen:"已冻结"
};
const names = {EXPECTED:"应到",RECEIVED:"已接收",VALIDATED:"通过校验",QUARANTINED:"已隔离",
    WAITING_MANIFEST:"待交清单",PENDING_SCAN:"待扫描",WAITING_PARTS:"待补分片",WAITING_PREDECESSOR:"待补前版",
    NO_HISTORY:"暂无基准",ON_TIME:"预计按时",AT_RISK:"预计超时",OUT_OF_WINDOW:"超出估算期",
    QUEUED:"已排队",RUNNING:"计算中",REVIEW_PENDING:"待复核",PUBLISHED:"已发布",FAILED:"失败",LEASE_LOST:"租约失效",
    CANCELLED:"已取消",REJECTED:"已退回",SUPERSEDED:"已替代",MATCHED:"完全相符",DIFF:"存在差异",CURRENT:"当前版",
    WITHDRAWN:"已撤回",PENDING:"待处理",AVAILABLE:"可领取",ACKED:"已确认",FROZEN:"已冻结",OPEN:"待处理",
    ASSIGNED:"已分派",SUBMITTED:"已提交",CLOSED:"已关闭",REOPENED:"已重开",RESOLVED:"已恢复",ACKNOWLEDGED:"已认领",
    DISAPPEARED:"差异消失待确认",UNKNOWN:"待核查",APPROVED:"已批准",DRAFT:"草稿",RETRY:"原快照重试",CORRECTION:"更正",
    EXPECTING:"待校验",LATE:"迟到",DUE:"临近截止",PROCESSING:"排队与计算",UNCLOSED:"未结案",UNACKED:"待签收",
    NOT_DOWNLOADED:"未下载",STREAMING:"传输中",WRITTEN:"服务端已写完",OVERDUE:"逾期",SUCCEEDED:"已完成",L:"仅 A",R:"仅 B",D:"同键差异",M:"匹配"};
const reasons = {
    AMOUNT_MINOR:"金额不一致", CURRENCY:"币种不一致", QUANTITY:"数量不一致", SECURITY_ID:"证券代码不一致",
    SIDE:"买卖方向不一致", STATUS:"成交状态不一致", ONLY_A:"仅 A 侧有记录", ONLY_B:"仅 B 侧有记录"
};
const states = {
    alerts:["UNCLOSED","OPEN","ACKNOWLEDGED","CLOSED"],
    deliveries:["EXPECTING","LATE","DUE","EXPECTED","RECEIVED","VALIDATED","QUARANTINED"],
    "pending-inputs":["WAITING_MANIFEST","PENDING_SCAN","WAITING_PARTS","WAITING_PREDECESSOR"],
    files:["RECEIVED","VALIDATED","QUARANTINED"],
    batches:["PROCESSING","QUEUED","RUNNING","REVIEW_PENDING","PUBLISHED","FAILED","CANCELLED","REJECTED","SUPERSEDED"],
    cases:["UNCLOSED","OPEN","ASSIGNED","SUBMITTED","CLOSED","REOPENED","DISAPPEARED"],
    reports:["CURRENT","SUPERSEDED","WITHDRAWN"],
    assignments:["UNACKED","AVAILABLE","ACKED","OVERDUE","FROZEN"],
    withdrawals:["PENDING","APPROVED"], "replay-requests":["PENDING","APPROVED"],
    "config-versions":["PENDING","APPROVED","REJECTED"]
};
export function filterChoices(endpoint,field,selected) {
    const reason=field==="reason";
    const labels=reason?reasons:endpoint==="alerts"?{...names,UNCLOSED:"未结告警",OPEN:"待认领"}:names;
    const codes=reason?Object.keys(reasons):[...(states[endpoint]||[])];
    // Preserve a bookmarked filter from a newer server, without interpreting it as markup.
    if(selected && !codes.includes(selected)) codes.push(selected);
    return '<option value="">'+(reason?"全部原因":"全部状态")+'</option>'+codes.map(code=>
        '<option value="'+esc(code)+'"'+(selected===code?" selected":"")+'>'+
        esc(Object.hasOwn(labels,code)?labels[code]:code)+'</option>').join("");
}
export const columns = {
    "pending-inputs":["business_date","source","source_version","channel","state","part_progress","manifest_present","missing_parts","observed_at"],
    deliveries:["business_date","source","file_type","state","arrival","deadline","due_at","source_version","manifest_id"],
    files:["id","business_date","source","source_version","state","part_count","digest","error_code","created_at"],
    batches:["business_date","revision","state","current_report_id","attempt_no","scope_queued","deadline","lease_until"],
    "replay-requests":["id","business_date","mode","state","snapshot_id","actor","submitted_by","reason","created_at"],
    reports:["id","business_date","revision","state","result","digest","created_at"],
    cases:["id","business_date","key","kind","reasons","state","assignee","due_at","due","version"],
    assignments:["delivery_id","business_date","report_id","revision","recipient","state","report_state","download_status","downloaded_at","due_at","deadline"],
    receipts:["id","business_date","report_id","revision","recipient","delivery_id","created_at"],
    withdrawals:["id","report_id","state","actor","submitted_by","reason","created_at"],
    alerts:["id","business_date","code","object_key","state","actor","reminder_count","created_at","last_seen"],
    "config-versions":["id","version","state","actor","submitted_by","reason","created_at"],
    audit:["id","actor","action","detail","request_id","created_at"]
};
export function esc(value) {
    return String(value??"").replace(/[&<>"']/g,ch=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]));
}
export function label(key) {
    return Object.hasOwn(fields,key) ? fields[key] : key;
}
let clockZone,clockFormatter;
export function time(value,zone="Asia/Shanghai") {
    if(!value) return "—";
    try {
        if(clockZone!==zone) {
            clockFormatter=new Intl.DateTimeFormat("en-US",{
                timeZone:zone,hourCycle:"h23",year:"numeric",month:"2-digit",day:"2-digit",
                hour:"2-digit",minute:"2-digit",second:"2-digit"
            });
            clockZone=zone;
        }
        const fields={};
        for(const part of clockFormatter.formatToParts(new Date(value))) fields[part.type]=part.value;
        return fields.year+"-"+fields.month+"-"+fields.day+" "+fields.hour+":"+fields.minute+":"+fields.second;
    } catch {return value;}
}
// Keep the stable code visible so the duty operator can match a runbook or
// log entry. Only the alert code field is translated, never an object key.
const alertCodes = Object.freeze({
    MISSING:"缺少到件",MISSING_PART:"缺少分片",MISSING_PREDECESSOR:"缺少前一版本",
    MISSING_CALENDAR:"缺少批准日历",BATCH_OVERDUE:"批次逾期",OVERDUE:"签收逾期",
    BATCH_AT_RISK:"预计核算超时",
    INVALID_MANIFEST:"清单格式无效",IDENTITY_MISMATCH:"清单与投递身份不符",BAD_LENGTH:"文件长度不符",
    CONTROL_MISMATCH:"控制总额或笔数不符",INVALID_RECORD:"记录格式无效",STALE_VERSION:"来源版本过旧",
    SOURCE_PERMISSION:"文件权限不符",UPLOAD_CONFLICT:"上传登记冲突",ARCHIVE_MISSING:"归档缺失",
    ARCHIVE_INVALID:"归档校验失败",DUPLICATE_KEY:"同侧成交键重复",
    DOWNLOAD_UNKNOWN:"下载结果未知",ARTIFACT_UNAVAILABLE:"暂时无法读取报告",
    ARTIFACT_INVALID:"报告校验失败",SOURCE_CHANGED:"来源文件变化",UNSAFE_PATH:"路径不安全",
    VERSION_CONFLICT:"同版内容冲突",INVALID_CORRECTION:"更正引用无效",BAD_DIGEST:"摘要不符",
    INVARIANT_FAILED:"守恒校验失败",RESOURCE_LIMIT:"资源不足",STORAGE_ERROR:"存储异常",
    LEASE_LOST:"执行租约失效",CANCELLED:"任务取消",WITHDRAWN:"报告已撤回"
});
export function text(value,key="",zone="Asia/Shanghai") {
    if(value==null || value==="") return "—";
    if(typeof value==="boolean") return value ? "是" : "否";
    if(["first_wait_ms","elapsed_ms","wait_ms"].includes(key)) return duration(value);
    if(key==="channel") return value==="inbox"?"目录投递":value==="uploads"?"门户上传":String(value);
    if(key==="missing_parts" && Array.isArray(value)) return value.join("、") || "—";
    if(key==="reasons" && Array.isArray(value))
        return value.map(code=>Object.hasOwn(reasons,code)?reasons[code]:String(code)).join("、") || "—";
    if(typeof value==="object") return JSON.stringify(value,null,2);
    if(["code","error_code","last_failure_code"].includes(key) && Object.hasOwn(alertCodes,value)) return alertCodes[value]+"（"+value+"）";
    if(/(_at|_until)$/.test(key) || (["due","deadline","arrival","last_seen"].includes(key) && String(value).includes("T"))) return time(value,zone);
    if(["state","kind","mode","result","report_state","download_status","forecast_state","attempt_state"].includes(key) && Object.hasOwn(names,value)) return names[value];
    return String(value);
}
export function badge(value,key="state") {
    const tone = ["MATCHED","PUBLISHED","APPROVED","VALIDATED","CURRENT","CLOSED","ACKED","RESOLVED"].includes(value)
        ? "ok" : ["FAILED","WITHDRAWN","QUARANTINED","FROZEN","LEASE_LOST","OVERDUE"].includes(value)
        ? "bad" : ["DIFF","REVIEW_PENDING","UNKNOWN","REOPENED","OPEN","PENDING","AT_RISK","OUT_OF_WINDOW"].includes(value) ? "attention":"";
    return '<span class="mark '+tone+'">'+esc(text(value,key))+'</span>';
}
const alertEvents = {OPEN:"首次发现",ACKNOWLEDGED:"运维认领",RECOVERED:"确认恢复",CLOSED:"关闭告警"};
export function alertHistory(items,zone) {
    if(!items.length) return '<p class="empty">没有告警记录</p>';
    const rows=items.map(e=>{
        const label=e.event_type==="REMINDER"?"第 "+e.reminder_no+" 次提醒":
            (Object.hasOwn(alertEvents,e.event_type)?alertEvents[e.event_type]:e.event_type);
        const at=e.occurred_at?time(e.occurred_at,zone):"时间未记录";
        const person=e.actor?(e.event_type==="REMINDER"?"当时认领人　":"")+e.actor:
            e.legacy?"未记录":e.event_type==="REMINDER"?"尚未认领":"系统";
        return `<li data-event="${esc(e.event_type)}"><div class="event-change">
            <strong>${esc(label)}</strong><span>${esc(person)}</span>
            <small>${e.legacy?"早期记录 · ":""}${esc(at)}</small></div></li>`;
    }).join("");
    return `<ol class="event-history" aria-label="告警经过">${rows}</ol>`;
}
const caseActions = {ASSIGN:"分派",SUBMIT:"提交复核",CLOSE:"确认关闭",RETURN:"退回",REOPEN:"重开",COMMENT:"补充证据"};
export function caseHistory(items,zone) {
    if(!items.length) return '<p class="empty">当前没有处理记录</p>';
    const result=items.map(e=>{
        const action=Object.hasOwn(caseActions,e.action)?caseActions[e.action]:e.action;
        let context='<small>早期记录未保存当时的报告、状态和责任人</small>';
        if(e.history_format==="TRANSITION") {
            const owners=(before,after,empty)=>{
                const v=esc(after||empty);
                return before===after?v:esc(before||empty)+" → "+v;
            };
            context=`<div class="event-change"><span>R${esc(e.revision)} · 报告 #${esc(e.report_id)}</span>
                <span>${badge(e.previous_state)} → ${badge(e.result_state)}</span></div>
                <div>责任人　${owners(e.previous_assignee,e.assignee,"未分派")}</div>`;
            if(e.previous_submitter || e.submitter) {
                context+=`<div>最近提交人　${owners(e.previous_submitter,e.submitter,"未提交")}</div>`;
            }
        }
        return `<li data-event="${esc(e.id)}">
            <div class="event-change"><span><strong>${esc(action)}</strong>　${esc(e.actor)}</span>
                <small>${esc(time(e.created_at,zone))} · 操作前版本 ${esc(e.version)}</small></div>
            ${context}<p>${esc(e.reason)}</p></li>`;
    }).join("");
    return `<ol class="event-history" aria-label="处理历史">${result}</ol>`;
}
export function details(data,zone) {
    return '<dl class="details">'+Object.entries(data||{})
        .filter(([key])=>!["token","password","secret","api_token","password_hash"].includes(key.toLowerCase()))
        .map(([key,v])=>'<dt>'+esc(label(key))+'</dt><dd>'+esc(text(v,key,zone))+'</dd>').join("")+'</dl>';
}
export function inputProgress(row) {
    const n=Number(row.observed_parts), total=row.part_count;
    const caption=Number.isSafeInteger(total)&&total>0?
        `<span>${esc(n)} / ${esc(total)}</span><progress aria-label="观察到的分片" value="${esc(n)}" max="${esc(total)}"></progress>`:
        `<span>${esc(n)} 片 · 总数未知</span>`;
    return `<div class="input-progress">${caption}${row.stale?'<small class="attention">记录待核实</small>':""}</div>`;
}
export function archiveDetails(row,zone) {
    const {manifest}=row;
    const parts=manifest?.parts;
    const receipt={id:row.id,business_date:row.business_date,source:row.source,source_version:row.source_version,
        state:row.state,actor:row.actor,created_at:row.created_at,manifest_digest:row.digest};
    if(row.error_code) {
        receipt.error_code=row.error_code;
        if(row.part_no>0) receipt.error_part=row.part_no;
        if(row.line>0) receipt.error_line=row.line;
    }
    const head=details(receipt,zone);
    if(!Array.isArray(parts)||!parts.length) return head+'<p class="muted">无可用的清单分片。请按错误码核查原始投递。</p>';
    const summary={schema_version:manifest.schema_version,generated_at:manifest.generated_at,part_count:manifest.part_count,
        zero_declared:manifest.zero_declared,corrects_version:manifest.corrects_version||null};
    const entries=parts.map(p=>`<li><div class="line"><strong>#${esc(p.part_no)} · ${esc(p.name)}</strong>
        <span>${esc(p.records)} 笔 · ${esc(p.bytes)} 字节</span></div>
        <code>SHA-256 ${esc(p.sha256)}</code></li>`).join("");
    const totals=Array.isArray(manifest.totals)?manifest.totals.map(t=>
        `<li>${esc(t.currency)} · ${esc(t.records)} 笔 · ${esc(t.amount_minor)} 最小货币单位</li>`).join(""):"";
    return head+'<h3>清单声明</h3>'+details(summary,zone)+
        (totals?`<ul class="manifest-totals">${totals}</ul>`:"")+
        `<h3>清单分片（${parts.length}）</h3><ol class="manifest-parts">${entries}</ol>`;
}
export function validCounts(s) {
    if(!s||s.conserved!==true) return false;
    const fields=[s.count_a,s.count_b,s.matched,s.different,s.only_a,s.only_b];
    return fields.every(v=>Number.isSafeInteger(v)&&v>=0)&&
        s.count_a===s.matched+s.different+s.only_a&&s.count_b===s.matched+s.different+s.only_b&&
        s.result===(s.different+s.only_a+s.only_b===0?"MATCHED":"DIFF");
}
export function summaryChecks(summary) {
    if(!validCounts(summary))return '<p class="message bad">笔数或守恒标记不一致，请核查。</p>';
    const s=summary;
    return `<section class="count-proof"><h3>笔数守恒</h3>
        <p>本侧笔数 = 匹配 + 同键差异 + 仅本侧</p>
        <p>A 侧　${s.count_a} = ${s.matched} + ${s.different} + ${s.only_a}</p>
        <p>B 侧　${s.count_b} = ${s.matched} + ${s.different} + ${s.only_b}</p></section>`;
}
export function validCurrencyTotals(rows) {
    const amount=x=>typeof x==="string"&&/^(0|[1-9][0-9]{0,37})$/.test(x);
    return Array.isArray(rows)&&rows.length>0&&rows.every((v,i)=>v&&typeof v.currency==="string"&&/^[A-Z]{3}$/.test(v.currency)&&
        (!i||rows[i-1].currency<v.currency)&&amount(v.amount_a)&&amount(v.amount_b)&&
        typeof v.delta==="string"&&/^(0|-?[1-9][0-9]{0,37})$/.test(v.delta)&&
        BigInt(v.amount_a)-BigInt(v.amount_b)===BigInt(v.delta));
}
export function currencyTable(rows) {
    if(Array.isArray(rows)&&!rows.length) return '<p class="message bad">缺少分币种控制总额。零成交也应有币种和零金额。</p>';
    if(!validCurrencyTotals(rows)) return '<p class="message bad">币种顺序、金额或差额不一致，请核查。</p>';
    const body=rows.map(v=>`<tr data-currency="${v.currency}">
        <td data-label="币种">${v.currency}</td><td data-label="A 侧">${v.amount_a}</td>
        <td data-label="B 侧">${v.amount_b}</td><td data-label="差额" class="${v.delta==="0"?"":"attention"}">${v.delta}</td></tr>`).join("");
    return `<div class="scroller list currency-list"><table>
        <thead><tr><th>币种</th><th>A 侧</th><th>B 侧</th><th>差额</th></tr></thead>
        <tbody>${body}</tbody></table></div>`;
}
export function duration(ms) {
    if(!Number.isSafeInteger(ms)||ms<0) return "—";
    if(ms<1000) return ms+" 毫秒";
    const h=Math.floor(ms/3600000), m=Math.floor(ms/60000)%60;
    return (h?h+" 小时 ":"")+(m||h?m+" 分 ":"")+ms%60000/1000+" 秒";
}
export function batchCell(row,key,zone) {
    const val=k=>esc(text(row[k],k,zone));
    const small=(value,style="")=>`<small class="${style}">${value}</small>`;
    let html;
    switch(key) {
    case "business_date":
        html=val(key)+small("批次 #"+val("id"));
        break;
    case "revision":
        html=`<strong>R${val("revision")}</strong>`+small("目标 R"+val("target_revision"))+
            small("A"+val("source_a_version")+" · B"+val("source_b_version"));
        break;
    case "state":
        html=badge(row.state)+(row.result?small(val("result")):"")+(row.frozen?small("业务日冻结","bad"):"");
        break;
    case "current_report_id":
        html=row.current_report_id?"当前 #"+val(key):"无当前版";
        if(row.report_id) html+=small("本版 #"+val("report_id")+" · "+val("report_state"));
        if(row.candidate_id) html+=small("候选 #"+val("candidate_id"));
        break;
    case "attempt_no":
        html=row.attempt_no?`第 ${val(key)} 次 · ${val("attempt_state")}`+small("已写差异 "+val("progress")):"尚未领取";
        if(row.last_failure_no) html+=small(`上次失败 #${val("last_failure_no")} · ${val("last_failure_code")}`,"attention");
        break;
    case "scope_queued":
        html=val(key)+" 批"+small("首次等待 "+val("first_wait_ms"));
        if(row.state==="QUEUED"&&row.attempt_no) html+=small("可重试 "+val("available_at"));
        break;
    case "deadline":
        html=val(key)+(row.forecast_state?small(badge(row.forecast_state,"forecast_state")):"")+
            (row.projected_at?small("预计核算完成 "+val("projected_at")):"");
        break;
    case "lease_until":
        html=val(key)+(row.lease_until?small("心跳 "+val("heartbeat_at")):"");
        break;
    default: return val(key);
    }
    return `<div class="batch-cell">${html}</div>`;
}
export function attemptHistory(items,zone) {
    if(!items.length) return '<p class="empty">尚没有领取记录</p>';
    const entries=items.map(a=>{
        const v=key=>esc(text(a[key],key,zone));
        const timings={created_at:a.created_at,heartbeat_at:a.heartbeat_at,lease_until:a.lease_until,finished_at:a.finished_at};
        return `<li data-attempt="${v("id")}">
            <div class="event-change"><strong>第 ${v("attempt_no")} 次 · ${badge(a.state)}</strong>
            <small>尝试 #${v("id")} · 构建 ${v("build")}</small></div>
            <p>领取前等待 ${v("wait_ms")} · 历时 ${v("elapsed_ms")} · 已写差异 ${v("progress")}</p>
            ${a.error_code?'<p class="bad">'+v("error_code")+'</p>':""}
            ${details(timings,zone)}</li>`;
    }).join("");
    return `<ol class="event-history" aria-label="尝试时间线">${entries}</ol>`;
}
export function revisionRows(row,items) {
    return items.filter(item=>item.id!==row.id&&item.scope_id===row.scope_id&&item.business_date===row.business_date);
}
export function revisionFields(endpoint,row) {
    const pick=(obj,keys)=>Object.fromEntries(keys.map(key=>[key,obj?.[key]]));
    if(endpoint==="batches")return pick(row,["revision","id","state","snapshot_id","rule_id","source_a_version","source_b_version",
        "result","candidate_id","report_id","report_state","attempt_no","attempt_state","last_failure_code",
        "created_at","deadline","source_a_id","source_a_digest","source_b_id","source_b_digest"]);
    if(endpoint==="reports")return {...pick(row,["revision","id","state","digest","content_digest"]),
        ...pick(row.summary,["result","conserved","count_a","count_b","different","matched","only_a","only_b","total_a_minor","total_b_minor"])};
    throw Error("当前对象不支持对比");
}
export function compareTrades(a,b) {
    const keys = ["market","trade_id","sub_id","security_id","side","quantity","amount_minor","currency","status","part_no","line"];
    function get(row,key) {
        if(!row) return "缺边";
        const pascal = key.split("_").map(t=>t==="id"?"ID":t[0].toUpperCase()+t.slice(1)).join("");
        return text(row[key]??row[pascal],key);
    }
    return '<div class="scroller"><table><thead><tr><th>核对字段</th><th>A 侧</th><th>B 侧</th></tr></thead><tbody>'+
        keys.map(key=>{
            const left=get(a,key),right=get(b,key);
            const changed=left!==right && !["part_no","line"].includes(key);
            return '<tr'+(changed?' class="changed"':'')+'><td>'+label(key)+'</td><td>'+esc(left)+'</td><td>'+esc(right)+'</td></tr>';
        }).join("")+'</tbody></table></div>';
}
export function candidateBody(c) {
    if(!c.digest || c.version==null || !c.snapshot_id || !Object.hasOwn(c,"expected_current_report_id")) {
        throw Error("复核所需版本信息不完整，请重新查询候选。");
    }
    return {digest:c.digest,snapshot_id:c.snapshot_id,expected_current_report_id:c.expected_current_report_id??0,version:c.version};
}
export function receiptBody(row) {
    return {delivery_id:row.delivery_id??row.id,report_id:row.report_id};
}
export function uploadFiles(files) {
    const names=new Set();
    for(const f of files) {
        if(names.has(f.name) || !/^(manifest\.json|[A-Za-z0-9][A-Za-z0-9._-]{0,119}\.csv)$/.test(f.name)) {
            throw Error("文件名非法或存在重复分片。只接受 CSV 基名和 manifest.json。");
        }
        if(f.size<=0 || f.size>(f.name==="manifest.json"?1:256)*1048576) {
            throw Error(f.name+" 为空或超过上传限制。");
        }
        names.add(f.name);
    }
    return [...files].sort((a,b)=>Number(a.name==="manifest.json")-Number(b.name==="manifest.json"));
}

// Use the database snapshot for freshness. Workstation clocks can differ from the server.
export function dutyStatus(d) {
    const calendar=d.calendar==="CLOSED"?"休市":d.calendar==="OPEN"?"开市":
        !d.calendar||d.calendar==="MISSING"?"日历缺失":"特殊时段 "+d.calendar;
    const title=d.gate_frozen?"已冻结":!d.enabled?"范围停用":"运行中";
    const warnings=[];
    if(d.gate_frozen) warnings.push("系统处于维护冻结，对账与交付暂停。");
    if(d.enabled && !d.gate_frozen) {
        if(d.scan_age_seconds==null) warnings.push("尚无扫描记录，请核对扫描任务。");
        else if(d.scan_age_seconds>240) warnings.push("扫描已连续两轮失联，请核对扫描任务。");
        else if(d.scan_age_seconds< -5) warnings.push("扫描时间晚于服务器时间，请核对授时。");
        if(calendar==="日历缺失") warnings.push("当天交易日历缺失，请核对配置。");
    }
    if(d.disk_ready===false) warnings.push("报告卷无法读取，或剩余空间、可用文件节点已触发保护。");
    if(!d.backup_point_at || !Number.isInteger(d.backup_age_seconds)) {
        warnings.push("当前实例和版本缺少共同恢复点记录，请核查备份服务。");
    } else if(d.backup_age_seconds<0) {
        warnings.push("共同恢复点晚于服务器时间，请核对授时。");
    } else if(d.backup_age_seconds>900) {
        warnings.push("共同恢复点距今已超过 15 分钟，请核查备份介质和 WAL 归档。");
    }
    return {calendar,title,warnings};
}

// Treat calendar keys as civil dates. The API resolves their approved business time zone.
const dayMillis=86400000;
function civilDay(date) {
    if(typeof date!=="string" || !/^(?!0000)\d{4}-\d{2}-\d{2}$/.test(date)) return NaN;
    const stamp=Date.parse(date+"T00:00:00Z");
    return Number.isFinite(stamp) && isoDay(stamp)===date ? stamp : NaN;
}
function isoDay(stamp) {
    return new Date(stamp).toISOString().slice(0,10);
}
function isDayKind(kind) {
    return typeof kind==="string" && /^(OPEN|CLOSED|(?:[01]\d|2[0-3]):[0-5]\d)$/.test(kind);
}
export function dayName(kind) {
    if(!kind) return "未配置";
    return kind==="OPEN"?"开市":kind==="CLOSED"?"休市":"特殊到达 "+kind;
}
export function readCalendar(source,allowEmpty=false) {
    let data;
    const invalid="请填写以日期为键的 JSON 对象。";
    try {data=JSON.parse(source);} catch {throw Error(invalid);}
    if(!data || typeof data!=="object" || Array.isArray(data)) throw Error(invalid);
    // JSON.parse keeps only the last value. Walk complete string tokens, including
    // escaped keys, before using its result. Nested objects are never a legal value.
    const seen=new Set();
    for(const [,token,colon] of source.matchAll(/("(?:[^"\\]|\\.)*")\s*(:?)/g)) {
        if(!colon) continue;
        const key=JSON.parse(token);
        if(!Number.isFinite(civilDay(key))) throw Error("日期须为有效的 YYYY-MM-DD。");
        if(seen.has(key)) throw Error("重复日期 "+key+"，请保留一项。");
        seen.add(key);
    }
    if(!allowEmpty && !seen.size) throw Error("请至少配置一个交易日历日期。");
    for(const [day,kind] of Object.entries(data)) {
        if(!isDayKind(kind)) throw Error(day+" 仅可填写 OPEN、CLOSED 或到达时间 HH:MM。");
    }
    return data;
}
export function calendarMonth(month) {
    const start=civilDay(month+"-01");
    if(!Number.isFinite(start)) throw Error("请填写有效月份。");
    const end=new Date(start);
    end.setUTCMonth(end.getUTCMonth()+1);
    const count=(end.getTime()-start)/dayMillis;
    return {
        days:Array.from({length:count},(_,i)=>isoDay(start+i*dayMillis)),
        offset:(new Date(start).getUTCDay()+6)%7,
        previous:month==="0001-01"?null:isoDay(start-dayMillis).slice(0,7),
        next:month==="9999-12"?null:isoDay(end.getTime()).slice(0,7)
    };
}
export function calendarRange(calendar,from,to,kind) {
    const start=civilDay(from),end=civilDay(to);
    if(!(start<=end)) throw Error("请检查起止日，结束日期不能早于开始日期。");
    if(kind!==null && !isDayKind(kind)) throw Error("请选择日期状态或填写特殊到达时间。");
    const next={...calendar};
    if(kind===null) {
        for(const day of Object.keys(next)) if(day>=from && day<=to) delete next[day];
    } else {
        // Each serialized entry needs at least 20 bytes. Don't allocate an
        // unbounded date series that cannot pass the gateway's request limit.
        if(((end-start)/dayMillis+1)*20>2**20) throw Error("日历超出门户 1 MiB 请求限制。");
        for(let stamp=start;stamp<=end;stamp+=dayMillis) next[isoDay(stamp)]=kind;
    }
    return Object.fromEntries(Object.keys(next).sort().map(day=>[day,next[day]]));
}
export function changedDays(before={},after={}) {
    return [...new Set([...Object.keys(before),...Object.keys(after)])].sort()
        .filter(day=>before[day]!==after[day]).map(day=>[day,before[day],after[day]]);
}
export function calendarCoverage(calendar,start) {
    let stamp=civilDay(start);
    if(!Number.isFinite(stamp)) return null;
    let through=null,missing=start;
    while(Object.hasOwn(calendar,missing)) {
        through=missing;
        if(through==="9999-12-31") return {through,missing:null};
        stamp+=dayMillis;
        missing=isoDay(stamp);
    }
    return {through,missing};
}
