# 故障核对卡

在专用测试实例使用 `make test-fault`。实际停止进程、限制卷、重启或断电需要独立环境和批准。不得在正式构建加入故障开关。每次记录 UTC 时间、范围、业务日、修订、批次、尝试、触发位置、变更号、恢复前后状态和第二次执行结果。业务细节仅留在受控证据区。

|异常|查证|恢复判定|
|---|---|---|
|归档落盘后登记前中断|检查原件 manifest、分片摘要、archive_key 与 input_manifest。|恢复扫描，按摘要登记或隔离。同身份仅一份有效记录。|
|半文件、同版冲突或损坏|比对来源身份、版本和缺片，核查隔离原因与当日冻结。|更正需新版本、明确被更正版本。保留原件及旧指针。|
|排序中断、临盘不足、差异分段后退出|查容量、inode、attempt 和 stage_diff。核实旧制品可查，失败尝试不可下载。|恢复余量后让新尝试接管，原尝试与新内容隔离。|
|V03 过期 Worker 恢复|核对 lease_until、fence_token、attempt_no 和批次状态。|旧尝试不能自续、累加进度、封存或发布。仅一份有效结果。|
|审批提交前中断|查控制行、候选、报告、审计和 outbox。|未提交时旧版仍有效，无半份投递。提交后断线同键重放仅有首次结果。|
|领取或回执丢响应|按对象核实 delivery、receipt 和下载事件。|同一接收人同一版本仅一份有效签收。下载不算签收。|
|更正与签收竞争|检查当前指针、旧报告和冻结状态。|已完成的旧签收保存。旧链接不能绕过冻结。|
|部分迁移失败或新版本不可读|核对数据库迁移历史、校验和、阶段记录和 Job。|冻结业务，核实事务回滚后重新迁移，禁止修改已落库 SQL。|

表外异常按影响先保护当前报告、原件、回执和审计。不要手改数据库状态、批量重放发件或清空临盘。按 [告警手册](alerts.md) 升级通知责任人。

## 验证卷空间保护

使用专用 Linux 开发机的普通用户运行 `make test-space`，或在 `make test-fault` 中一并执行。测试在一次性用户与挂载命名空间内使用 8 MiB、512 个文件节点的 tmpfs，仅将测试目录放在受限卷内。数据库服务、编译程序、真实宿主卷不在此限额内。先核对挂载点、设备、文件系统类型、容量和节点数，再以有限写入分别触发内核 ENOSPC。命名空间不可用时保留 BLOCKED，不能改为填满实际磁盘。

每轮保存初始、耗尽与释放后的可用字节和节点数。分别检查命令行无结果且退出 3、Worker 告警和退避、未新增候选、旧报告仍可领取、原件和回执保留。释放后执行两次守恒复算并由原批次重新领取一次。A21 保留另一组应用临盘配额从 1 字节恢复到 64 MiB 的独立观察。若现场故障，先暂停受影响写入，核实实例、设备、剩余字节与 inode、临盘清理责任和审计保全，再按实际容量与告警恢复。

## 单日冻结的复核与恢复

1. 先按变更程序冻结整个实例、排空任务，核对冲突原件、受影响的候选和签收，保留证据。损坏的归档或报告必须从核实过的备份逐字节恢复。逐一核清 UNKNOWN，未能确认的对象禁止重发。任何人工数据修复需单独审批和审计。
2. 值班人与独立复核人核对 day_control 当前版本。复核通过的变更记录应包含 review-day 动作，并增加 scope_id、business_date、day_version、files_reviewed 和 deliveries_reviewed。最后两项为已核实的布尔值。按原始 JSON 字节独立签名，使用受控公钥 /etc/recon/incident-review.pub 和同路径附加 .sig 的签名文件。
3. 在指定实例执行 `ops/review-day.sh --apply "$ID" "$SCOPE" "$DAY" "$VERSION" "$CHANGE"`。系统会先核查归档、签收和实例状态。事务仅解除该日冻结、取消该日未发布执行并写审计，保留原报告及冻结原因。旧候选不能直接发布。实例仍冻结。再次核对后按恢复流程开放单一写入者，提交新来源版本或申请独立补跑。禁止用告警认领或重启代替复核。

