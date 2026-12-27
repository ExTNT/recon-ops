import {panels, roleNames, route, link, allowed, text, badge, time, esc, label, columns,
    validCounts, summaryChecks, validCurrencyTotals, currencyTable,
    batchCell, attemptHistory, revisionRows, revisionFields,
    details, archiveDetails, inputProgress, compareTrades, caseHistory, alertHistory, candidateBody, receiptBody, uploadFiles, unackedLabel, filterChoices, dutyStatus,
    calendarMonth, calendarRange, changedDays, readCalendar, dayName, calendarCoverage} from "./model.js";

const $ = id=>document.getElementById(id);
const modal=$("modal"), body=$("body"), notice=$("notice");
let csrf, user, scope, roles=[], zone="Asia/Shanghai", rows=[], active, serial=0;
const caseDrafts=new Map();
const can = action=>allowed(roles,action);
const errors = {
    VERSION_SEALED:"此版已登记，无法追加文件。需更正时请提交完整的新版本。",
    VERSION_CONFLICT:"同名文件内容冲突。已保留证据，请通知值班人员核查冻结状态。",
    DELIVERY_REVIEW_REQUIRED:"有未核清的投递或下载。请先核查传输和签收记录，再处理撤回或替代。",
    DOWNLOAD_REQUIRED:"请先下载报告再签收。",SESSION_REQUIRED:"会话过期，请重新登录。",CSRF_INVALID:"表单已失效，请刷新后重新登录。",
    LOGIN_THROTTLED:"登录次数过多，请稍后重试。",IDENTITY_FAILED:"身份校验失败，请核对账号和密码。",
    UPSTREAM_UNAVAILABLE:"内部服务连接异常。",UPSTREAM_TIMEOUT:"内部服务超时。",PAYLOAD_LIMIT:"数据超过限制。",
    400:"参数错误，请核对输入。",401:"会话已失效。",403:"当前身份无权操作该对象。",
    404:"目标记录不存在。",409:"版本、状态或幂等键冲突，请保留说明并刷新记录。",
    413:"请求大小超过限制。",422:"数据未通过校验。",503:"依赖服务暂不可用。"
};
function blocked(error, container=notice) {
    container.classList.add("bad");
    container.textContent = error.message;
    if(error.unknown && user) {
        const check = document.createElement("button");
        check.textContent="查询请求状态";
        check.onclick=async()=>{
            try {
                const result=await read("requests/"+error.id);
                container.textContent="已查到首次响应，请关闭并刷新列表。";
                container.insertAdjacentHTML("beforeend",details(result,zone));
            } catch {
                container.firstChild.textContent="尚未确认操作结果，请按请求号核查，勿重复提交。请求号 "+error.id;
            }
        };
        container.append(check);
    }
}
function hint(message="") {
    notice.className="";
    notice.textContent=message;
}
function loginPage(message) {
    serial++;
    user=null;
    caseDrafts.clear();
    scope=null;
    rows=[];
    roles=[];
    modal.close();
    body.replaceChildren();
    hint();
    $("workspace").hidden=true;
    $("access").hidden=false;
    $("login-error").textContent=message;
}
async function request(endpoint,{method="GET",data,file,query={},id=crypto.randomUUID()}={}) {
    const writing=method!=="GET";
    const headers={"X-Request-ID":id};
    if(writing) {
        headers["X-CSRF-Token"]=csrf;
        if(endpoint!=="sessions") headers["Idempotency-Key"]=id;
        if(method==="POST") headers["Content-Type"]=file?"application/octet-stream":"application/json";
    }
    const path="gateway/"+endpoint+(Object.keys(query).length?"?"+new URLSearchParams(query):"");
    let response,payload;
    try {
        response=await fetch(path,{method,headers,body:file??(data?JSON.stringify(data):undefined),
            credentials:"same-origin",redirect:"error",cache:"no-store"});
        csrf=response.headers.get("X-CSRF-Token")||csrf;
        const message=await response.text();
        payload=message?JSON.parse(message):{};
    } catch {
        payload=null;
    }
    if(!response?.ok || !payload) {
        const status=response?.status||0;
        const unknown=writing && endpoint!=="sessions" && (!status || status>=500 || status===408 || (response?.ok && !payload));
        const reason=unknown ? "操作结果未知，请先查询请求记录，勿重复提交。" :
            (errors[payload?.code] || errors[status] || payload?.message || "网络异常，请检查入口服务。");
        if(user && (status===401 || payload?.code==="CSRF_INVALID")) {
            loginPage("会话已过期，请重新登录。");
            await request("csrf");
        }
        const code=payload?.code?" ["+payload.code+"]":"";
        throw Object.assign(Error(reason+code+" 请求号 "+(payload?.request_id||id)),{status,id,unknown});
    }
    return payload;
}
async function read(endpoint,query={}) {
    const generation=serial;
    const data=await request(endpoint,{query:{scope_id:scope,...query}});
    if(generation!==serial) throw new DOMException("页面已更新","AbortError");
    return data;
}
function visible(endpoint) {
    return !["cases","audit","config-versions","assignments","receipts"].includes(endpoint) || can(endpoint);
}
const write = (endpoint,data,id)=>request(endpoint,{method:"POST",data:{scope_id:scope,...data},id});
function setScope() {
    scope=$("scope").value;
    roles=user.grants.filter(g=>g.scope_id===scope).map(g=>g.role);
    $("roles").textContent=roles.map(r=>roleNames[r]??r).join(" · ");
}
function enter(identity) {
    user=identity;
    $("login").reset();
    $("access").hidden=true;
    $("workspace").hidden=false;
    $("name").textContent=user.username;
    const scopes=[...new Set((user.grants||[]).map(g=>g.scope_id))].sort();
    $("scope").replaceChildren(...scopes.map(s=>new Option(s,s)));
    if(!scopes.length) {
        blocked(Error("当前账号尚未获授核对范围，请联系管理员。"));
        return;
    }
    setScope();
    // The empty route and the home link represent the same view. Avoid a
    // second navigation that would clear an already rendered dashboard.
    if(!location.hash) history.replaceState(null,"","#home");
    render();
}
async function start() {
    try {
        await request("csrf");
        enter(await request("me"));
    } catch(error) {
        loginPage(error.status===401?"":error.message);
    } finally {
        $("login").querySelector("button").disabled=false;
    }
}
$("login").onsubmit=async event=>{
    event.preventDefault();
    const form=event.target, button=form.querySelector("button");
    const data=Object.fromEntries(new FormData(form));
    form.elements.password.value="";
    $("login-error").textContent="";
    button.disabled=true;
    try {
        await request("csrf");
        enter(await request("sessions",{method:"POST",data}));
    } catch(error) {
        $("login-error").textContent=error.message;
    } finally {
        button.disabled=false;
    }
};
$("logout").onclick=async()=>{
    let message="";
    try { await request("sessions/current",{method:"DELETE"}); }
    catch { message="撤销结果未确认，请关闭浏览器并联系管理员。"; }
    loginPage(message);
    history.replaceState(null,"",location.pathname);
    try { await request("csrf"); } catch { /* login acquires a new nonce */ }
};
$("scope").onchange=()=>{
    setScope();
    if(location.hash==="#home") render();
    else location.hash="home";
};
$("refresh").onclick=()=>render();
window.onhashchange=()=>render();
$("dismiss").onclick=()=>modal.close();
modal.oncancel=event=>{if($("dismiss").disabled) event.preventDefault();};
modal.onclose=()=>{
    if(!modal.open) {
        $("modal-body").replaceChildren();
        $("modal-error").replaceChildren();
    }
};
function open(title,html) {
    $("modal-title").textContent=title;
    $("modal-body").innerHTML=html;
    $("modal-error").replaceChildren();
    if(!modal.open) modal.showModal();
    modal.scrollTop=0;
}
function action(name,caption,index="",cls="") {
    return `<button type="button" class="${cls}" data-op="${name}" data-index="${index}">${caption}</button>`;
}
function controls(endpoint,row,i) {
    const actions=[action("detail","详情",i)];
    const button=(op,title,cls="")=>actions.push(action(op,title,i,cls));
    if(endpoint==="batches") {
        button("attempts","尝试");
        button("compare","版本对比");
        if(row.state==="REVIEW_PENDING" && row.candidate_id && can("approve")) button("candidate","复核候选");
        if(["QUEUED","RUNNING","REVIEW_PENDING"].includes(row.state) && can("cancel")) button("cancel","取消","danger");
    }
    if(endpoint==="alerts") {
        button("alertHistory","经过");
        if(row.state==="OPEN" && can("ack")) button("ack","认领");
        if(row.reviewable && can("review") && user.username!==row.actor) button("resolve","复核恢复");
    }
    if(endpoint==="cases") button("case","处理与历史");
    if(endpoint==="reports") {
        button("compare","版本对比");
        if(can("reportTotals"))button("totals","控制总额");
        if(row.state==="CURRENT" && can("withdraw")) button("withdraw","申请撤回","danger");
    }
    if(endpoint==="assignments" && row.report_state==="CURRENT" && ["AVAILABLE","ACKED","OVERDUE"].includes(row.state) && can("download")) {
        button("totals","控制总额");
        const query=new URLSearchParams({scope_id:scope});
        actions.push(`<a download class="btn" href="gateway/reports/${Number(row.report_id)}/download?${query}">下载报告</a>`);
        if(row.state!=="ACKED") button("receipt","签收");
    }
    if(["withdrawals","replay-requests","config-versions"].includes(endpoint) &&
        row.state==="PENDING" && can("approve")) button("approve","复核");
    return '<div class="actions">'+actions.join("")+'</div>';
}
function table(endpoint,list,withActions=true) {
    if(!list?.length) return '<p class="empty">当前条件下没有记录</p>';
    const batches=endpoint==="batches";
    const keys=columns[endpoint].filter(k=>k==="part_progress"||(batches&&k!=="lease_until")||list.some(row=>row[k]!=null));
    const heading=k=>batches&&k==="attempt_no"?"最近尝试":batches&&k==="current_report_id"?"报告与候选":label(k);
    const head=keys.map(k=>`<th>${esc(heading(k))}</th>`).join("");
    const items=list.map((row,i)=>{
        const cells=keys.map(k=>{
            const v=row[k];
            const cell='<td data-label="'+esc(heading(k))+'">';
            if(batches) return cell+batchCell(row,k,zone)+"</td>";
            if(k==="part_progress") return cell+inputProgress(row)+"</td>";
            if(["state","kind","result","report_state","download_status","forecast_state"].includes(k)) return cell+badge(v,k)+"</td>";
            const display=esc(text(v,k,zone));
            const title=k==="reasons" && Array.isArray(v)?esc(v.join(", ")):display;
            return `${cell}<span class="clip" title="${title}">${display}</span></td>`;
        }).join("");
        return `<tr data-id="${Number(row.id??row.delivery_id)}">${withActions?"<td>"+controls(endpoint,row,i)+"</td>":""}${cells}</tr>`;
    }).join("");
    return `<div class="scroller list${batches?" batch-list":""}" tabindex="0" role="region" aria-label="${esc(panels[active.page]?.[endpoint] || "记录明细")}"><table><thead><tr>${withActions?"<th>操作</th>":""}${head}</tr></thead><tbody>${items}</tbody></table></div>`;
}
function filterBar(endpoint,f) {
    const date=endpoint==="config-versions"?"":`<label>${endpoint==="audit"?"操作日期":"业务日"}<input name="business_date" type="date" value="${esc(f.business_date)}"></label>`;
    const state=["audit","receipts"].includes(endpoint)?"":`<label>状态<select name="state">${filterChoices(endpoint,"state",f.state)}</select></label>`;
    const reason=endpoint==="cases"?`<label>差异原因<select name="reason">${filterChoices(endpoint,"reason",f.reason)}</select></label>`:"";
    return `<form id="filter" class="filters">${date}${state}${reason}
        <button>筛选</button><a class="btn" href="${esc(link(active.page,endpoint))}">清除</a></form>`;
}
function summary(d) {
    const pairs=[
        ["待校验文件","expected","files","deliveries",{state:"EXPECTING"}],
        ["迟到文件","late","files","deliveries",{state:"LATE"}],
        ["临近截止","due","files","deliveries",{state:"DUE"}],
        ["排队与计算","processing","batches","batches",{state:"PROCESSING"}],
        [unackedLabel(roles),"unacked","reports","assignments",{state:"UNACKED"}],
        ["未结差异","open_cases","cases","cases",{state:"UNCLOSED"}]
    ];
    const cards=pairs.map(([title,key,page,view,f])=>
        `<a class="metric ${["late","due","open_cases"].includes(key)&&d[key]>0?"warn":""}"
            ${visible(view)?`href="${esc(link(page,view,f))}"`:'title="当前角色仅可查看统计量"'}>${title}<b>${esc(d[key]??"—")}</b></a>`).join("");
    const {calendar,title,warnings}=dutyStatus(d);
    const info=[
        ["范围模式",({TEST:"测试",SHADOW:"影子",PRODUCTION:"正式"})[d.mode]||"未提供"],["业务日历",calendar],["最近扫描",d.scan_at?time(d.scan_at,zone):"无扫描记录"],
        ["可用空间",d.disk_free_bytes!=null?(Number(d.disk_free_bytes)/1073741824).toFixed(1)+" GiB":"无磁盘数据"],
        ["共同恢复点",d.backup_point_at?time(d.backup_point_at,zone):"暂无记录"],
        ["备份登记",d.backup_at?time(d.backup_at,zone):"暂无记录"]
    ];
    return `${warnings.length?'<div role="status" class="message attention">'+esc(warnings.join(" "))+'</div>':""}
        <div class="tiles">${cards}</div><section class="panel">
        <div class="line"><h2>运行状态 · ${esc(title)}</h2><span class="muted">${esc(zone)} · ${esc(time(d.server_time,zone))}</span></div>
        <dl class="info">${info.map(([name,v])=>`<div><dt>${name}</dt><dd>${esc(v)}</dd></div>`).join("")}</dl></section>`;
}
function recentBatches(items) {
    const rows=items.map(item=>`<a class="recent" data-batch="${esc(item.id)}"
        href="${esc(link("batches","batches",{business_date:item.business_date}))}">
        <strong>${esc(item.business_date)}<span class="muted"> · R${esc(item.revision)}</span></strong>
        <span>${badge(item.report_state||item.state)}</span>
        <span>${esc(item.result?text(item.result,"result"):item.error_code||"—")}</span>
        <small>交付截止 ${esc(time(item.deadline,zone))}</small>
        <span class="go">查看当日批次 ›</span></a>`).join("");
    return `<section class="panel"><div class="line"><h2>最近批次</h2>
        <a href="#batches?view=batches">全部批次 ›</a></div>
        ${rows||"<p>暂无批次，双方文件校验通过后将在此显示对账进度。</p>"}</section>`;
}
async function render(message="") {
    if(!user || !scope) return;
    const seq=++serial;
    modal.close();
    hint(message);
    active=route(location.hash);
    const {page,endpoint,filter}=active;
    rows=[];
    for(const item of document.querySelectorAll("nav a")) {
        item.hidden=!Object.keys(panels[item.dataset.tab]).some(visible);
        if(item.dataset.tab===page) {
            item.setAttribute("aria-current","page");
            $("title").textContent=item.textContent.trim();
        } else item.removeAttribute("aria-current");
    }
    const views=Object.entries(panels[page]).filter(([key])=>visible(key));
    const tabs=views.length===1?"":'<div class="tabs">'+views.map(([view,title])=>
        `<a href="${esc(link(page,view))}" ${view===endpoint?'aria-current="page"':""}>${title}</a>`).join("")+'</div>';
    if(!visible(endpoint)) {
        body.innerHTML=tabs+'<p class="muted">当前账号没有此列表的读取权限。</p>';
        return;
    }
    body.innerHTML=tabs+'<p class="muted">正在查询…</p>';
    try {
        // Each list owns its timezone. A slow dashboard must not block review or receipt.
        const params=endpoint==="dashboard"?{}:{limit:endpoint==="config-versions"?5:50,...filter};
        const data=await read(endpoint,params);
        if(seq!==serial) return;
        zone=data.timezone||"Asia/Shanghai";
        if(endpoint==="dashboard") {
            body.innerHTML=tabs+summary(data)+`<section class="panel">
                <div class="line"><h2>值班操作</h2><div class="actions">
                <a class="btn" href="#home?view=alerts&amp;state=UNCLOSED">未结告警 (${esc(data.open_alerts??"—")})</a>
                <a class="btn" href="#batches?view=batches&amp;state=REVIEW_PENDING">待复核候选 (${esc(data.pending_reviews??"—")})</a>
                ${action("lookup","按请求号查询")}</div></div>
                <p>候选通过独立复核后才会成为正式报告。下载与签收分别记录。</p></section>${recentBatches(data.recent_batches||[])}`;
            return;
        }
        rows=data.items||[];
        const tools=[];
        if(page==="files" && (can("uploadA") || can("uploadB"))) tools.push(action("upload","上传分片与清单","","primary"));
        if((page==="files" || page==="batches") && can("replay")) tools.push(action("replay","补跑与更正","","primary"));
        if(endpoint==="config-versions" && can("config")) tools.push(action("config","新建配置","","primary"),action("grant","变更授权"));
        if(page==="reports" && can("approve")) tools.push('<a class="btn" href="#batches?view=batches&amp;state=REVIEW_PENDING">待复核候选</a>');
        const next=data.next_cursor?`<a class="btn" href="${esc(link(page,endpoint,{...filter,cursor:data.next_cursor}))}">下一页</a>`:"";
        const first=filter.cursor?`<a class="btn" href="${esc(link(page,endpoint,{...filter,cursor:""}))}">回到首页</a>`:"";
        body.innerHTML=tabs+`<section class="panel"><div class="line"><h2>${panels[page][endpoint]}</h2>
            <div class="actions">${tools.join("")}</div></div>${filterBar(endpoint,filter)}
            ${endpoint==="pending-inputs"?'<p class="muted">这里只列待登记的版本。分片数来自上传登记或目录扫描，未校验内容。总数以清单为准，登记后请查看“接收与归档”。</p>':""}
            ${table(endpoint,rows)}<div class="actions"><small>本页 ${rows.length} 条 · ${esc(zone)}</small>${first}${next}</div></section>`;
        $("filter").onsubmit=event=>{
            event.preventDefault();
            const query=Object.fromEntries([...new FormData(event.target)].filter(([,v])=>v));
            location.hash=link(page,endpoint,query);
        };
    } catch(error) {
        if(seq!==serial) return;
        body.innerHTML=tabs;
        blocked(error);
    }
}

