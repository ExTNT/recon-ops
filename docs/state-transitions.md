# 业务状态迁移和恢复核对

状态值对应 [SQL 迁移](../db/migrations)、[接口登记](../contracts/operations.json) 与各领域实现。权限详见 [RBAC](rbac.md)。按同一范围、业务日分别观察到件、计算、正式报告、领取签收四条记录。核算结果 `MATCHED` 或 `DIFF` 只说明逐笔比较结果。业务日闭环还要查看当前版本、实际签收和未结差异。

## 共同规则

- 仅允许下列操作与前态组合。服务端重查会话、范围角色和对象归属。业务写入在短事务内校验实例与本次启动代号、范围是否启用，涉及同日时依次锁定日控制、批次、尝试、报告和投递。队列领取允许跳过已锁项，审批与签收不能跳过目标。文件读写与摘要校验放在短事务外，提交时重新核对权限与版本。数据库死锁或序列化失败最多追加两次事务尝试。
- 表中“接口审计”表示 `audit_event.action` 为真实 POST 方法和路径，含对象、结果编号、原因、版本、动作和状态码。业务写与首次返回值、审计同事务提交。独立的审批、差异、报告与领取事件各自保留。后台的排队、领取、封存、失败有命名审计，心跳与进度只更新尝试，告警及水位依其专用记录查询。
- 幂等键按账号、范围、方法与实际路径、`Idempotency-Key` 唯一。每次先检查实时授权，同键同摘要返回首次结果，同键不同摘要报 409 `IDEMPOTENCY_CONFLICT`。候选批准先查已提交结果，未命中再检查制品并在最终事务二次查账。上传还要重新接收字节核对摘要。连接中断先用原请求号查询 `GET /v1/requests/{id}?scope_id=...`。不能凭一次超时断定提交失败。
- 通用拒绝为 400 `BAD_REQUEST`、401 `UNAUTHORIZED`、403 `FORBIDDEN`、404 `NOT_FOUND`、409 `STALE_VERSION` 或 `FROZEN`、413 `TOO_LARGE`、422 `INVALID_DATA`、503 `DEPENDENCY`。下表直接列出主要业务码。条件查询无记录也可能返回 NOT_FOUND。401 和 403 另行记录 DENIED。拒绝不更新业务对象，已识别的输入冲突和制品损坏会单独保留证据并触发保护。

## 封存和守恒

Worker 在同一事务把尝试改为 SUCCEEDED，登记每个币种的总额并写候选。数据库锁定对应尝试，要求候选摘要与快照绑定的两份清单、差异进度和全部币种一致。失败时整笔回滚。Worker 将该次失败记为 `INVARIANT_FAILED` 并冻结该日。候选落库后同一尝试不能再补币种。业务账号只能更新来源清单的核验状态、错误和位置。

批准新请求前也对历史候选复核。声明或控制总额不符时独立提交冻结及告警，接口返回 409 `INVARIANT_FAILED`，不写批准记录、当前指针和发件任务。同幂等键重放已提交结果仍需实时授权。单纯查看控制总额不写下载事件或回执。

## 运行、配置与告警

