# 回退决策

|发现时点|处置|核对证据|
|---|---|---|
|迁移或候选生成前|停止变更，保留运行开关冻结，确认原数据库结构和兼容包，按 change.md 执行 V02。|迁移校验和、镜像和有效指针|
|已生成候选、未发布|撤销旧候选审批资格，禁止旧摘要覆盖新修订。恢复上一验证版本并重新预检。|候选摘要、校验原因、版本与操作历史|
|已发布、未下载|停发并冻结，按审批流程申请撤回。保留旧版及 outbox，确认接收对象。|原报告、审批、冻结和更正链|
|已下载、回执未知或已签收|按接收人和报告逐项核实，独立通知并走授权更正流程。不能用回退软件版本抵消原签收。|下载事件、回执、人工核实与新版本|
|数据库、归档或备份不兼容|隔离恢复，查增量和缺口，维护冻结。不得覆盖原库或删除审计。|最近共同点、只读核对、DBA 与复核人意见|

首次上线没有旧包时，恢复获确认的原核对流程，由唯一输出者登记确认。切回前对比报告及接收人账目，核对停止时间内新到件和未闭环业务日。网络响应丢失时先按请求号或业务键查首次结果。只有独立复核、恢复链和切换窗口均有效时才能重新放行。

## 账号模式与差异统计迁移

迁移前在隔离恢复副本盘点原有账号。现存角色必须只属于一种模式。没有角色的账号须有同一模式的已批准历史授权。下面的只读查询只输出无法确定模式的账号数。结果非零时，在受控范围核查原审计、权限与人员记录，解决归属问题后重新演练。

```sql
WITH modes AS (
  SELECT p.username,
         count(DISTINCT cur.mode) active_modes,
         count(DISTINCT prev.mode) historical_modes
  FROM principal p
  LEFT JOIN role_grant g ON g.username=p.username
  LEFT JOIN scope cur ON cur.id=g.scope_id
  LEFT JOIN config_version c ON c.state='APPROVED'
       AND c.grant_change->>'username'=p.username
  LEFT JOIN scope prev ON prev.id=c.scope_id
  GROUP BY p.username
)
SELECT count(*) FROM modes
WHERE active_modes>1 OR (active_modes=0 AND historical_modes<>1);
```

直接回退包必须识别当前库的完整迁移序列及摘要。013 固定账号运行模式。014 为历史差异回填发布及关闭数量，物理表新增 3 个字段，并增加恢复核验视图。仅支持 012 或 013 的程序不能接管 014 数据库。切换前须另存旧包与升级前共同点。若无法直接回退，保持冻结，按[恢复手册](recovery.md)另建旧版副本进行核查，逐项处理升级后的业务增量和接收方已知结果。严禁删除 provision_mode、降级迁移号或跳过启动检查。


先在隔离副本实测升级和回退。014 回填会扫描历史差异，执行前核对数据量、可用空间及变更窗口。升级后以 `deploy/backup/relationships.sql` 比对明细和计数，预期只返回 `t`。如果迁移事务超时，核查变更日志、迁移表和服务状态，保持冻结。迁移是否已提交以库中版本与摘要为准。未确认状态前不得修改序号、计数或强制打开写入。
