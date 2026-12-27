# 变更、升级与切换

未经审批只查看 `make doctor`、`ops/install.sh`、`make drill-cutover`、`make drill-restore`。缺前置条件时返回 BLOCKED。不得使用用户默认集群上下文。所有实际操作只针对明确的专用实例，脚本使用固定的 K3s kubeconfig，复核 namespace UID、数据库和卷标识。登记风险、审核人、旧版、目标版本、回退条件、恢复点、窗口和证据位置，合规签署保留在机构体系内。

## 批准文件

受控地把已批准的 JSON 复制为 `/etc/recon/changes/变更号.json`，root 所有、0600。字段如下。

|键|含义|
|---|---|
|change、instance|与文件名相同的变更号和目标实例，限字母数字、减号和下划线，3–64 位|
|operator、reviewer、reason|真实申请人与独立审核人及完整理由，审核人须不同|
|starts、expires|含时区的 ISO 8601 时间，例如 2026-12-18T19:00:00+08:00。按业务截止时间扣除旧版恢复、重跑、复核、签收和余量设置最晚放弃时间|
|from_version、to_version|完整旧版、目标版本。非升级操作填当前版|
|backup、approved|已核对的恢复点编号与布尔批准值|
|actions|按实际范围列出获准动作，选自 freeze、activate、upgrade、rollback、drill、resume、restore、prepare-rebuild、rebuild、rotate、enroll、qualify、review-day、review-outbox、hold-evidence、release-evidence|

由独立审批渠道下发文件。操作系统 root 可更改文件，文件本身不能取代机构的批准记录。技术演练、正式切换、回退应分别授权。关闭窗口后不能继续执行写动作。时间必须带时区，动作和字段不允许重复。除紧急冻结、设立保全、事件复核和隔离还原，脚本还会核对批准备份点属于本机。升级和回退会在冻结、套用清单和切换版本指针前复查批准窗口。只准演练的记录须标记 test_only 为 true，仅限 isolated。