|对象及前态 → 后态|操作者与条件|原子写入、审计或证据|拒绝与恢复|
|---|---|---|---|
|无范围 → 停用范围|受控 bootstrap，至少一对不同人员的在用管理员和复核人，供方分人|scope、source、principal、role_grant，BOOTSTRAP|GOVERNANCE_REQUIRED 或 INVALID_DATA，整份回滚|
|无草稿 → PENDING|ADMIN 在本范围发起配置或授权变更，两者选一|config_version 记录申请人、原因和当前范围版本，接口审计|INVALID_DATA，影子范围拒绝 RECIPIENT|
|PENDING → APPROVED|REVIEWER 独立复核且范围版本未变化。授权复核还须与目标人员独立|写 approval、提升 scope.version。配置写不可变 rule_version、calendar_day，更新范围指针、启用状态并清空扫描水位。授权更新角色、核查治理约束并撤销目标账号旧会话，接口审计|STALE_VERSION、FORBIDDEN 或 GOVERNANCE_REQUIRED。旧草稿不能直接复用|
|停用 ↔ 启用|配置审批生效。PRODUCTION 除有效配置还要求 confirmed 为真且 retention_days 大于零|scope.enabled，既有快照保留原规则|范围停用时普通业务写入和领取返回 FROZEN。配置、告警认领和授权查询保留|
|初始冻结或运行 → 冻结|受控维护 gate freeze。启动代号改变也会使运行校验失败|system_gate 的冻结原因、boot_id、版本，GATE_freeze|实例不符或未恢复时返回 FROZEN。冻结本身不抹掉在途尝试|
|冻结 → 允许受控运行|主机完成核对后通过维护 Job 执行 gate open，附已复核的配置摘要和[截止时间](../runbooks/change.md#放行窗口与排队)，在锁等待后复验。不得有 UNKNOWN 待发或错误的当前指针|system_gate 绑定本次启动代号并加版本，GATE_open|STALE_VERSION 表示复核后配置已变，重新复核。FROZEN。先核对介质、时钟、制品、指针、接收方，再按手册恢复调度和发件|
|业务日可用 → 冻结|同版冲突、归档缺失、守恒失败、摘要损坏或投递反复失败等保护条件|day_control.frozen、reason、version 和 alert。保留旧报告和回执|FROZEN、STALE_VERSION 或 LEASE_LOST。全局开闸和认领告警都不会清除此标记|
|无告警 → OPEN → ACKNOWLEDGED|后台按范围、日、原因、对象去重。OPS 仅认领版本相符的 OPEN|alert 记录首次、最近发现时间、认领人、认领时间和版本。alert_event 同步追加发现及认领事件|STALE_VERSION。认领后继续计入未结队列|
|OPEN 或 ACKNOWLEDGED → 状态不变|dispatch 自首次发现或上次提醒已满 30 分钟，每轮至多处理 1000 条，按最早到期顺序跳过已锁的行|逐次追加 REMINDER，记录当时的认领人、时间和次数。保持版本与最近发现时间|不可用期间不会生成虚构提醒。恢复后按当前时间提醒一次|
|OPEN 或 ACKNOWLEDGED → CLOSED|补齐日历、有效到件、确认签收等相应恢复条件成立|同一事务追加 RECOVERED 和 CLOSED。再次发生创建新记录|签收只消除对应投递告警。详见[值班手册](../runbooks/alerts.md)|
|ACKNOWLEDGED → CLOSED|alert_queue.reviewable 为真，独立 REVIEWER 在运行许可下按版本提交处置依据|approval 绑定范围、业务日、告警编号、版本、原因码、对象、认领人。记录 RESOLVED、接口审计、恢复和关闭事件|缺件、缺日历、批次逾期、回执逾期和中断下载只按专用流程恢复。复核无权解冻、代签、发布或补发|

## 到件与计算

批次进入队列、尝试领取、失租、取消和重试时使用取得必要锁之后的数据库时钟。新尝试的领取和第一次心跳时间相同，租约从该时刻算起。旧版若先取了事务时间再等待锁，可能记录与前次尝试重叠的时刻。查询保持原始记录，无法确认的等待时长留空。补跑预览自实际登记起有效 15 分钟，申请入库时重查，过期或时间回拨至预览之前一律拒绝。已按期提交的待复核申请仍需核对对象、当前修订和独立复核人。

|对象及前态 → 后态|操作者与条件|原子写入、审计或证据|拒绝与恢复|
|---|---|---|---|
|未预建 → EXPECTED|scan 根据获批日历逐日回扫至未来七天，按范围时区计算到达、交付时限|交易日生成 day_control 及双侧 expected_delivery，提交水位。休市只推进水位|MISSING_CALENDAR 停在缺口之前。只有一侧或缺片继续等待，逾期记录 MISSING 或 MISSING_PART|
|无上传 → 已登记上传|对应 SOURCE_A 或 SOURCE_B 先传分片、后传清单，原始字节同步后登记|upload、接口审计，返回接收编号。同名同摘要沿用原登记|VERSION_CONFLICT 保留冲突证据并冻结当日，未传清单不触发核算|
|未登记 → WAITING_MANIFEST 或 PENDING_SCAN|扫描看见已就绪的目录分片，或上传事务新增真实回执|pending_input 以范围、业务日、来源、来源版本和通道区分。清单总片数尚未知|忽略临时文件。上传重放不改新鲜度。已归档版本禁止追加新文件名，返回 VERSION_SEALED|
|待收 → WAITING_PARTS 或 WAITING_PREDECESSOR|扫描解析清单并核对列明的分片，或归档核对发现缺前版|记录总数、已见分片数和有序的缺片编号。接入游标提交或孤儿登记成功后移除对应通道记录|不满足应到、入队或发布条件。逾期时告警标识首个缺号，补齐后需重新扫描|
|EXPECTED 或待更正 → RECEIVED → VALIDATED|扫描器核实目录身份、分片、字节、摘要、计数和控制总额。更正明确引用前版|归档后在登记事务内写 input_manifest、input_file、应到项及扫描标记，记录 RECEIVED 和 VALIDATED。已登记归档不重复写入|缺前版报 MISSING_PREDECESSOR 并等待。半成品保留原状|
|RECEIVED → QUARANTINED|扫描器发现非法清单、结构、计数、同版冲突或更正引用不符|保留归档，登记错误码、可定位的分片和逻辑行、告警与 QUARANTINED 审计|VERSION_CONFLICT、STALE_VERSION、INVALID_CORRECTION 等。不得用同版覆盖原件|
|VALIDATED → QUARANTINED|Worker 归并时识别同侧重复键|标记对应 input_manifest、expected_delivery，尝试和批次失败，ATTEMPT_FAILED|DUPLICATE_KEY。由供方以新版本更正|
|无批次或新快照 → QUEUED|scan 确认双侧齐件，或已批准更正。日控制未冻结，先找出 A、B 各自最新在链版本，再要求两者均校验通过。快照锁定两侧版本、规则及有序文件|input_snapshot、snapshot_file、batch，目标修订与日版本递增，QUEUED。自动扫描同一快照复用批次|FROZEN 或 STALE_VERSION。禁止混用两版分片|
|QUEUED、RUNNING、REVIEW_PENDING → SUPERSEDED|新修订成为目标，旧批尚未正式发布|旧批更新状态，在途旧尝试置 CANCELLED，保留阶段数据和原审批证据|旧目标续约失败。已发布版在新修订获批前仍为当前版|
|QUEUED → RUNNING|Worker 领取当前修订，到达可领时间、无有效重任务、范围和业务日可用|batch 令牌和版本递增，建立 RUNNING 尝试，租约 90 秒，CLAIM|没有可领项时等待。并发领取由队列锁及唯一索引保护|
|QUEUED 或 RUNNING → 批次状态不变|dispatch 按当前构建、实际吞吐量和已知队列预测完工|按批次版本写入 batch_forecast。预计超时登记 BATCH_AT_RISK，预计恢复或升级到 BATCH_OVERDUE 时保留原告警事件与审计|预测不会修改令牌、修订、审批或交付。缺少新样本不能作为恢复证据，见[时限预警](../runbooks/alerts.md#提前发现批次超时)|
|RUNNING → RUNNING|持有人每 20 秒续约。进度、分段写和封存均核对修订、批次、尝试、令牌及数据库时钟|heartbeat_at、lease_until，stage_diff 和进度按尝试隔离。预建差异身份和出现索引|过期不得续活。更新零行、LEASE_LOST 或 FROZEN 时停止当前计算|
|过期 RUNNING → LEASE_LOST，另建 RUNNING|下一领取者确认旧租约已过期且仍为目标修订，当前令牌在 1 至 3 之间|失效旧尝试，分配新令牌和新尝试，记录新 CLAIM|旧尝试不能更新进度或封存，其阶段结果不会进入新尝试|
|过期 RUNNING → LEASE_LOST，批次 → FAILED|当前令牌至少为 4，未再续约。进程失联与主动报错共享同一批次的重试额度|在同一事务中记录过期尝试、批次错误码 LEASE_LOST、告警和 RETRY_LIMIT 审计。记录成功后不再自动领取|核对进程、存储和超时原因，按原快照申请 RETRY。额度耗尽后每次批准只能再执行一次，令牌继续递增。告警在目标修订的新尝试成功封存后关闭|
|RUNNING → FAILED，批次 → QUEUED 或 FAILED|有效持有人报告失败。STORAGE_ERROR、RESOURCE_LIMIT、CANCELLED 在令牌 1 至 3 时允许退避|尝试保留错误码和结束时间，批次写下次可领时刻，分别退避 30、120、600 秒并加小幅抖动。记录 ATTEMPT_FAILED 和告警|超过次数或不可重试错误转人工。INVARIANT_FAILED、BAD_DIGEST 触发当日保护|
|RUNNING → SUCCEEDED，批次 → REVIEW_PENDING|Worker 封存制品，守恒通过、摘要存在且写入进度等于全部差异数|control_total、candidate、尝试结束时间、批次状态及 SEALED。制品写完而事务失败时保持私有|INVARIANT_FAILED、STALE_VERSION、LEASE_LOST。没有候选不得批准|
|QUEUED、RUNNING、REVIEW_PENDING → CANCELLED|OPS 说明原因并提交当前目标批次版本|批次、在途尝试、日控制版本，接口审计|STALE_VERSION。已正式发布须走撤回|
|可预览 → 申请 PENDING → APPROVED|OPS 预览，再于 15 分钟内按原快照、当前指针和模式申请。独立 REVIEWER 校验日版本后批准|replay_preview、replay_request、approval 与接口审计。RETRY 只将 FAILED 或 CANCELLED 的目标批次重新排队。CORRECTION 建新修订|FORBIDDEN、FROZEN、STALE_VERSION。申请和审批时在日锁内复查两侧文件及当前指针。更正还要核对最新规则版本。输入版本、规则或目标变化后重新预览|

## 发布与领取

|对象及前态 → 后态|操作者与条件|原子写入、审计或证据|拒绝与恢复|
|---|---|---|---|
|REVIEW_PENDING → REJECTED|REVIEWER 独立于提交人和两侧登记人，绑定候选、摘要、快照、预期当前报告和日版本|approval、batch、接口审计，原当前报告不变|FORBIDDEN 或 STALE_VERSION。保留被退回的制品和意见|
|REVIEW_PENDING → PUBLISHED，报告 → CURRENT|独立 REVIEWER 核对制品与绑定条件，允许明确批准含已知差异的完整报告|同事务写 approval、report、report_event、day_control 指针和 outbox，接口审计。正式差异通过已封存出现记录关联，影子范围跳过发件|STALE_VERSION、FORBIDDEN、ARTIFACT_INVALID。事务失败不切指针|
|CURRENT → SUPERSEDED|新报告批准时替代当日旧版|原报告加版本、追加 report_event，仅冻结旧 PENDING 待发和未签收投递，关闭相应逾期告警，所有原接收记录追加替代事件|有 UNKNOWN 时禁止切换。旧链接失效，重放旧审批仅取首次结果。保留旧 ACKED 和回执|
|CURRENT → 撤回申请 PENDING → WITHDRAWN|OPS 按当前报告版本申请，另一 REVIEWER 批准，报告仍为当前|withdrawal 置 APPROVED，记录审批、报告事件及接口审计，清空当前指针，冻结旧发件与未签收投递并告警|STALE_VERSION、FORBIDDEN 或 DELIVERY_REVIEW_REQUIRED。UNKNOWN 未核实保留当前指针及待批申请。撤回时向已有接收记录追加撤回事件，不抹掉签收|
|outbox PENDING → SENT，投递 → AVAILABLE|dispatch 核验摘要、有效指针、领取角色和冻结条件|唯一领取记录、delivery_event、outbox 和 AVAILABLE 审计。已有领取记录时核对同一业务键|失去领取资格且无原登记时冻结待发。不可把响应丢失当作重新投递依据|
|PENDING → 延后重试或 UNKNOWN|发件检查失败。前三次失败分别延后 30、120、600 秒|更新 tries、next_at，追加或更新 ARTIFACT_UNAVAILABLE 告警。第四次失败转 UNKNOWN 并冻结业务日|UNKNOWN 需逐对象核实，禁止盲目重新发件|
|AVAILABLE → OVERDUE|dispatch 到领取截止仍未签收|delivery、delivery_event 和 OVERDUE 告警|未撤回且仍为当前报告时可继续下载、签收|
|AVAILABLE、OVERDUE、ACKED → 状态不变|RECIPIENT 下载自己的有效当前报告，服务核验制品和指针|先追加 DOWNLOAD_STARTED 后流式返回 ZIP。服务端完成 ZIP 并刷新响应才记 DOWNLOAD，传输错误记 DOWNLOAD_UNKNOWN 并告警|NOT_FOUND、FROZEN、DEPENDENCY。不能据此认定接收方完整收妥|
|AVAILABLE 或 OVERDUE → ACKED|RECIPIENT 提交同一报告与本人投递编号，存在 DOWNLOAD 完成事件|唯一 receipt、delivery、ACKED 事件、对应超时告警关闭和接口审计。重复签收返回既有回执|DOWNLOAD_REQUIRED、NOT_FOUND、FROZEN。更正与签收按日控制行串行决定|
|AVAILABLE 或 OVERDUE → FROZEN|报告被替代或撤回|投递状态与 FROZEN 事件|不能再下载或首次签收，不删除原事件|

## 差异单

身份由范围、业务日、成交键、分类和原因集合确定。每版出现记录引用尝试号与成交键。工作台通过 `case_work` 读取已发布链。写入锁定业务日，对比工作台版本与行版本，陈旧对象返回 STALE_VERSION。所有人工动作保留 `case_event`、理由、操作者、版本、时间及接口审计。禁止覆盖源金额。

从迁移 018 起，处置接口在同一事务内先追加事件，再更新差异身份。在业务日锁内，数据库取当时有效的报告编号、修订号、处置前状态、责任人和最近提交人，并核对此次动作的后态。`case_event.version` 是操作前工作台版本，`row_version` 是处置后的身份行版本。约束排除同一行版本的重复事件、单独写事件或缺少事件的变更。自动消失或复发由报告链推导，不虚构人工动作。例如 R1 出现、R2 消失后退回，发生记录仍指向 R1，退回事件报告指向 R2，前态为 DISAPPEARED。

事件接口按 `history_format` 区分 TRANSITION 和 LEGACY。早期事件只保存原来的操作人、操作、时间、理由及操作前版本，缺少的处置上下文保持空值。不可用当前责任人或调度人的账号补写。再分派不会抹去最近一次提交人，下一次 SUBMIT 会同时记录此前与本次提交人。账号已停用时禁止接单。同一自然人的其他账号也不能批准或退回本人提交的意见。

|前态 → 后态|动作、操作者与条件|写入或拒绝|
|---|---|---|
|首次出现 → OPEN|处理阶段预建身份，发布后才进入工作台|recon_case、case_occurrence。未发布数据不可见|
|持续出现 → 延续原状态|新版同一身份仍存在，且未满足重开条件|保留责任人和已提交意见，新增出现记录|
|本版消失 → DISAPPEARED|新报告已为当前且本版不含该差异|从历史出现与当前修订推导，等待复核|
|已结或间断后再次出现 → REOPENED|发布新修订后重新出现|关联原身份和历史事件，禁止覆盖旧记录|
|OPEN、REOPENED、ASSIGNED → ASSIGNED|HANDLER 或 REVIEWER 执行 ASSIGN，目标为本范围 HANDLER|更新责任人，否则 FORBIDDEN 或 STALE_VERSION|
|ASSIGNED → SUBMITTED|责任人执行 SUBMIT|记录提交人，否则 FORBIDDEN|
|SUBMITTED 或 DISAPPEARED → CLOSED|独立 REVIEWER 执行 CLOSE|写已处理修订与状态，否则 FORBIDDEN 或 STALE_VERSION|
|SUBMITTED 或 DISAPPEARED → ASSIGNED 或 OPEN|独立 REVIEWER 执行 RETURN|有责任人则退给责任人，否则回待分派|
|CLOSED → REOPENED|REVIEWER 执行 REOPEN|记录重开理由，其他前态报 STALE_VERSION|
|可见状态 → 保持原状态|HANDLER 或 REVIEWER 执行 COMMENT|追加证据索引和意见，版本递增。未知动作返回 INVALID_DATA|

建议从 `make test-ingest`、`make test-scan`、`make test-lease`、`make test-publish`、`make test-cases`、`make test-delivery`、`make test-auth` 和 `make test-fault` 复测。隔离数据库并发、主机断电及独立介质恢复的证据范围以验收报告为准。


## 工作台未结数

014 起，Worker 在每个分段写入时点算首次出现的身份，识别依据为以前已发布的出现记录。失租、候选退回和审批前回滚产生的身份不能计入历史。发布只把本次新增数累计到业务日控制行，并把本版关闭数置零。旧版已关闭后在新版消失的差异仍需复核，重新出现的差异沿用原身份。显式关闭、重开只在有效状态跨越关闭边界时加减一次。评论不会重复累计。

值班首页对有当前报告的日期汇总 `published_cases - closed_cases`。撤回后该日退出汇总，历史身份保留。`checked_day_cases` 和 `checked_attempt_cases` 从明细重算，不参与日常审批。恢复时对比这两份独立汇总，任何不一致都不得放行。字段、约束、触发器与索引见[数据库字典](data-dictionary.md)。

## 调查保全与临盘回收

|变更|限定条件|落库和复核|拒绝与中断|
|---|---|---|---|
|新增保全|运维提交签名的 hold-evidence，按实例、范围和变更号绑定|evidence_hold 追加，审计 EVIDENCE_HELD，同一单重复返回 RECORDED|内容改变、人员不独立或跨实例拒绝。业务服务无发起权限|
|解除一份保全|新签名变更 release-evidence，原保全在本范围生效，备份链已验证|追加解除关系与 EVIDENCE_RELEASED。仍有其他保全时不允许回收|不能解除同一单两次或解除他人范围|
|废弃尝试 → 隔离待删|维护命令确认实例，租约失效、失败或取消、无候选、超过正留存天数且无在效保全|SCRATCH_CLEANUP_REQUESTED 后按范围串行重查并同卷改名。事务提交记录 SCRATCH_CLEANUP_DETACHED|等待时条件变化则 SCRATCH_CLEANUP_SKIPPED。不可判定时列入人工复核|
|隔离待删 → 已回收|新改名事务已提交，或按原请求号显式恢复并重新通过全部资格检查|恢复时 SCRATCH_CLEANUP_RESUMED，完成递归删除并同步目录后 REMOVE_EXPIRED_SCRATCH|不自动重做。按[清理中断的核对](../runbooks/failures.md#清理中断的核对)逐项复查|

## 下载事件和交付的关系

`download_attempt.start_event_id` 唯一对应一次新传输。请求号可重复，只用于检索。下载开始与登记在同一事务内，事务关闭后才向网络写出 ZIP，之后用单独的短事务登记结果。各事务均不得改写历史。

|下载状态|成立条件|阻断与解除|
|---|---|---|
|IN_PROGRESS|已授权的 DOWNLOAD_STARTED。若进程异常退出，仍保留起始记录|阻止撤回、替代、重新启用和对应交班。正常结束、显式失败或隔离写入端后独立核查|
|COMPLETE|服务端写完并刷新，记录 DOWNLOAD|接收人可签收，签收需当前有效指针和本人同一投递|
|UNKNOWN|输出中断并记录 DOWNLOAD_UNKNOWN|保留告警。仅后续同一接收人对同一投递的首次成功签收，或签名复核能消除该未结项|
|LEGACY|017 以前历史存在配对数差异或签收后仍有未知|按整笔投递核查。保留原事件和空的请求号、启动代号，不能假定并发事件的对应关系|

`confirmation_id` 只关联中断之后的新 ACKED。读到已有回执、重新下载、认领告警均不会直接解除中断。`review_event_id` 关联独立 DOWNLOAD_REVIEWED，保留原状态，不产生 DOWNLOAD、receipt 或补发。`pending_download` 汇集仍需结算的对象。替代和撤回按原报告检查，启用按整机检查。