function form(title,prefix,content,submit,onSubmit) {
    open(title, prefix+`<form id="operation" method="post">${content}
        <button class="primary" type="submit">${submit}</button></form>`);
    const dialogForm=$("operation");
    const targetScope=scope;
    dialogForm.onsubmit=async event=>{
        event.preventDefault();
        const button=dialogForm.querySelector("button[type=submit]");
        if(button.disabled || scope!==targetScope) return;
        button.disabled=true;
        $("dismiss").disabled=true;
        $("modal-error").replaceChildren();
        delete $("modal-error").dataset.calendar;
        try {
            await onSubmit(Object.fromEntries(new FormData(dialogForm)));
        } catch(error) {
            if(!error.unknown) button.disabled=false;
            if(dialogForm.isConnected) blocked(error,$("modal-error"));
            else blocked(error);
        } finally {
            $("dismiss").disabled=false;
        }
    };
}
function reason(caption="操作说明") {
    return `<label>${caption}<textarea name="reason" rows="3" maxlength="1000" required></textarea></label>`;
}
function posted(result) {
    const record=result.id?"，记录号 "+result.id:"";
    const requestId=result.request_id?"，请求号 "+result.request_id:"";
    return render("操作已登记"+record+requestId+"。");
}
function confirmAction(title,row,path,payload,warning="请核对下列记录，提交后将保留审计记录。") {
    if(payload.version==null) throw Error("记录缺少版本，请刷新列表后重试。");
    const intro=`<div class="message attention">${esc(warning)}</div>${details(row,zone)}`;
    form(title,intro,reason(),"确认"+title,async data=>{
        if(!data.reason.trim()) throw Error("请填写操作说明。");
        await posted(await write(path,{...payload,reason:data.reason.trim()}));
    });
}
function lookup() {
    form("按请求号查询","",'<label>请求号<input name="request" pattern="[A-Za-z0-9\\-]{1,100}" required></label>',"查询",async data=>{
        const result=await read("requests/"+data.request);
        open("已提交结果",details(result,zone));
    });
}
function upload() {
    const sources=["A","B"].filter(s=>can("upload"+s)).map(s=>`<option>${s}</option>`);
    form("上传分片与清单",
        '<p class="muted">可单独上传分片，最后提交 manifest.json。更正文件使用新版本，并在清单中引用旧版本。上传成功后仍需等待扫描校验。</p>',
        `<div class="row"><label>业务日<input type="date" name="business_date" required></label>
            <label>来源<select name="source">${sources.join("")}</select></label>
            <label>来源版本<input type="number" required min="1" max="2147483647" name="source_version"></label></div>
         <label>文件<input multiple required type="file" id="parts" accept=".csv,.json"><small>CSV 每片不超过 256 MiB，清单不超过 1 MiB。</small></label>
         <progress id="progress" value="0" max="1"></progress><div id="uploaded" role="status"></div>`,
        "开始上传",async data=>{
            const selected=uploadFiles($("parts").files);
            const progress=$("progress"),info=$("uploaded");
            const target=scope;
            progress.max=selected.length;
            progress.value=0;
            info.replaceChildren();
            for(const file of selected) {
                if(!progress.isConnected || target!==scope) return;
                const item=document.createElement("p");
                item.textContent=file.name+" 上传中";
                info.append(item);
                const result=await request("uploads",{method:"POST",query:{scope_id:target,...data,name:file.name},file});
                progress.value++;
                item.textContent=file.name+" 已接收 "+(result.id??"");
            }
            if(progress.isConnected) await render("已上传 "+selected.length+" 份文件，请在接收与归档中核对扫描结果。");
        });
}
function paged(target,path,page,format) {
    const element=$(target);
    const cursors=[""];
    const limit=page.next_cursor?page.items.length:25;
    const draw=(data)=>{
        element.innerHTML=format(data.items||[]);
        if(!data.next_cursor&&cursors.length===1) return;
        const bar=document.createElement("div");
        bar.className="detail-pages";
        element.append(bar);
        const move=async forward=>{
            const buttons=bar.querySelectorAll("button");
            buttons.forEach(b=>b.disabled=true);
            try {
                const cursor=forward?data.next_cursor:cursors.at(-2);
                const result=await read(path,{cursor,limit});
                if(!bar.isConnected) return;
                if(forward) cursors.push(cursor); else cursors.pop();
                $("modal-error").replaceChildren();
                draw(result);
                element.scrollIntoView({block:"nearest"});
            } catch(error) {
                if(element.isConnected) blocked(error,$("modal-error"));
            } finally {buttons.forEach(b=>b.disabled=false);}
        };
        const button=(label,forward)=>{
            const b=document.createElement("button");
            b.type="button";
            b.textContent=label;
            b.onclick=()=>move(forward);
            bar.append(b);
        };
        if(cursors.length>1) button("上一页",false);
        bar.append("第 "+cursors.length+" 页");
        if(data.next_cursor) button("下一页",true);
    };
    draw(page);
}
function differenceRows(list) {
    if(!list.length) return '<p class="muted">无差异明细</p>';
    return list.map(row=>`<details><summary>${badge(row.kind,"kind")} ${esc(row.key)}
        · ${esc((row.reasons||[]).join(" / "))}</summary>${compareTrades(row.a,row.b)}</details>`).join("");
}
const controlHint='<p class="muted">按币种最小单位列示，差额为 A 减 B。差额为零时仍可能存在逐笔差异。</p>';
async function reportControls(row) {
    const id=active.endpoint==="assignments"?row.report_id:row.id;
    const path=`reports/${id}/totals`;
    const totals=await read(path,{limit:25});
    open("报告 #"+id+" · 控制总额",
        details({business_date:row.business_date,revision:row.revision,report_state:row.report_state||row.state},zone)+
        (row.summary?summaryChecks(row.summary):"")+controlHint+'<div id="control-list"></div>');
    paged("control-list",path,totals,currencyTable);
}
async function candidate(row) {
    const id=row.candidate_id;
    const data=await read("candidates/"+id);
    const payload=candidateBody(data);
    const diff=data.summary?.result==="DIFF";
    const path=`candidates/${id}/differences`;
    const controlPath=`candidates/${id}/totals`;
    const [differencePage,totals]=await Promise.all([diff?read(path,{limit:25}):null,read(controlPath,{limit:25})]);
    const warning=diff?'<div class="message attention">本报告有未平差异。批准后差异单继续跟踪，原报告将被替代。</div>':"";
    const check=diff?'<label class="check"><input type="checkbox" name="known">已核对并接受报告中的已知差异</label>':"";
    const safe=validCounts(data.summary)&&validCurrencyTotals(totals.items)&&(!diff||differencePage?.items?.length>0);
    const choices=`<label>复核决定<select name="decision"><option value="reject">退回</option>
        ${safe?'<option value="approve">批准发布</option>':""}</select></label>`;
    form("复核候选 · 修订 "+row.revision,
        warning+details({business_date:data.business_date,candidate_id:id,result:data.summary?.result,...payload},zone)+summaryChecks(data.summary)+
        '<h3>分币种控制总额</h3>'+controlHint+'<div id="control-list"></div>'+
        (diff?'<h3>差异明细</h3><div id="review-lines"></div>':""),
        choices+check+reason("复核意见"),"提交复核",async data=>{
            if(data.decision==="approve" && (!safe || (diff && !data.known))) throw Error("请先核对守恒结果和已知差异。");
            await posted(await write(`candidates/${id}/${data.decision}`,{...payload,reason:data.reason}));
        });
    paged("control-list",controlPath,totals,currencyTable);
    if(diff) paged("review-lines",path,differencePage,differenceRows);
}
function replay() {
    form("补跑与更正",'<p class="muted">先预览影响范围，提交申请后需由另一人复核。</p>',
        `<label>业务日<input name="business_date" type="date" value="${esc(active.filter.business_date)}" required></label>
        <label>模式<select name="mode"><option value="RETRY">原快照重试</option>
        <option value="CORRECTION">新修订更正</option></select></label>`,
        "预览影响",async data=>{
            const preview=await write("replay-previews",data);
            if(!preview.id || !preview.snapshot_id) throw Error("缺少预览或快照编号。");
            const payload={...data,preview_id:preview.id,snapshot_id:preview.snapshot_id,
                expected_current_report_id:preview.expected_current_report_id??0};
            form("核对影响范围",details(preview,zone),reason("申请原因"),"提交补跑申请",async values=>{
                await posted(await write("replay-requests",{...payload,reason:values.reason}));
            });
        });
}
async function caseView(row) {
    const path=`cases/${row.id}/events`;
    const draftKey=scope+"/"+row.id;
    const history=await read(path);
    const ctx={id:row.id,key:row.key,reasons:row.reasons,assignee:row.assignee,state:row.state,version:row.version};
    const prefix=details(ctx,zone)+compareTrades(row.a,row.b)+
        '<h3>处理历史</h3><div id="history"></div>';
    const ops=[];
    if(can("assign") && ["OPEN","REOPENED","ASSIGNED"].includes(row.state)) ops.push(["ASSIGN","分派"]);
    if(can("submit") && row.state==="ASSIGNED" && row.assignee===user.username) ops.push(["SUBMIT","提交复核"]);
    if(can("review") && ["SUBMITTED","DISAPPEARED"].includes(row.state)) {
        ops.push(["CLOSE","确认关闭"],["RETURN","退回"]);
    }
    if(can("review") && row.state==="CLOSED") ops.push(["REOPEN","重开"]);
    if(can("comment")) ops.push(["COMMENT","补充证据"]);
    const showHistory=()=>paged("history",path,history,items=>caseHistory(items,zone));
    if(!ops.length) {
        open("差异详情",prefix);
        return showHistory();
    }
    const choices=ops.map(([k,v])=>`<option value="${k}">${v}</option>`).join("");
    form("差异处理",prefix,
        `<label>处理动作<select name="action">${choices}</select></label>
        <label id="assignee">责任人账号<input name="assignee" maxlength="128"></label>${reason("处理说明或证据索引")}`,
        "提交处理",async values=>{
            if(values.action!=="ASSIGN") delete values.assignee;
            const result=await write(path,{...values,version:row.version});
            caseDrafts.delete(draftKey);
            await posted(result);
        });
    const note=$("operation").elements.reason;
    note.value=caseDrafts.get(draftKey)||"";
    note.oninput=()=>{
        if(!note.value) caseDrafts.delete(draftKey);
        else caseDrafts.set(draftKey,note.value);
    };
    showHistory();
    const select=$("operation").elements.action;
    select.onchange=()=>{
        const assign=select.value==="ASSIGN";
        $("assignee").hidden=!assign;
        $("operation").elements.assignee.required=assign;
    };
    select.onchange();
}
function receipt(row) {
    form("签收报告",details(row,zone),
        '<label class="check"><input type="checkbox" required>已下载并核对上述业务日和报告版本</label>',
        "确认签收",async()=>posted(await write("receipts",receiptBody(row))));
}
async function compare(row,endpoint) {
    const type=endpoint==="batches"?"批次":"报告";
    const load=cursor=>read(endpoint,{business_date:row.business_date,limit:25,cursor});
    const initial=await load("");
    const selected=initial.items.find(r=>r.id===row.id)||
        (endpoint==="batches"?await read("batches/"+row.id):row);
    const cursors=[""];
    open(type+"版本对比 · "+selected.business_date,
        `<p class="muted">所选${type} #${esc(selected.id)} · R${esc(selected.revision)}。只比较同一业务日的${type}。</p>
        <div id="version-page"></div>`);
    const target=$("version-page");
    function draw(page){
        const available=revisionRows(selected,page.items);
        const options=available.map((v,i)=>`<option value="${i}">R${esc(v.revision)} · ${type} #${esc(v.id)}</option>`).join("");
        target.innerHTML=`<div class="line">${options?'<label>对比版本<select id="compare">'+options+'</select></label>':""}
            <div class="actions">
            ${cursors.length>1?'<button id="newer" type="button">上一页</button>':""}
            ${page.next_cursor?'<button id="older" type="button">下一页</button>':""}
            </div></div><div id="differences"></div>`;
        const move=async forward=>{
            const buttons=target.querySelectorAll("button");
            buttons.forEach(button=>button.disabled=true);
            try{
                const cursor=forward?page.next_cursor:cursors[cursors.length-2];
                const data=await load(cursor);
                if(!target.isConnected) return;
                if(forward) cursors.push(cursor); else cursors.pop();
                $("modal-error").replaceChildren();
                draw(data);
            }catch(error){
                if(target.isConnected) blocked(error,$("modal-error"));
            }finally{ buttons.forEach(button=>button.disabled=false); }
        };
        if($("newer")) $("newer").onclick=()=>move(false);
        if($("older")) $("older").onclick=()=>move(true);
        const selector=$("compare");
        if(!selector){
            $("differences").textContent=cursors.length>1?"本页无其他可比版本，请查看上一页。":"同一业务日尚无其他可比版本。";
            return;
        }
        selector.onchange=()=>{
            const other=available[Number(selector.value)];
            $("differences").innerHTML=compareFields(revisionFields(endpoint,selected),revisionFields(endpoint,other),
                "所选 R"+esc(selected.revision),"对比 R"+esc(other.revision));
        };
        selector.onchange();
    }
    draw(initial);
}
function compareFields(a,b,first,second) {
    const keys=[...new Set([...Object.keys(a||{}),...Object.keys(b||{})])];
    return `<div class="scroller"><table><thead><tr><th>字段</th><th>${first}</th><th>${second}</th></tr></thead><tbody>`+
        keys.map(key=>{
            const old=text(a?.[key],key,zone),next=text(b?.[key],key,zone);
        return `<tr data-field="${esc(key)}" ${old===next?"":'class="changed"'}><td>${esc(label(key))}</td>
                <td><pre>${esc(old)}</pre></td><td><pre>${esc(next)}</pre></td></tr>`;
        }).join("")+"</tbody></table></div>";
}
async function approvedConfig() {
    let cursor="";
    do {
        const data=await read("config-versions",{state:"APPROVED",limit:5,cursor});
        const row=data.items?.find(r=>r.config && r.state==="APPROVED");
        if(row) return row.config;
        if(data.next_cursor===cursor) break;
        cursor=data.next_cursor;
    } while(cursor);
    return {};
}
function calendarChanges(container,before,after,start,review=false) {
    const cover=calendarCoverage(after,start);
    let coverage="";
    if(cover) {
        const through=cover.through?"从启用日起连续覆盖至 "+cover.through:"启用日缺少配置";
        const gap=cover.missing?"，首个未配置日为 "+cover.missing:"";
        coverage=`<p class="caption calendar-coverage">${esc(through+gap)}。</p>`;
    }
    const changes=changedDays(before,after);
    const count=Object.keys(after).length;
    container.innerHTML=`${coverage}<details class="date-diff" ${review && changes.length?"open":""}>
        <summary>申请日历共 ${count} 日 · ${changes.length?changes.length+" 日有变更":"无日期变更"}</summary>
        <div class="scroller" ${changes.length?"":"hidden"}><table>
        <thead><tr><th>业务日</th><th>当前</th><th>申请</th></tr></thead>
        <tbody></tbody></table><button type="button">继续查看</button></div></details>`;
    const list=container.querySelector("tbody"),more=container.querySelector("button");
    let position=0;
    more.onclick=()=>{
        const part=changes.slice(position,position+60);
        list.insertAdjacentHTML("beforeend",part.map(([day,old,next])=>
            `<tr><td>${esc(day)}</td><td>${esc(dayName(old))}</td>
                <td><strong class="${next?"":"danger"}">${esc(dayName(next))}</strong></td></tr>`).join(""));
        position+=part.length;
        more.hidden=position===changes.length;
        more.textContent=`继续查看 · 已显示 ${position} / ${changes.length} 日`;
    };
    if(review) more.onclick();
    else container.querySelector("details").ontoggle=event=>{
        if(event.target.open && !position) more.onclick();
    };
}
function calendarFields(calendar) {
    return `<section class="calendar" aria-labelledby="calendar-title">
        <div class="line"><h3 id="calendar-title">交易日历</h3>
            <div class="actions"><button type="button" id="month-back" aria-label="上月">‹</button>
            <input id="month" type="month" aria-label="显示月份" min="0001-01" max="9999-12">
            <button type="button" id="month-next" aria-label="下月">›</button></div></div>
        <div id="calendar-days" class="month-grid" role="group" aria-label="选择业务日"></div>
        <small id="month-stats"></small>
        <div class="row">
            <label>起始日<input type="date" id="calendar-from" min="0001-01-01" max="9999-12-31"></label>
            <label>结束日<input type="date" id="calendar-to" min="0001-01-01" max="9999-12-31"></label>
        </div>
        <div class="actions">
            <select id="day-kind" aria-label="日期状态">
                <option value="">选择状态</option><option value="OPEN">开市</option>
                <option value="CLOSED">休市</option><option value="SPECIAL">特殊到达</option>
                <option value="REMOVE">清除配置</option></select>
            <input type="time" aria-label="特殊到达时间" id="special-time" hidden disabled>
            <button type="button" id="calendar-apply">应用到草稿</button>
            <button type="button" id="calendar-reset" hidden>取消选择</button>
        </div>
        <small>点击日期可选单日，修改起止日可批量设置。日期区间包含首尾和周末，未配置的日期将中断扫描水位推进。</small>
        <div id="calendar-error" role="alert"></div>
        <div id="calendar-result" class="caption" role="status"></div>
        <div id="calendar-diff"></div>
        <details id="calendar-raw"><summary>批量编辑 JSON</summary>
            <label>按日期填写 OPEN、CLOSED 或特殊到达时间 HH:MM
            <textarea class="mono" name="calendar" spellcheck="false" rows="6">${esc(JSON.stringify(calendar,null,2))}</textarea></label>
        </details></section>`;
}
function editCalendar(current) {
    const calendar=current.calendar??{};
    const editor=$("operation").elements,raw=editor.calendar,month=$("month"),grid=$("calendar-days");
    const from=$("calendar-from"),to=$("calendar-to"),kind=$("day-kind"),special=$("special-time");
    const error=$("calendar-error"),status=$("calendar-result");
    const today=time(new Date(),current.timezone||zone).slice(0,10);
    const dates=Object.keys(calendar).sort();
    const first=dates.find(day=>day>=today) || dates.at(-1) || editor.start.value || today;
    let data=calendar;
    function show(target) {
        const view=calendarMonth(target);
        month.value=target;
        $("month-back").disabled=!view.previous;
        $("month-next").disabled=!view.next;
        const selected=view.days.filter(day=>from.value<=day && day<=to.value && from.value);
        const focus=selected[0] || (view.days.includes(today)?today:view.days[0]);
        grid.innerHTML=Array.from("一二三四五六日",day=>`<span>${day}</span>`).join("")+
            '<span aria-hidden="true"></span>'.repeat(view.offset)+view.days.map(day=>{
                const state=data[day],name=dayName(state);
                const style=!state?"unknown":state==="OPEN"?"opened":state==="CLOSED"?"closed":"special";
                return `<button type="button" data-day="${day}" class="${style}" aria-label="${day} ${esc(name)}"
                    aria-pressed="${selected.includes(day)}" tabindex="${day===focus?0:-1}">
                    ${Number(day.slice(-2))}<span>${esc(style==="special"?state:name)}</span></button>`;
            }).join("");
        const counts={opened:0,closed:0,special:0,missing:0};
        for(const day of view.days) {
            const value=data[day];
            counts[!value?"missing":value==="CLOSED"?"closed":value==="OPEN"?"opened":"special"]++;
        }
        $("month-stats").textContent=`本月开市 ${counts.opened} · 休市 ${counts.closed} · 特殊到达 ${counts.special} · 未配置 ${counts.missing}`;
    }
    function refresh(target) {
        error.textContent="";
        if($("modal-error").dataset.calendar) {
            $("modal-error").replaceChildren();
            delete $("modal-error").dataset.calendar;
        }
        try {
            data=readCalendar(raw.value,true);
        } catch(e) {
            error.textContent=e.message;
            data={};
            grid.replaceChildren();
            $("month-stats").textContent="请修正 JSON 后查看月历。";
            $("calendar-diff").replaceChildren();
            return;
        }
        show(target||month.value||first.slice(0,7));
        calendarChanges($("calendar-diff"),calendar,data,editor.start.value);
    }
    function choose(day) {
        from.value=to.value=day;
        show(day.slice(0,7));
        grid.querySelector('[tabindex="0"]').focus({preventScroll:true});
    }
    function kindChanged() {
        special.hidden=special.disabled=kind.value!=="SPECIAL";
        $("calendar-reset").hidden=!kind.value;
        status.textContent="";
    }
    function resetSelection() {
        kind.value=special.value="";
        kindChanged();
    }
    function move(key) {
        const dest=calendarMonth(month.value||first.slice(0,7))[key];
        if(dest) refresh(dest);
    }
    $("month-back").onclick=()=>move("previous");
    $("month-next").onclick=()=>move("next");
    month.onchange=()=>{ if(month.value && month.validity.valid) refresh(); };
    editor.start.onchange=()=>{
        refresh(!from.value && editor.start.value && editor.start.validity.valid?editor.start.value.slice(0,7):"");
    };
    grid.onclick=event=>{
        const day=event.target.closest("[data-day]")?.dataset.day;
        if(day) choose(day);
    };
    grid.onkeydown=event=>{
        const move={ArrowLeft:-1,ArrowRight:1,ArrowUp:-7,ArrowDown:7};
        if(!Object.hasOwn(move,event.key) || !event.target.dataset.day) return;
        event.preventDefault();
        const stamp=new Date(event.target.dataset.day+"T00:00:00Z");
        stamp.setUTCDate(stamp.getUTCDate()+move[event.key]);
        if(stamp.getUTCFullYear()>0 && stamp.getUTCFullYear()<=9999) choose(stamp.toISOString().slice(0,10));
    };
    from.onchange=()=>{
        if(!from.value || !from.validity.valid) return;
        if(!to.value || from.value>to.value) to.value=from.value;
        refresh(from.value.slice(0,7));
    };
    to.onchange=()=>refresh();
    kind.onchange=kindChanged;
    $("calendar-reset").onclick=()=>{resetSelection();refresh();};
    $("calendar-apply").onclick=()=>{
        try {
            const value=kind.value==="SPECIAL"?special.value:kind.value==="REMOVE"?null:kind.value;
            const next=calendarRange(readCalendar(raw.value,true),from.value,to.value,value);
            raw.value=JSON.stringify(next,null,2);
            resetSelection();
            refresh(from.value.slice(0,7));
            const span=from.value===to.value?from.value:from.value+" 至 "+to.value;
            status.textContent=span+" 已设为"+dayName(value)+"，尚未提交。";
        } catch(e) {
            status.textContent="";
            error.textContent=e.message;
        }
    };
    raw.oninput=()=>{status.textContent="";refresh();};
    refresh();
}
async function config() {
    const current=await approvedConfig();
    const input=(key,type="text",value=current[key])=>`<label>${label(key)}
        <input name="${key}" type="${type}" value="${esc(value)}" required maxlength="120" ${type==="date"?'min="0001-01-01" max="9999-12-31"':""}></label>`;
    form("新建配置草稿",'<p class="muted">从已批准配置复制。修改后需独立复核，现有快照保留原有日历和规则。</p>',
        `<div class="row">${input("start","date")}${input("timezone","text",current.timezone||"Asia/Shanghai")}</div>
        <div class="row">${input("arrival","time")}${input("deadline","time")}</div>
        <div class="row">${input("owner")}${input("mapping","text",current.mapping||"trade-csv/v1")}</div>
        <label>留存天数<input type="number" min="1" max="100000" name="retention_days" required value="${esc(current.retention_days||"")}"></label>
        ${calendarFields(current.calendar??{})}
        ${current.confirmed?'<p class="message attention">当前配置已确认。如不勾选下方确认项，批准草稿后正式范围将停用。</p>':""}
        <label class="check"><input type="checkbox" name="confirmed">接入双方已确认业务口径和截止时间</label>${reason("变更原因")}`,
        "提交配置草稿",async data=>{
            const {reason,...config}=data;
            config.confirmed=Boolean(config.confirmed);
            config.retention_days=Number(config.retention_days);
            try {
                if($("day-kind").value) throw Error("日期状态尚未应用，请先应用到草稿或取消选择。");
                config.calendar=readCalendar(config.calendar);
            } catch(e) {
                $("modal-error").dataset.calendar="true";
                if(!$("day-kind").value) $("calendar-raw").open=true;
                throw e;
            }
            await posted(await write("config-versions",{config,reason}));
        });
    editCalendar(current);
}
function grant() {
    const options=Object.entries(roleNames).map(([k,v])=>`<option value="${k}">${v}</option>`).join("");
    form("变更范围授权","",
        `<label>已有账号<input name="username" maxlength="128" required></label>
        <label>角色<select name="role">${options}</select></label>
        <label>授权动作<select name="enabled"><option value="true">授予</option><option value="false">撤销</option></select></label>
        ${reason("变更原因")}`,"提交授权申请",async data=>{
            const {reason,...grant}=data;
            grant.enabled=grant.enabled==="true";
            await posted(await write("config-versions",{grant,reason}));
        });
}
async function approve(row) {
    const endpoint=active.endpoint;
    const path=`${endpoint}/${row.id}/approve`;
    if(endpoint==="config-versions" && row.config) {
        const {calendar:before,...current}=await approvedConfig();
        const {calendar:after,...proposed}=row.config;
        const warning=current.confirmed && !proposed.confirmed?
            '<p class="message attention">申请取消口径确认，批准后正式范围将停用。</p>':"";
        form("独立复核配置",details({id:row.id,actor:row.actor,version:row.version,reason:row.reason},zone)+warning+
            compareFields(current,proposed,"当前配置","申请配置")+'<section id="review-calendar"></section>',
            reason("复核理由"),"批准并生效",
            async values=>posted(await write(path,{version:row.version,reason:values.reason})));
        calendarChanges($("review-calendar"),before,after,proposed.start,true);
    } else {
        confirmAction("批准申请",row,path,{version:row.version},"请确认申请人的权限和变更范围。系统禁止自审。");
    }
}
async function operate(name,row) {
    const version={version:row?.version};
    switch(name) {
    case "lookup":return lookup();
    case "upload":return upload();
    case "replay":return replay();
    case "grant":return grant();
    case "config":return config();
    case "case":return caseView(row);
    case "receipt":return receipt(row);
    case "candidate":return candidate(row);
    case "totals":return reportControls(row);
    case "compare":return compare(row,active.endpoint);
    case "approve":return approve(row);
    case "detail": {
        const data=["files","batches"].includes(active.endpoint)?await read(active.endpoint+"/"+row.id):row;
        if(active.endpoint==="files")return open("接收与归档 · 详情",archiveDetails(data,zone));
        return open(panels[active.page][active.endpoint]+" · 详情",details(data,zone));
    }
    case "attempts": {
        const path=`batches/${row.id}/attempts`;
        const [current,data]=await Promise.all([read("batches/"+row.id),read(path)]);
        if(current.attempt_id!==(data.items[0]?.id??null)||current.attempt_state!==(data.items[0]?.state??null))
            throw Error("查询期间尝试状态已变化，请重新查看。");
        const summary={business_date:current.business_date,revision:current.revision,snapshot_at:current.snapshot_at,
            scheduled_at:current.created_at,first_wait_ms:current.first_wait_ms,deadline:current.deadline};
        if(current.state==="QUEUED"&&current.attempt_no) summary.next_attempt_at=current.available_at;
        open("批次 "+row.id+" · 尝试时间线",details(summary,zone)+
            '<p class="muted">按领取顺序倒排。等待含退避，差异笔数只统计已写入的差异。历史租约截止仅供核查。</p><div id="attempts"></div>');
        return paged("attempts",path,data,items=>attemptHistory(items,zone));
    }
    case "alertHistory": {
        const path=`alerts/${row.id}/events`;
        const data=await read(path);
        open("告警 #"+row.id+" · 经过",details({business_date:row.business_date,code:row.code,
            object_key:row.object_key,last_seen:row.last_seen},zone)+'<div id="alert-events"></div>');
        return paged("alert-events",path,data,items=>alertHistory(items,zone));
    }
    case "ack":return confirmAction("认领告警",row,`alerts/${row.id}/ack`,version,
        "认领后请跟进处置。恢复前，告警仍在未结队列并会再次提醒。");
    case "resolve":return confirmAction("复核恢复",row,`alerts/${row.id}/resolve`,version,
        "请独立核实故障已消除，填写处置依据和受控工单号。此操作会关闭本次告警，冻结、发布和签收状态保持不变。");
    case "cancel":return confirmAction("取消批次",row,`batches/${row.id}/cancel`,version,
        "确认取消执行资格。已发布的报告须另行申请撤回。");
    case "withdraw":return confirmAction("申请撤回",row,`reports/${row.id}/withdrawals`,version,
        "批准撤回后将停止新下载，请逐一核查已领取与已签收对象。");
    }
}
body.onclick=async event=>{
    const button=event.target.closest("button[data-op]");
    if(!button || button.disabled) return;
    button.disabled=true;
    try { await operate(button.dataset.op,rows[button.dataset.index]); }
    catch(error) { if(user && error.name!=="AbortError") blocked(error); }
    finally { button.disabled=false; }
};
start();