调查保全指令每单只准一项动作。签名范围、作用对象和解除后检查见[证据保全](failures.md#调查期间保全残留目录)。从早于保全开始的备份恢复时，清理前逐单与外部调查登记簿对齐，按新实例重新签发缺失的指令。

### 放行窗口与排队

`activate` 和 `drill` 在取得维护锁后核验最新共同恢复点、备份链及审批文件。放行的绝对截止时间取审批窗口结束和共同恢复点时间加 900 秒中的较早者，按秒向下取整。原盘重启的 `resume` 使用该次恢复审批的截止时间，长停机后仍须核对现存数据与唯一写入者。紧急冻结不受放行截止时间限制。

维护 Job 携带复核状态摘要和上述截止时间。PostgreSQL 在取得行锁后以数据库当前时钟作为写入条件。到期拒绝写入，不能复用已过期的放行 Job。检查数据库 `system_gate` 与 `GATE_open` 审计，确认实际状态，尤其是客户端等待超时、作业状态未知时。保持输出隔离，核对恢复点、所有权、在途任务和版本，再按有效变更重试。若审批过期需另取授权。成功时 `open_before_epoch` 记录写入门限，`reviewed_state` 记录复核摘要。

## V01 与 V02

1. 清点数据库、当前指针、接收对象、发件积压、已创建 Job 和未到期尝试。核实 `ops/check-backup.sh "$ID"`、包签名、容量、镜像 ID 和迁移兼容性。备用包须保持原始内容。首装无回退包时提前核对历史处理流程。
2. 用当前版本脚本执行 `ops/upgrade.sh --apply "$ID" "$NEW_PACKAGE" "$CHANGE"`。应用切回本地旧包用 `ops/rollback.sh --apply "$ID" "/srv/recon/releases/$OLD_VERSION" "$ROLLBACK_CHANGE"`。同一时间只允许运行一个变更。数据库只能向兼容的审核版本前进，回退要求旧包包含现存结构的全部同校验迁移。禁止直接降级、擦盘或删除历史。
3. 脚本按阶段记录 `/var/lib/recon/changes/变更号/` 下的批准副本、任务和发件账。冻结运行开关，挂起定时器并排空 Job、Worker 和发件器，检查未知投递。停止门户和 API，核对导入镜像，依次应用平台、数据库、迁移 Job、应用、门户和代理。成功后保持冻结。使用本版升级或回退时程序会请求一次定时备份单元，排他锁释放后才执行。等待 `systemctl show recon-backup.service -p ActiveState -p Result` 显示 inactive 和 success。核对最新共同点版本、时间与链条，必要时用 `systemctl start recon-backup.service` 补做。换版后的启用要在确认新恢复点后另发变更记录，backup 指向该版本的点。核对真实镜像 ID、配置、调度模板和接收对象清单。不得以回退处理已发出的业务内容。
   历史回填仅在迁移事务中使用 20 分钟单语句时限，迁移进程最多 25 分钟，锁等待仍为 5 秒。Job 生存期最多 30 分钟。安装与升级脚本按同一 Job UID 轮询，最多等待 1830 秒，单次查询 15 秒。升级完成迁移后、启动应用前再核准窗口。正式演练须使用等量历史副本估算时长，预留回退、核对和补跑时间。若窗口不足，不发起变更。脚本超时、查不到任务、任务被替代或失败时，不允许直接开放输出。先在该命名空间查原 Job、迁移版本和摘要，确认数据库是否已经提交。
4. 中断时查看 `stages`、旧版指针、实际 Pod 和迁移记录。核实变更窗口与版本后可按原参数重新执行并核对账目。旧版不兼容、孤立 Job、阶段不明或校验失败则保持冻结，进入 [回退手册](rollback.md)。保留当前和最近两套验证通过的版本及独立备份。

## V06 与 V07

1. `ops/cutover.sh --freeze "$ID" "$CHANGE"` 执行授权冻结与排空。审查变更目录 before、jobs。before 和 after 逐项记录报告、候选、批次、尝试、当前指针、待发、送达与回执的身份、状态和摘要。核对这两份账，未完任务不可无故丢失。若仍有未知回执，先逐接收人核实，不重发。用相同封存输入比对候选。停止第二输出者、隔离旧实例或经原流程维护人证明已停写。确认只有本实例获权后由值班管理员在 root 受控的 `/etc/recon/output-owner` 写入实例 ID。该文件是授权登记，跨主机互斥仍须独立物理隔离。
2. 仅在 `/etc/recon/environment` 为 isolated、全部范围为 TEST 的专用主机执行 `ops/cutover.sh --drill "$ID" "$CHANGE"`，等价入口为 `RECON_DRILL_APPLY=cutover RECON_ISOLATED_INSTANCE="$ID" RECON_DRILL_CHANGE="$CHANGE" make drill-cutover`。按实际变更窗口执行故障注入、回退，再核对两次正式账目和控制结果。试验通过不能代替正式批准。
3. 生产启用前完成 [影子核对](../docs/shadow/baseline.md)。为每个启用的生产范围提供独立证据并设置 RECON_SHADOW_DIR。正式范围从停用转为启用前先冻结。检查期间暂停变更配置与授权。发现 STALE_VERSION 时保持冻结，复核范围版本、审批及全部签署材料，禁止跳过事务复查。禁用旧系统正式输出后，核对归档链、待发与回执，运行 `ops/cutover.sh --activate "$ID" "$CHANGE"`。脚本只在冻结状态核实放行，检查运行版本、证据、挂载和当前账目，随后启动 Worker、dispatch 和定时扫描。检查调度恢复及无重发，至少观察两批。审批时限不足、发现未解释差异、守恒失败、区域越权、备份损坏或双写风险立即中止。
4. 记录变更结果、时间、损失区间、值班和审批人员、遗留风险、回退判断及受控证据。A25、V06 与 V07 分别判定。未签署不能宣布上线。
