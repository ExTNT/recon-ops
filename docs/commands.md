# recon-ops 命令速查

默认在源码根目录以普通用户执行。版本默认 1.0.0-rc.2，目标 linux/amd64。自动验证不得使用正式数据、默认集群上下文或实际投递对象。BLOCKED 为缺少前提，make 返回非零。

|make 目标|依赖与权限|操作和输出|
|---|---|---|
|help、doctor|Linux 用户，bash、findmnt 等|显示说明或只读盘点。开发项以本机 Go 检查 go.mod，Python 最低 3.11，部署与生产准入单列|
|check-plan|完整工程源码和 Python 3.11+|只读比对计划与工单、依赖、[路径映射](decisions/001-single-host.md#开发计划的路径映射)、Make 入口、验收索引和变更编号。不会执行索引中的命令或签收|
|build|Go 和 vendor|生成 bin/recon|
|dictionary、check-dictionary|非 root，PG16、Python 3.11+|创建无网络临时空库，执行迁移后从系统目录生成 docs/data-dictionary.md 或检查已有文档|
|test-contract、test-config、test-storage、test-calendar|Go|校验字段、运行参数、临时文件和日历|
|test-parser、test-match|Go|流式解析、归并和同键比较|
|test-reference、test-core|Go、Python 3.11+ 含 sqlite3|独立查询复核完整 CLI 结果，后者再验证解析、逐笔核算、报告与守恒|
|test-sql、test-standalone|非 root，PostgreSQL 16 命令、Python、Go|私有目录单用户 PostgreSQL 校验 DDL、SQL、角色、串行业务。RECON_RACE=1 开启竞态检测|
|test-file-point|普通账号、PG16、Go、Python 3、rsync|真实 API 与 WAL 文件清点，核验隔离原件、待归档上传及冲突证据，验证缺失、同长篡改和恢复点后文件的边界|
|test-input-versions|普通账号、PostgreSQL 16、Go|按两侧不同版本重走登记、审批、补跑、归并失败和后续更正。断言隔离版本不会触发回用旧文件|
|test-input-progress|普通账号、PostgreSQL 16、Go|临时数据库和真实 HTTP 服务验证跨通道等待清单、多个缺片、扫描并发、已登记版本拒绝追加、遗失及损坏后的回执核对和冲突留证|
|test-calendar-revision|普通账号、PostgreSQL 16、Go|隔离数据库实测半到件后日历临时休市、重新开市、单次入队、跨日时限、非法补跑日期和旧快照|
|test-ingest、test-scan、test-publish、test-cases、test-delivery、test-api、test-auth|非 root，PG16、Go、C 编译器、Unix 套接字|按共同业务依赖重放独立多连接数据库链，模块用例见 tests/integration 与 internal/ingest|
|test-alert-events|非 root，PG16、Go、C 编译器、Unix 套接字|创建隔离的 recon_alert_test 数据库，在真实 API 和两个并发巡检连接上验证告警认领、持续提醒、恢复、再次发生和独立审批|
|test-forecast|非 root，PG16、Go、Unix 套接字|核对单 Worker 领取顺序、退避与估计边界。在隔离库运行实际核算、并发预测、告警恢复和逾期升级。验证门户接口和低基数指标|
|test-batch-trace|普通用户、PostgreSQL 16、Go|在临时库经真实 API 校验积压、首次等待、失租接管、次数上限、独立重跑审批、告警恢复、失败历史和尝试分页，逐项比对修订绑定的来源清单|
|test-control-review|普通用户、PostgreSQL 16、Go|验证币种逐页核对、交付前后访问、撤回、封存与清单逐项比对、旧候选异常冻结。用两个临时库隔离历史异常和正常发布|
|test-download|非 root，Go、PG16、psql 与本机回环|只向子进程传入私有套接字和合成账号。传输第一字节后终止子进程，核对中断、签收和人工复核 SQL|
|test-space|Linux 普通用户、PG16、Go、unshare、mount、umount，启用非特权用户与挂载命名空间|仅在私有 8 MiB 内存卷制造空间和文件节点耗尽，各用新数据库。验证错误退出、保护及两次复算|
|test-publish-crash|非 root，PG16、Go、私有 Unix 套接字与本机回环|测试自己初始化独立库，停在提交最后一步时强制停止该库。另分别在审批或签收提交成功、HTTP 状态行尚未写出时退出子进程并立即再停该库。检查三次重启、重复请求和正式指针|
|test-fault|上述三项的全部依赖及 Python、C 编译器|包含 test-download、test-space、test-publish-crash、test-worker-pause，另验证应用配额限制、部分迁移失败和故障后恢复|
|test-db、test-lease|同上，另需 Unix 套接字、C 编译器|新建隔离 PG 服务，测试双扫描、20 个领取竞争者和失租保护|
|test-worker-pause|普通用户、Linux、Go、PostgreSQL 16、Unix 套接字|启动私有数据库和独立领取进程。仅暂停该子进程，等待完整 90 秒租约，接管发布后恢复它，核对五类旧操作均被拒绝。已纳入 test-lease 和 test-fault|
|test-activation|非 root，PG16、Go|私有数据库中并发审批、状态摘要、等待行锁跨过批准窗口及重新核对放行。仅使用冻结的测试范围验证|
|test-enrollment|非 root，PG16、Go|私有库核对零权限增员、提权拒绝、审批、口令轮换和撤权登录|
|test-shadow|非 root，PG16、Go、Python 3.11+、OpenSSL|私有服务验证影子上传、五个合成日期、签名及拒绝路径。没有生产收件人，不产生 A24 签收|
|test-portal-js、test-portal-local|Node.js 20+、Python，后者还需开发编译器和本地 JAR|页面逻辑及工程 WAR，环境变量见 docs/portal.md|
|test-portal|JDK 17、Maven 3.9、锁定依赖、Node.js、Python|指定 RECON_MAVEN_REPO 时先核对清单并离线 clean verify，否则使用本机 Maven 配置执行 verify。生成 portal/target/ops.war|
|test-published、test-published-small|test-load 的环境和容量要求|通过隔离 HTTPS 服务处理双侧分别 150 万或 10 万行及同规模更正，验证审批、差异分页、关闭、消失复核。输出 tests/bench/published-时间.ndjson，不配置接收人|
|test-release-check、test-release-load|普通账号、可信发行目录、rootless Podman、runc、cgroup v2、30 GiB 空闲|[发行镜像隔离验证](../tests/bench/README.md)。前者执行迁移、HTTPS 审批、扫描和全备。后者追加五轮实测、门户对账和差异备份|
|test-k3s-check、test-k3s-load|专用测试机、普通账号、允许启动受限临时单元、cgroup v2、至少 30 GiB 空闲|[隔离 K3s](../tests/bench/README.md#本机隔离-k3s)。前者从空目录验证运行时及业务闭环的准备条件。后者在同一次运行中继续实测五批日终对账并复算。禁止在生产机执行|
|test-load|test-stack 所需 Linux 工具、pg_stat_statements，工作区 30 GiB 空闲|新建私有服务并执行 5 轮 HTTP、数据库和磁盘负载，结果写入 tests/bench/service-时间.ndjson，清理测试数据|
|test-stack|非 root、PG16、Nginx、JDK17、Maven、Tomcat 10.1、Playwright、Chromium、certutil、Node、Go|一次性 PostgreSQL、真实后端与 HTTPS 门户，核对两次签收、库内状态和普通日志。见 docs/portal.md|
|test-monitoring VERSION=1.0.0-rc.2|test-images 依赖、PyYAML 和同版本监控镜像|离线启动 PostgreSQL、Prometheus、Alertmanager，核对实际 ApiDown、API 恢复、告警解除和指标，再执行镜像恢复测试|
|test-images VERSION=1.0.0-rc.2|已构建同版本 Docker 镜像、Python、Docker|无外网、无宿主监听的容器测试，运行数据库、Go、Tomcat、pgBackRest 全备和 WAL 指定点恢复|
|test-deploy、test-entry-local、test-alerts、test-backup、test-ops|Python 3.11+、PyYAML、kubectl、Nginx、OpenSSL、ShellCheck、PG16|临时目录渲染、语法、证书、巡检、损坏和 WAL 标记回归，无现场变更|
|verify-local|以上本地工具、Go 竞态支持|非破坏性验证、静态检查及 Git 差异检查|
|verify|verify-local、Unix 套接字、JDK 17 和 Maven|另跑独立数据库服务和正式门户构建|
|acceptance CASE=A10、acceptance-report|完整工程源码、Python 3.11+，按索引要求本地工具|写 evidence/运行号/编号 和 docs/acceptance-results.md。自动项核对测试前后完整构建输入的摘要。现场项生成清单，可附入实测，正式签收需独立复核|
|acceptance-form、acceptance-import|普通用户、Python 3.11、OpenSSL、CASE、RELEASE_DIR、RECON_REVIEW_DIR、同版源码，见[现场签收](../runbooks/handover.md#逐项验收的人工签收)|前者在私有目录生成未执行表单，后者用独立公钥验证外部签收和附件并新增台账。两者均不代签、不执行切换|
|evidence-package、verify-evidence|已验真的发行目录，相同源码、受控记录，复核时指定 EVIDENCE_PACKAGE|[导出和复核验收索引](../runbooks/handover.md#导出和复核验收索引)。按运行号重算 26 个最新状态，独立记录所有历史执行及对应摘要|
|delivery-package、verify-delivery|普通账号、Git、Python 3.11+、ROLLBACK_VERSION，首次生成要求已提交源码和 EVIDENCE_PACKAGE，复核用 DELIVERY_DIR，临时磁盘用 DELIVERY_TMP|[装配交付目录](../runbooks/handover.md#装配交付目录)，[接收检查](../runbooks/receive.md)。解包核对两个发行版本、SQL、工程包、锁定依赖、Git 历史和汇总。不会启动服务|
|test-delivery-package|普通账号、Git、Python 3.11+|在临时目录回归归档路径、数量、文件模式、摘要、回退清单和 Git 对比|
|reproduce RELEASE_DIR=/绝对路径/发行包目录|非 root、对应源码、锁定版 Go、JDK 及 Maven、RECON_MAVEN_REPO|校验发行清单和对应源码，使用空 Go 缓存、隔离的本地依赖离线重建，逐字节比对两个 Go 程序及 WAR|
|source-package|Linux amd64、Go、Python、tar、Git 索引或原始工程包清单、WAR 或显式传入 RELEASE_DIR|只从清单暂存源码并编译，在 dist 生成工程组件归档与摘要，含 Go 的 OCI 镜像。传入 RELEASE_DIR 时使用其中的 WAR 并逐字节比对程序、核对源码|
|verify-components|普通用户、Go、Python 3.12+、PG16、已生成的本地工程包|私有目录解包、清单与物料核对、禁用 Go 代理重建程序并重放 A10、SQL 和串行链路|
|maven-cache|锁定的 JAR 与 POM 已在 RECON_MAVEN_REPO 或 ~/.m2/repository|只打包清单所列文件并重验摘要，输出 dist/recon-maven-版本.tar.gz|
|build-release VERSION=1.0.0-rc.2 ARCH=amd64|专用构建端、Git 索引或原始工程包清单、Docker、JDK 17、Maven 缓存、kubectl、受信 OFFLINE_DIR|从同一份源码快照构建程序和五个镜像，生成 dist/recon-ops-*。不复用或覆盖同名发行包|
|verify-offline PROFILE=compact、test-entry|专用隔离机 root、RECON_ISOLATED_INSTANCE，首项还需 OFFLINE_PACKAGE|只读核对已安装实例、镜像、证书与入口，现场证据另存|
|test-e2e|Playwright、Chromium、受信 CA、E2E_CONFIG 和 E2E_INSTANCE|在合成 TEST01 实例写入业务、下载与签收。禁止生产运行|
|test-rebuild|普通用户、PostgreSQL 16、Go、Python|两个私有 Unix 套接字和全新数据库集群，验证双修订账目、文件与报告归属、全部表的二进制比对、旧会话吊销和授权，拒绝占用库及篡改传输。纳入 verify|
|test-history|普通用户、PostgreSQL 16、工程 .local 至少 8 GiB 可用|在独立 Unix 套接字准备第 012 版约 150 万条已发布差异及未发布、失租和关闭记录，实测迁移、计数回填和重跑|
|test-lab-media、test-lab、test-lab-reboot、test-lab-rebuild、test-lab-upgrade、test-lab-migrate|工程包、独立命名空间、可信 PHC、标准云镜像与 QEMU|[制盘、空机实装、重启、三机替代重建及双版本回退复测](../tests/lab/README.md)，可加 `PROFILE=standard` 验证监控故障及恢复，所有写入限一次性虚拟机及私有临时目录|
|qualify|专用隔离机 root、TEST 范围、五个空业务日、已批准压测变更|按[容量手册](../runbooks/alerts.md)向隔离 inbox 写入多档负载，输出 /var/lib/recon/qualify 下的逐日计时、资源及 peaks.json|
|review-qualification|只读权限、QUALIFY_DIR 证据目录和 RELEASE_DIR 可信解压目录|离线复核五批时钟、实测采样、控制表与最慢轮。拒绝缺失或超限，详见[容量手册](../runbooks/alerts.md)|
|change-window|普通用户，RECON_CHANGE_PLAN 指向[预算文件](../runbooks/change.md#倒推最晚放弃时间)的绝对路径|只读输出 UTC 放弃和开始界限、余量秒数。窗口过短或侵占恢复时间时非零退出，不生成审批|
|drill-restore、drill-cutover|专用隔离机、有效变更，默认只预检。写入须设置 RECON_DRILL_APPLY、RECON_DRILL_CHANGE 和 RECON_ISOLATED_INSTANCE|按[恢复手册](../runbooks/recovery.md)指定源、备份点和密钥，或按[变更手册](../runbooks/change.md)进行 TEST 停发再启用|
|shadow-check、shadow-verify|获准影子目录、来源与复核人签名，专用范围|只读核实首日或五日基准、封存制品与禁投递|
|handover-local、handover-info、handover-check|local 为普通账号。其余在已安装目录使用 root，info 需 RECON_HANDOVER_POINT，check 需独立签署的 RECON_HANDOVER_RECORD 和现场公钥|[交接核对](../runbooks/handover.md#受控记录校验)。先核对 27 份文件，再核对发行清单、恢复点、文档摘要、签名和两批签收。仅输出核对信息，不授权切换|

运维命令按 runbooks/install.md 和 runbooks/change.md 的实例号、目录与授权范围执行。所有测试结果均应注明环境。

## 按版本复用已完成的测试

若需完整验证自动场景，运行 `make acceptance-auto`。它先逐件核对已有记录、附件、源码与实测字段，跳过相同构建输入下最新已通过的编号。一个执行目录同一时间只允许一个验收写入进程。无需删除锁文件。若上次中断，保留 `evidence/` 再执行同一命令。

该入口只覆盖 A01–A16、A21。按本地核算、数据库两组执行，共享组内重复的 Make 依赖。每个编号都必须单独找到对应的实测值并满足验收断言。同组共用运行号和起始时间，`result.json` 中用 `batch_cases` 列出本组，`command` 记录实际的完整命令，用时包含共同准备和核对，不能把组内时长相加。归档每一项后再发布汇总。没有合格原始记录时，离线接收方使用下方只读复核方式。

有完整 Git 历史和原始 `evidence/` 的执行机从此处开始。只持有交付包时，按[离线接收核对单](../runbooks/receive.md#复算本次工程测试覆盖)检查，避免在空目录重算验收报告。

```bash
check=(python3 -B tests/verification/completion.py --version 1.0.0-rc.2 --prior 1.0.0-rc.1)
"${check[@]}" --case A20
```

退出 0 即可复用，不重新制盘、跑库或压测。退出 3 先检查是否已有未登记的合格记录，再决定补测范围。退出 2 时先排除路径、版本、历史及摘要问题。命令只查证据，不启动应用。省略 `--case` 可查看全部场景。

|场景|优先复用范围|何时补测|
|---|---|---|
|A01–A16、A21|最近有效的自动验收及分项实测|原测失败、缺项或实际测试输入有变。仅调整客机测试文件时按[复核规则](../runbooks/receive.md#复算本次工程测试覆盖)核清差集|
|A17、A24、A26|同版文件摘要相符的本地技术检查|程序、WAR、影子检查或交接文件等相关输入变化|
|A18、A22|同一份完整的空机安装与原盘重启实测|安装、重启的发行介质不符，或缺必要阶段。已有 `test-lab-reboot` 的合格记录无需再执行 `test-lab`|
|A19、A25|同一份 `test-lab-upgrade` 对两个发行版本的四次业务账核对|任一介质或回退方向变动，或缺少变更与恢复阶段|
|A20|同一版、同配置五批完整日志|负载、发行介质或环境不符。核对原始日志无需重新压测|
|A23|同版三台隔离客机的全备、WAL 回放、重建、交接结果|恢复链、介质或必需核验缺失。物理设备证明单列|

每次新增结果后用 `"${check[@]}" --record --case A20` 登记相应编号，替换示例中的 A20。登记会从所有最新实测汇总生成版本标记 `docs/results/tested-1.0.0-rc.2.json`，包括失败或不完整的运行。若已有结果完全一致，文件保持原样。`make acceptance CASE=…` 仍是显式执行单项测试或导入技术记录的入口。每次调用它都会创建新的运行号。不得使用旧版通过记录覆盖新一轮失败，工程验证与独立签字分开。

## 隔离测试与证据登记

启用 Go 竞态检测的实库整套测试会反复创建隔离库、初始化账号和执行真实口令校验。同包累计限时 30 分钟，单项 postgres 验收的外层命令限时 40 分钟，包含独立故障实验和清理。以上仅为测试进程的总时限。业务峰值仍按每轮核算 600 秒、齐件至候选可查 900 秒及吞吐下限独立判断，见[容量验收](../单机证券日终对账平台_Codex生产级详细开发计划.md#82-容量验收目标)。

运行隔离客机后，可用 `make acceptance CASE=A22 RECON_LAB_RECORD="$RECON_LAB_RECORD"` 附入相符的重启测量文件。其他场景与包路径见[客机实测记录](../tests/lab/README.md#保存和复核客机实测)。保留原始运行号，技术结果与现场审批分别记录。

A20 可复用已完成第二版采样的五批测量。指定 `QUALIFY_DIR` 为受控测量目录，`RELEASE_DIR` 为同版本、同清单的完整解包目录。先执行 `make review-qualification QUALIFY_DIR="$QUALIFY_DIR" RELEASE_DIR="$RELEASE_DIR"` ，再执行 `make acceptance CASE=A20 QUALIFY_DIR="$QUALIFY_DIR" RELEASE_DIR="$RELEASE_DIR"`。命令会重新核验包、五份原始采样、每批守恒和资源开销，保留原始文件摘要、最低速率和最慢耗时。峰值未达标记录 FAIL。自动测量全部通过后，该项还需要目标主机证据和独立复核，命令仍以 BLOCKED 结束。早期无原始计数或排序高水位的结果可单独复查。

### 影子和交接的隔离技术检查

在安装了构建和测试依赖的非 root 开发目录中运行。先按版本查 A17、A24、A26。两项浏览器实测都缺失时，用 `make acceptance-stack` 一次执行 `handover-local test-stack`。A17、A26 各自产生核对表和 `technical.json`，实测注明 `stack_pair=true`。只缺一项时使用原来的 `make acceptance CASE=A17` 或 `make acceptance CASE=A26 RECON_LOCAL_TECHNICAL=1`。单项执行 A24、A26 时不设置 `RECON_LOCAL_TECHNICAL` 只会生成现场核对表。

```sh
make acceptance CASE=A24 RECON_LOCAL_TECHNICAL=1
make acceptance-stack
make acceptance-report
```

A24 用独立 PG16 临时实例执行 `test-shadow`。核对五个合成日期的签名、控制表、差异和冻结目标配置，确认撤回和更正会使旧证据失效。A26 调用 `handover-local test-stack`，记录交接文件清单摘要，核实 TEST 的两次修订与签收，检查重复批号、错误版本、错误模式和早于签收的时刻。两项通过时 `technical.json` 标记 `synthetic=true`，正式结论继续为 BLOCKED，验收程序退出 3，GNU make 退出 2。真实数据、人员、审批和现场签名仍按[影子基线](shadow/baseline.md)和[交接手册](../runbooks/handover.md)执行。

### 数据库断言与测量

A01–A08、A12–A16、A21 除断言标识外，在相应测试的业务步骤结束时直接查询数据库，记录 `postgres-2` 分项实测。A03 为单用户 PG16，A07、A08 要求多连接。`make acceptance-report` 按含时区的实测开始时间选择每一项最新结果，拒绝缺失断言、非预期字段、重复字段、摘要冲突和与合成测试合同不符的数值。旧记录保留原有信息。受控目录保留逐项证据，脱敏的计数和测试摘要在 `evidence/report.json` 中可查。禁止将合成凭证或未复核技术记录用于正式签收。