## 残留排序临盘

Worker 正常退出会清理本次排序目录。在挂载对应 work 卷的受控容器执行 `recon cleanup` 仅列出候选。核对实例和审计留存要求，经授权执行 `recon cleanup --apply "$RECON_INSTANCE"`。仅处理未生成候选、租约已过期、已处于终态且已超过快照批准留存天数的尝试目录。没有正留存期的尝试保留。该命令不触及报告、原件、WAL 或数据库记录。

### 调查期间保全残留目录

调查开始时先停掉人工清理，留存登记表、日志和待核实文件。保全针对同一范围下已经留存的废弃排序目录，原始文件、报告和数据库历史均不在清理范围。正常计算中的临时块会随处理释放。需要保存运行中状态时按事件规程隔离写入、另做受控快照，不能依靠保全指令追回已删文件。备份介质的删除和轮换还须核对调查登记簿。

1. 按[变更手册](change.md)填写本机实例、当前版本、已知恢复点、申请人、复核人、原因和窗口。申请和复核人员编号为 3–64 位，以字母数字开头，可含减号或下划线。记录只含一个动作，另填 `scope_id` 和 `hold_id`。设立用 `hold-evidence`，`hold_id` 就是本次变更号。解除用 `release-evidence` 和新的变更号，`hold_id` 对应原保全号。每次操作都需要独立复核人对变更单原始字节的 SHA-256 分离签名，文件名为变更单路径追加 `.sig`。验签公钥为 `/etc/recon/incident-review.pub`。
2. 用已核验的当前包执行相应命令。设立和查询只要求主卷有效，确保备份链异常时仍可阻止清理。解除须验证备份卷、已签单据所指的本机恢复点、有效链和最新点龄。测试单据仅可用于隔离机的 TEST 范围。

```bash
ops/evidence-hold.sh --hold "$ID" "$SCOPE" "$HOLD"
ops/evidence-hold.sh --list "$ID"
# 独立复核通过后，单独执行
ops/evidence-hold.sh --release "$ID" "$SCOPE" "$HOLD" "$RELEASE_CHANGE"
```

3. 核对返回的 HELD、RELEASED 或 RECORDED 和此范围剩余保全数。并存多份保全时须逐份解除，重复提交原单不会生成新事件。重复提交已经解除的原设立单也不会恢复保全。以 `--list` 显示的在效清单为准。命令超时、锁忙、清单与登记簿不符或恢复点早于调查开始时，停用清理并查明原因。
4. 变更与清理在同一范围串行。保全提交后，清理必须重新核对保全、终态、候选引用、租约和留存期。若清理先取得锁，操作可能已执行，须检查 `audit_event`。按请求号追踪 `SCRATCH_CLEANUP_REQUESTED` 与 `SCRATCH_CLEANUP_SKIPPED` 或 `REMOVE_EXPIRED_SCRATCH`。仅有请求记录时核对目录、保全时点和系统日志，禁用盲目重试。保护单原件及签名由机构另行归档，`evidence_hold` 保存摘要与解除关系，恢复新实例时核验在效清单。

### 清理中断的核对

普通 `recon cleanup` 及显式 `--apply` 都会列出 `pending_cleanup`，两者均不会删除这些待查目录。实际清理先登记请求，再在同一 work 卷把已批准目录原子改名为 `.cleanup-请求号`。只有改名时短暂串行处理保全决定。同步和递归删除在提交后执行。进程崩溃、提交结果未知、空间错误均可能留下待查目录。

1. 按请求号和尝试号核对 `audit_event`，确认 `SCRATCH_CLEANUP_REQUESTED`、保全单和实际目录。记录 `SCRATCH_CLEANUP_DETACHED` 意味改名事务提交。仅有请求时也可能已改名。已有 `REMOVE_EXPIRED_SCRATCH` 或 `SCRATCH_CLEANUP_SKIPPED`，不得重做。原目录仍在而隔离目录不存在时，重新做只读候选核查。
2. 只有待查目录存在、原目录不存在、保全及事故调查均已确认允许处置时，才在同一受控环境以批准的实例和 64 位十六进制请求号执行 `recon cleanup --resume "$RECON_INSTANCE" "$REQUEST_ID"`。程序再次检查留存、引用、范围和保全，核对 `SCRATCH_CLEANUP_RESUMED` 与最终删除记录。
3. 目录并存、卷不符、指向链接、已有清理进程、无请求记录、已完成或保全仍在效时，命令拒绝执行。两个目录都不存在而审计尚无删除结果时，保留证据核查日志与磁盘，不建立空目录、不手工补写成功。

