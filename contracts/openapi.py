"""Generate OpenAPI 3.1 and the operation allowlist consumed by the server."""
from pathlib import Path
import json
schema={"openapi":"3.1.0","info":{"title":"日终核对内网 API","version":"1.0.0"},"paths":{},
 "components":{"securitySchemes":{"bearer":{"type":"http","scheme":"bearer"}}},"security":[{"bearer":[]}]}
ops={}
def route(method,path,role="",fields="",state="按授权范围读取"):
 path="/v1/"+path
 params=[]
 def param(name,kind="query",required=True):
  params.append(dict(name=name,**{"in":kind},required=required,schema={"type":"string"}))
 if "{id}" in path:param("id","path")
 if method=="GET" and path!="/v1/me" or path=="/v1/uploads":param("scope_id")
 paged=method=="GET" and (("{" not in path and not path.endswith(("/me","/dashboard"))) or path.endswith(("/attempts","/differences","/events")))
 if paged:
  for p in "limit cursor state business_date reason".split():param(p,required=False)
 op=dict(parameters=params,description=state,**{"x-roles":role,"x-fields":fields})
 if path=="/v1/sessions":op["security"]=[]
 if method=="POST":
  if path!="/v1/sessions":
   param("Idempotency-Key","header")
   op["description"]+="。按主体、范围、操作及键重放首次响应。异体冲突返回 409，写入与审计同事务。"
  if path=="/v1/uploads":
   for k in "name business_date source source_version".split():param(k)
   content={"application/octet-stream":{"schema":{"type":"string","format":"binary"}}}
  else:
   props={k:{"type":"object" if k in ("grant","config") else "integer" if k in ("version","preview_id","snapshot_id","delivery_id","report_id","expected_current_report_id") else "string"} for k in fields.split()}
   content={"application/json":{"schema":{"type":"object","additionalProperties":False,"properties":props,"required":[k for k in props if k not in ("grant","config","assignee")]}}}
  op["requestBody"]={"required":True,"content":content}
 status="202" if path=="/v1/replay-requests" and method=="POST" else "200"
 response={"type":"object"}
 if paged:
  response.update(required=["items","next_cursor","timezone"],properties={
   "items":{"type":"array","items":{"type":"object"}},"next_cursor":{"type":"string"},"timezone":{"type":"string"}})
 content={"application/json":{"schema":response}}
 if path.endswith("/download"):content={"application/zip":{"schema":{"type":"string","format":"binary"}}}
 op["responses"]={status:{"description":"成功","content":content}}
 for code,msg in zip("400 401 403 404 409 413 422 503".split(),"参数 会话 授权 不存在 版本或状态 超限 数据无效 依赖不可用".split()):
  op["responses"][code]={"description":msg+"。包含 request_id、code、message、retryable"}
 schema["paths"].setdefault(path,{})[method.lower()]=op
 ops[method+" "+path]={"roles":role,"fields":fields}
route("POST","sessions","","username password","校验口令及登录限速，签发短期会话")
route("GET","me")
route("DELETE","sessions/current",state="撤销当前会话并留痕")
for p in "deliveries files files/{id} batches batches/{id} batches/{id}/attempts reports dashboard alerts replay-requests withdrawals".split():route("GET",p)
for p,r in [("config-versions","ADMIN,REVIEWER,AUDITOR"),("audit","ADMIN,AUDITOR"),("cases","HANDLER,REVIEWER,AUDITOR"),("cases/{id}/events","HANDLER,REVIEWER,AUDITOR"),("candidates/{id}","REVIEWER"),("assignments","RECIPIENT"),("receipts","RECIPIENT"),("reports/{id}/download","RECIPIENT"),("requests/{id}","")]:route("GET",p,r)
route("GET","candidates/{id}/differences","REVIEWER")
route("POST","uploads","SOURCE_A,SOURCE_B","","匹配来源角色，清单最后上传")
for p,r,f,s in [
 ("config-versions","ADMIN","config grant reason","配置或授权二选一"),
 ("cases/{id}/events","HANDLER,REVIEWER","action assignee version reason","符合差异单前态，复核须独立"),
 ("receipts","RECIPIENT","delivery_id report_id","本人已下载且投递仍有效"),
 ("replay-previews","OPS","business_date mode","存在原快照或合法新输入"),
 ("replay-requests","OPS","business_date mode snapshot_id preview_id expected_current_report_id reason","预览仍在有效期且版本相符")]:
 route("POST",p,r,"scope_id "+f,s)
for p in ("config-versions/{id}/approve","replay-requests/{id}/approve","withdrawals/{id}/approve","reports/{id}/withdrawals","batches/{id}/cancel","alerts/{id}/ack","candidates/{id}/approve","candidates/{id}/reject"):
 route("POST",p,"REVIEWER" if p.endswith(("approve","reject")) else "OPS","scope_id version reason"+(" snapshot_id digest expected_current_report_id" if p.startswith("candidates") else ""),"绑定对象版本。审批要求待复核且独立，取消仅限未发布，撤回仅限当前版")
for p in ("/healthz","/readyz","/version","/metrics"):
 schema["paths"][p]={"get":{"security":[],"responses":{"200":{"description":"内部探针"},"503":{"description":"依赖故障"}}}}
for n,o in [("openapi.yaml",schema),("operations.json",ops)]:
 Path(__file__).with_name(n).write_text(json.dumps(o,ensure_ascii=False,indent=2)+"\n")