## 下载中断

### 先核对收件结果

先按范围、业务日、报告版本、接收人及投递编号核对 ZIP 和清单。请求号可重用，应以 `start_event_id` 定位本次传输。下载不产生签收，服务端写完也不能证明客户已保存。报告仍有效且接收人未签收时，接收人可重新下载，逐文件检查摘要后显式签收同一投递。新签收可解除对应的已登记 UNKNOWN。仅重复提交旧签收，无法解除更晚的中断。

等待传输正常结束。下载中断时保留已经存在的交付、签收和压缩包。不得直接修改投递表、重做对账或通过代签解除核查。发生进程终止、核查历史记录或无法用新签收确认时，由运维在专用实例执行以下步骤。

### 冻结下逐条处理

1. 在已安装版本目录执行 `ops/review-download.sh --list "$ID"`，只输出范围、业务日、报告编号、投递编号、开始事件编号、结果和开立时间。用受控只读渠道复查报告摘要、接收人、签收、启动代号和外部确认底稿。LEGACY 一行代表该投递的历史事件组，按整组确认。未查清的项目继续保留。
2. 取得冻结审批，执行 `ops/cutover.sh --freeze "$ID" "$FREEZE_CHANGE"`。若以 active downloads remain 或 unresolved download 阻断，保留冻结，检查数据库 `system_gate.frozen`、扫描挂起、worker、dispatch 和 scan 已退出、无有效尝试。若冻结未生效，停止后续步骤。冻结后原传输仍可登记结束，执行核查前再次查清结果。
3. 只有同一启动代号的 IN_PROGRESS 需要额外隔离。按获批维护窗口停止新入口，确认不存在应继续的传输。核对实例及命名空间 UID 后，在专机 root 会话定义下方的固定集群命令数组。记录原副本数，确认正常值为 1，获准中断服务时才能缩为零并等待 API Pod 全部退出。不得中断其他正在交付的文件。

```bash
cluster=(/usr/local/bin/k3s kubectl --kubeconfig=/etc/rancher/k3s/k3s.yaml -n recon)
"${cluster[@]}" get deployment api
"${cluster[@]}" scale deployment/api --replicas=0
"${cluster[@]}" get pods -l app=api
```

4. 每个未结项目各用一个新变更号，遵守[变更批准文件](change.md#批准文件)的实例、当前版本、恢复点、起止时间、执行人与独立复核人要求。`actions` 仅含 `review-download`。变更号、范围、接收人及两个人员编号只能是 3–64 位英数、下划线和减号，首位须为英数。另附下表内容。保留原件和机构批准记录，不记录口令、报告明细或客户资料。

|字段|核对标准|
|---|---|
|scope_id、recipient|原范围和该份交付的接收人账号|
|start_event_id、report_id、delivery_id|数据库中的正整数，用 JSON 整数填写|
|report_digest|同一报告关联 candidate.digest 的 64 位小写十六进制值，不使用临时 ZIP 摘要|
|outcome|当前未结结果 IN_PROGRESS、UNKNOWN 或 LEGACY|
|decision|NO_COMPLETE_COPY 表示核实未收到完整副本。COPY_VERIFIED 表示复核已收副本与报告一致。未确认时不可选任一项|
|evidence_sha256|独立复核附件原始字节的 SHA-256 小写十六进制值|

5. 完整批准文件放在 `/etc/recon/changes/$CHANGE.json`。独立审核人对原始字节以 SHA-256 分离签名，签名放同路径追加 `.sig`，复核附件放同路径追加 `.review`，非空且最多 4 MiB。文件均归 root 并设 0600，使用受控公钥 `/etc/recon/incident-review.pub` 校验。测试单必须标记 `test_only` 且只能用于 isolated 的 TEST 范围。
6. 执行 `ops/review-download.sh --apply "$ID" "$SCOPE" "$START_EVENT" "$CHANGE"`。在锁内重新核对提交对象、版本对应的摘要、冻结、有效租约与窗口。每次只新增一笔 DOWNLOAD_REVIEWED 及审计关联，保留原结果。程序不会自动签收、发送或开放写入。丢失响应时先查核查事件和审计变更号，禁止盲目重试。
7. 再查 `--list`。若在第 3 步临时隔离 API，核准恢复该服务后执行 `"${cluster[@]}" scale deployment/api --replicas=1` 及 `"${cluster[@]}" rollout status deployment/api`。保持冻结，重新执行经授权的排空、备份与 `ops/recover-boot.sh --check`。所有告警和外部去向已核实，再按[变更程序](change.md)审批启用。排空过程中停掉的 worker、dispatch 和扫描须经正常启用流程恢复。

## 逐条核实 UNKNOWN 待发项

遇到 `DELIVERY_REVIEW_REQUIRED` 时，撤回审批没有提交，当前版、未决申请和 UNKNOWN 都保留。核实前不能用撤回或替代消除待查项。先保持冻结，按下述流程确认结果，重新查阅报告、签收和申请版本，再决定是否继续。已撤回或替代的报告在领取记录更新状态，同时为已签收和未签收对象追加对应事件。超时提醒只在相关投递关闭时一起结束。

1. 先执行已获批的整机冻结和排空。若冻结流程报告 unknown delivery，保持冻结，核对 CronJob 已挂起，scan、worker、dispatch 无活动 Pod 且无有效尝试。通过已核准的只读账号对照 outbox、当前报告、业务日、delivery、下载事件和 receipt，逐接收人查清实际去向。保留对方确认和排障底稿，禁止把客户资料、原文或口令写入变更记录。无法确认时保留 UNKNOWN。
2. 每个对象使用一个新变更号。按 [变更手册](change.md) 准备 root 所有、0600 的 `/etc/recon/changes/变更号.json`，actions 包含 `review-outbox`。实例和目标版本必须与实机相同，operator 和 reviewer 是不同的人员编号。增加 scope_id、outbox_id、report_id、recipient、tries、evidence、decision。ID 和原尝试次数 outbox_id、report_id、tries 用 JSON 整数。evidence 填独立证据编号。人员与证据编号为 1–128 个字符，以英文或数字开头，其余可用英数、下划线、点、斜线或减号。独立复核人对完整原始字节执行 SHA-256 分离签名，把同名追加 .sig 的文件置于记录旁，验签使用受控公钥 `/etc/recon/incident-review.pub`。
3. 确认实例、范围、待发编号、当前报告编号、接收人账号和旧尝试次数与签署数据完全一致。每次仅核实一项。执行下列命令。

```bash
ops/review-outbox.sh --apply "$ID" "$SCOPE" "$OUTBOX_ID" "$REPORT_ID" "$RECIPIENT" "$TRIES" "$CHANGE"
```

|decision|前提与结果|
|---|---|
|NO_DELIVERY|已核实从未送达，库中没有对应领取记录，范围、账号及其领取角色有效。原 outbox 回到 PENDING，保留原编号和 tries，允许后续正常调度。|
|ALREADY_AVAILABLE|相同报告和接收人已有 AVAILABLE、OVERDUE 或 ACKED 的领取记录，签收记录与状态一致。只把原 outbox 改为 SENT。|

事务核对当前报告仍有效且对应业务日冻结，拒绝其他结论、角色不符的重新排队、陈旧版本和已用批准。两条路径都不创建或改写领取、下载、回执记录，不发件，不解除任何冻结。核对审计 `OUTBOX_REVIEWED` 的 request_id、原对象、人员、证据号、结论和状态。响应丢失先按变更号查账。即使同一项后来再次转为 UNKNOWN，也不能复用原批准。

所有未知项核实后，先查报告与归档完整性，按上面的单日冻结程序另行审批 `review-day`，最后执行获批的实例恢复或切换。报告已更替、撤回、记录矛盾或查不到独立证据时停在冻结状态，由业务负责人和 DBA 处理。
