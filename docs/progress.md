# 开发与续做记录

工程候选 1.0.0-rc.1，2026-12-27。VERIFIED 仅表示该任务的本地验证通过。IMPLEMENTED 表示实现已入库，仍有测试或现场证据待补。BLOCKED 表示关键交付或现场任务依赖外部条件。正式准入见[验收报告](acceptance.md)，重入先复测失败项。证据路径相对 docs/。

|编号|任务|状态|主要文件|命令|结果与证据|阻塞与下一步|
|---|---|---|---|---|---|---|
|P01|单机基础|VERIFIED|`Makefile`、`go.mod`、`ops/preflight.sh`、`docs/host-inventory.md`|`make doctor`|开发可用，禁止准入，见 results/doctor.txt|实机重新盘点|
|P02|业务约定|VERIFIED|`contracts/manifest.schema.json`、`contracts/trades-v1.md`、`tests/fixtures/`、`internal/domain/`|`make test-contract`|字段、摘要及非法输入通过，见 results/local-final.txt|双方批准真实业务口径|
|P03|运行边界|VERIFIED|`configs/schema/`、`docs/operations-boundary.md`、`internal/config/`|`make test-config`|配置和范围隔离通过，见 results/local-final.txt|真实范围待确认|
|P04|持久化|VERIFIED|`deploy/storage/`、`ops/check-volumes.sh`、`internal/storage/`|`make test-storage`|实例标记、路径和配额通过，见 results/local-final.txt|客机七个独立文件系统和容器重启已验证，物理隔离见 A23|
|P05|数据库迁移|VERIFIED|`db/migrations/`、`internal/store/pg/`、`cmd/recon/main.go`|`make test-db`|14 次迁移及数据字典检查通过，见 results/full/tally-db2.txt|已测两版兼容回退，见 lab-validation.md。正式上版待提供|
|P06|同机接入|VERIFIED|`internal/ingest/`、`internal/ingest/database_test.go`|`make test-ingest`|A02–05 接入及原件留存，见 acceptance-results.md|复核正式来源的 UID 和目录|
|P07|交易日历|VERIFIED|`internal/calendar/`、`tests/fixtures/calendar/`|`make test-calendar`|跨日、休市、缺日历和长停机通过，见 results/download.txt|真实日历须签批|
|P08|调度与巡检|VERIFIED|`internal/schedule/scan.go`、`internal/store/pg/db.go`、`cmd/recon/main.go`|`make test-scan`|A01、A06 及 A07 双扫描与补跑通过，见 results/full/pg-service-1.txt|现场验证定时任务|
|P09|租约接管|VERIFIED|`internal/schedule/lease.go`、`internal/schedule/replay.go`、`internal/app/worker.go`|`make test-lease`|A08 独立连接、20 个竞争者及失租写入拒绝通过，见 results/full/pg-service-1.txt|隔离实例实际终止与接管见 lab-validation.md|
|P10|文件处理|VERIFIED|`internal/reconcile/parser.go`、`internal/reconcile/sort.go`、`internal/reconcile/merge.go`、`cmd/recon/check.go`|`make test-parser`|极小块、重复、乱序、容量，见 results/local-final.txt|实机按 A20 复测|
|P11|逐笔对账|VERIFIED|`internal/reconcile/match.go`、`internal/reconcile/diff.go`、`tests/golden/`|`make test-match`|交叉对比和抵消样本，见 results/A10.json|实机按 A20 复测|
|P12|守恒校验|VERIFIED|`internal/reconcile/control.go`、`internal/reconcile/summary.go`|`make test-core`|守恒注入、编译程序退出 4，见 results/fault-final.txt|实机按 A20 复测|
|P13|报告版本|VERIFIED|`internal/report/`、`internal/publish/`、`tests/integration/workflow_test.go`|`make test-publish`|指针切换、重放、撤回通过，见 results/download.txt|已测审批故障回滚、并发、断续与重启，见 lab-validation.md。未物理断电|
|P14|差异处置|VERIFIED|`internal/cases/`、`db/migrations/008_case_visibility.sql`|`make test-cases`|消失、复发、事件和陈旧版本通过，见 results/download.txt|浏览器分派、更正与消失历史已测，见 results/full/cold2-published.txt|
|P15|回执管理|VERIFIED|`internal/delivery/`、`internal/app/service.go`|`make test-delivery`|签收重放与下载中断通过，见 results/download.txt|并发更正与签收已测，见 results/full/pg-service-1.txt|
|P16|Go API|VERIFIED|`contracts/openapi.yaml`、`internal/httpapi/`、`tests/contract/`|`make test-api`|38 条路由、幂等、实库响应契约，见 results/full/schema-db.txt|实际 HTTPS 链通过，见 results/full/browser-green1.txt|
|P17|身份权限|IMPLEMENTED|`internal/auth/`、`internal/store/pg/db.go`、`docs/rbac.md`、`tests/security/`|`make test-auth`|只读拒绝、自审、撤权和审计通过，见 results/download.txt|A17 待独立脱敏审查|
|P18|运维门户|VERIFIED|`portal/pom.xml`、`portal/src/`、`tests/e2e/`|`make test-portal`|开发 WAR 及脚本通过，见 results/portal-final.txt|断网 Chromium 双修订通过，见 results/full/cold2-e2e5.txt|
|P19|单节点 K3s|VERIFIED|`deploy/k3s/base/`、`deploy/k3s/overlays/`、`deploy/images/`、`ops/install.sh`|`make test-deploy`|37/41 项资源渲染通过，见 results/local-final.txt|隔离机数据库 Pod 重建和启动恢复通过，见 lab-validation.md|
|P20|入口联调|VERIFIED|`deploy/nginx/`、`ops/render-nginx.sh`、`ops/verify.sh`|`make test-entry`|入口 TLS、API 正向探针、数据库负向探针通过，见 results/full/cold2-verify5.txt|Service 重建及告警通过，见 results/full/cold2-service.txt|
|P21|离线发布|IMPLEMENTED|`ops/build-release.sh`、`ops/upgrade.sh`、`ops/rollback.sh`、`deploy/versions.lock`|`make verify-offline`|空机全程离线安装，见 results/full/cold2-init5.txt|隔离升级与回退已验证，待最终交接包|
|P22|监控|VERIFIED|`deploy/systemd/`、`deploy/monitoring/`、`ops/watchdog.sh`、`runbooks/alerts.md`|`make test-alerts`|主机巡检中断和恢复测试，见 results/local-final.txt|停扫、停 Worker、停 K3s 及恢复已实测，见 lab-validation.md|
|P23|备份|IMPLEMENTED|`deploy/backup/`、`ops/backup.sh`、`ops/check-backup.sh`、`runbooks/backup.md`|`make test-backup`|WAL 切换、清单及损坏检测，见 results/local-final.txt|空白虚拟机 WAL、文件、凭据与业务账核验通过。A23 待独立物理介质|
|P24|重启恢复|IMPLEMENTED|`ops/recover-boot.sh`、`ops/restore-isolated.sh`、`runbooks/recovery.md`|`make drill-restore`|启动核对和复核 SQL 通过，见 results/local-final.txt|原盘 352 秒，空机至首次只读复核 402 秒。见 lab-validation.md，A23 待异盘|
|P25|故障测试|IMPLEMENTED|`tests/fault/`、`runbooks/failures.md`|`make test-fault`|中断、错误、重试与容量回归通过，见 results/fault-final.txt|已实测并发、进程中断和整机重启，见 lab-validation.md。未物理断电|
|P26|性能与权限|IMPLEMENTED|`tests/perf/`、`tests/security/`、`ops/capacity.sh`|`make qualify`|多档纯引擎及三轮数据库压测，见 ../tests/bench/README.md|A17、A20 待目标机|
|P27|开始影子运行|BLOCKED|`ops/shadow.sh`、`docs/shadow/baseline.md`|`make shadow-check`|已实现影子验证与签名核对，见 results/blocked.txt|缺获批基准和首日独立证据|
|P28|影子核对|BLOCKED|`ops/compare-shadow.sh`、`docs/shadow/ledger.csv`|`make shadow-verify`|已实现五日核验入口，见 results/blocked.txt|A24 缺五个连续有效日|
|P29|切换与回退|BLOCKED|`ops/cutover.sh`、`runbooks/change.md`、`runbooks/rollback.md`|`make drill-cutover`|冻结、切换与回退脚本已实现，见 results/blocked.txt|V06 已在隔离环境排空恢复，A25 待正式业务口径和独立授权|
|P30|交接|IMPLEMENTED|`README.md`、`runbooks/handover.md`、`docs/acceptance.md`、`docs/known-limitations.md`|`make handover-check`|文档清点通过，见 results/handover.txt|A26 待两批观察与独立签收|

## 执行日志

- 2026-12-27 读取计划全文。空工程，Fedora 44 WSL，Go 1.26.12，JRE 25，PostgreSQL 16.15。缺 Maven、JDK 17、K3s、独立介质。默认 .git 只读，隔离 Git 工作树。Go 依赖由本机模块缓存导入。
- 2026-12-27 先跑配置、文件与迁移失败用例，再实现校验。见 results/*-red.txt。已用 PG16 单用户进程在独立目录串行执行空库升级、重跑、接入、过期接管、候选、独立发布、签收、B 更正、回执重放及权限拒绝。套接字启动失败见 results/socket.txt。修正单用户测试退出清理误调用 pg_ctl 的问题。完整 20 连接测试保留在 make test-db。
- 2026-12-27 复测前七次迁移到当前版。独立巡检账号缺 candidate 列权限，见 results/inspection-red.txt。迁移 011 补最小读取权限，012 阻止跨环境授予角色。已复验 12 次迁移、重复执行、冲突回滚及历史审计。
- 2026-12-27 受控投递故障重现中断后仍有完成事件，见 results/download-red.txt。拆分 DOWNLOAD_STARTED、DOWNLOAD、DOWNLOAD_UNKNOWN，补失败告警，修复后见 results/download.txt。并发分支补独立连接、实际运行账号与陈旧进度断言。重新核实租约资格，回收只考虑过期失败尝试。
- 2026-12-27 修复首装 K3s 执行权限、注册就绪与入口启动竞态，增补断网验收脚本和夹具。列表直接显示业务时区，待签收数量按身份区分。工程 WAR 重建一致。脚本、Go 竞态、vet、真实库串行和中断回归通过，见 results/local-final.txt、results/race-final.txt、results/fault-final.txt、results/portal-final.txt。
- 2026-12-27 提交 a7f6cab 后逐条重跑 A01–A26，15 PASS、11 BLOCKED。make verify 在 PostgreSQL 监听时报错。make build-release 依赖不齐。现场入口无目标时均拒绝执行。未重启或变更宿主机，未连接生产实例、发送正式报告或推送远程。

- 2026-12-27 增加 ops/review-outbox.sh 和 deploy/backup/review-outbox.sql。tests/integration/recovery_test.go 先暴露单用户传输不能一次处理多个 SELECT，拆分到同一连接执行后通过。已核对库中 UNKNOWN 重试、错误与重复处置、双重冻结以及批准提交前回滚，见 results/recovery-1.txt 和 results/recovery-2.txt。
- 2026-12-27 大批量入库改用 INSERT RETURNING 直接关联新差异身份。真实数据库重跑后，验收汇总为 15 PASS、11 BLOCKED，最新运行基准为 111690d。完整镜像和目标机依赖仍受阻。组件档验证见 results/components.txt。除首次工程源码，Git bundle 也保留修复历史。

- 2026-12-27 当前分段写入实现三轮齐件至候选可查分别为 78.227、77.890、76.993 秒，每轮实际写入 150 万条差异。最慢为第 1 轮，扫描和排队 2020 毫秒，Worker 76206 毫秒。三轮均通过守恒检查。见 ../tests/bench/full-stage.ndjson。旧写法只保留完整一轮，第二轮准备时主动结束旧对照。目标环境 A20 仍需实测。

## 恢复开发

1. 先核对当前 Git 历史、[原始要求](../单机证券日终对账平台_Codex生产级详细开发计划.md)、[验收记录](acceptance-results.md)和[未闭项](known-limitations.md)。交接包可先在 dist 目录执行 `sha256sum -c SHA256SUMS`，再到新目录执行 `git clone /绝对路径/dist/recon-ops.bundle recon-ops`。验收证据另行解到仓库根目录，运行 `make acceptance-report` 核对。
2. 独立 PostgreSQL 服务的 A07、A08 及 HTTPS 真实浏览器流程已通过。按[复测命令](commands.md)重跑 `make test-db test-lease test-stack`。先核对下方最近的虚拟机安装和容量测量记录。
3. 依[安装手册](../runbooks/install.md)核对目标工具链与受信离线输入。优先对已交付版本执行 `make verify`、`make reproduce`，改动源码须另取新版本构建。再对无缓存专机运行 verify-offline、test-entry、test-e2e、qualify 和恢复演练。跟踪 [V01–V07](changes.md)，缺证据的项目保持未通过。
4. 正式范围启用前完成获批基准、连续五日业务复核、授权变更和独立交接。仅限工程复测时运行 `make verify-local test-fault handover-local`。

- 2026-12-27 恢复项目内 Git 历史，复测独立 PostgreSQL 16.15 服务。make test-db、make acceptance CASE=A07、CASE=A08 均通过。并发审批与迟到签收得到 200、409、409。验收汇总 17 PASS、9 BLOCKED。开始准备断网包、JDK 17、浏览器及虚拟机，专用 Docker 禁用网桥和防火墙管理。

- 2026-12-27 更新 go.mod、go.sum 和 vendor。Go 1.26.12 编译，pgx 5.14.1、x/crypto 0.62.0，go mod verify、make test-db、make test-fault、go test -race 和 go vet 通过，见 results/full/dependencies.txt。临时预取缓存使用系统 JRE 25 时报 release version 17 not supported，切换为已验证的 Temurin 17.0.21.1 后 Maven 3.9.11 实际离线 clean verify 构建 WAR 通过，见 results/full/maven.txt。Tomcat 10.1.63 与本机 Nginx HTTPS 就绪，浏览器运行时尚未就绪，见 results/full/stack-initial.txt。

- 2026-12-27 端到端镜像自检暴露 pgBackRest 父目录权限缺少执行位，见 results/full/pgbackrest-red.txt。修复后 ops/tests/images.sh check2 localhost/recon-qa 成功。容器非 root、根文件系统只读，无外网，实际运行 PostgreSQL 16.16、Go、JSP 与指标，做全量备份，恢复到命名 WAL 标记，标记前后写入值分别核对，见 results/full/images-1.txt。此处复用开发机存储，不能作为 A23 异盘验收。
- 2026-12-27 新增 ops/rpms.py，实测 195 个 RPM 签名和架构，DNF 空根仅本地仓库解决依赖，见 results/full/rpms.txt。打包夹具文件数断言先失败，改为校验完整路径集合，保留目录外敏感资料排除限制。make test-ops 通过，见 results/full/packaging-red.txt、packaging.txt。
- 2026-12-27 完整 make verify 通过，见 results/full/verify-1.txt。Go 模块摘要与 govulncheck 本次结果见 results/full/dependency-audit.txt。K3s 及离线组件均经发布清单比对。四个基础镜像按仓库摘要固定，目标 linux/amd64。构建输入清单摘要见 results/full/offline-inputs.txt。非 root 实际全链回归入口为 make test-stack。

- 2026-12-27 生成 1.0.0-lab.1 断网安装介质，包含 5 个显式 linux/amd64 镜像、K3s、WAR、二进制和本地 RPM 仓库。入口、容器和版本清单摘要校验成功。见 results/full/build-lab1.txt。Fedora 44 Cloud 基础镜像通过发行版签名清单和 qemu-img check。以独立卷及仅回环网络启动空缓存虚拟机。
- 2026-12-27 隔离虚机第一次预检拒绝 Btrfs 系统盘的匿名设备号，未创建实例。ops/check-volumes.sh 改为读取系统盘所有 Btrfs 成员设备并核对每个底层盘，普通盘使用未填充空格的设备号。复测七个标识和 195 个包签名通过。证据 cold1-storage-red.txt、cold1-storage-ok.txt 位于 results/full。
- 2026-12-27 Chromium 159 经 HTTPS 实际上传 A、B，复核 DIFF，首版签收、分派，B 更正至 MATCHED，旧审批重放不改变当前版本，第二次签收成功。初始附加断言错误地从基础表读取消失状态，改为同时检查 case_work 当前视图和原始行、历史分派事件。复跑遇到 TIME_WAIT，使用带监听检查的端口预检。最终检查通过，11 个文件、256 行普通日志通过已知敏感值检查。见 results/full/browser-red1.txt、browser-red2.txt、browser-green1.txt。独立审查与断网机复测另记。
- 2026-12-27 1.0.0-lab.2 在 Fedora 44 Cloud 的 DNF 事务检查暴露本地仓库未指定 Fedora GPG 密钥。增加目标发行版公钥路径后，实际 DNF 测试事务通过。两个第三方文件使用独立临时密钥环按名称限定签名方，未将其签名方授予系统全局。见 results/full/cold1-rpm-red.txt 和 cold1-rpm-ok.txt。K3s 在宿主 SELinux Enforcing 时显式启用容器策略。
- 2026-12-27 P19–P21 在 1.0.0-lab.3 光盘完整安装系统包。systemd 执行卷检查时因 ISO 和默认 var_t 标签被拒。持久化专用标签后 SELinux 强制模式下 K3s 节点就绪，CoreDNS 和指标服务正常。见 results/full/cold1-guard-red.txt。冷启动基础镜像导入期间发生公网镜像仓库解析尝试，网络隔离阻断。已在发布配置中限制仓库到回环并关闭默认回退，下一轮空机复查。make test-deploy test-ops 通过，见 results/full/cold1-static.txt。本轮因安装中途介入不可签发 A18。
- 2026-12-27 P26 新增 make test-load。在独立真实 HTTP 与 PostgreSQL 16.15 服务下完成五批，三次全差异的最长齐件到门户候选为 175.939 秒，2 倍档先触发临时空间保护后完成。见 ../tests/bench/README.md、results/full/load-1.txt。同期另一虚拟机争用内存，保留换出数据，待单独复测。新增目标机 SQL 统计、重载保护和逐行持久化断言，修复目标机 qualify 错误要求 Go 源码的问题。make test-stack、make test-ops、make test-images VERSION=1.0.0-lab.3 通过，见 results/full/browser-regression.txt、lab3-images.txt。
- 2026-12-27 P05、P19 虚机实际导入五个镜像并通过 CRI 摘要对照，数据库 Pod 及 pgBackRest 就绪。迁移 Job 连续两次 DEPENDENCY，数据库业务模式仍为空。成对探针显示新迁移 Pod 的数据库访问延迟约五秒，随后 34/34 成功，门户策略对数据库 36/36 拒绝。见 results/full/cold1-migration-red.txt 和 cold1-routes.txt。增加至多 40 秒的只读连接等待，永久错误直接退出。go test -race ./cmd/recon 与 make test-db 通过，见 results/full/startup-1.txt。
- 2026-12-27 P19–P23 虚机在确认业务模式为空后用 1.0.0-lab.4 复测迁移，首次连接未通、进程内重试成功，41 张业务表。冻结后 API、门户就绪。SELinux 审计定位到 502，标签策略只增加 httpd_t 对 http_cache_port_t 的 TCP name_connect，并限制代理仅访问回环和容器网段，无需开启全局网络布尔值。运行时核验改为同时检查 Pod 请求标签和实际 imageID，避免同一镜像别名引发误报。实际 Tomcat 容器可访问 API、不能直连数据库。已创建 8 个临时 TEST 账号和一个共同备份点，见 results/full/cold1-entry-red.txt、cold1-entry-ok.txt、runtime-static.txt。现场签收、整机独立介质和新空机连续安装均另验。

- 2026-12-27 P18、P19、P22 在隔离专机 cold1 的 1.0.0-lab.4 复测。首次浏览器上传超时，定位为共享卷被新 Pod 换标后发生 503。冻结并核实没有业务批次与已登记文件，修改渲染器为每实例固定一组共享 MCS 标签，保留 Enforcing。重用原批准测试日历，定时扫描 09:12、09:14 UTC 成功，Chromium 两次下载签收，库内三份清单、两次尝试、两份报告、一个当前指针，两条消失差异保留分派记录。检查 580 行应用和主机日志。旧失败 Job 留档。独立空库 make test-stack 和 make test-ops 通过。见 results/full/cold1-upload.txt、cold1-browser.txt、ops-stack-final.txt。此轮含手工故障修复和续测，不计为连续空机安装。
- 2026-12-27 P23、P24 cold1 定时器生成共同点 recon_20261227T091509Z，含三个归档和两份报告。ops/check-backup.sh 验证链与摘要时点龄 74 秒。增加新副本独立 SQLite 日志模式、封存后只读检查和定时备份有限等锁。原盘恢复先确认原版本和原运行状态，禁止通过重启解除运维冻结。make test-backup 与运行中集群快照测试通过。见 results/full/cold1-point.txt、backup-sqlite.txt。cold1 已关机，保留盘供诊断。下一步独占容量复测和冷安装、重启、升级回退与异机逻辑恢复。
- 2026-12-27 P21、P24、P29 为演练增加显式 make 入口。补测发现未带时区的窗口触发 Python 类型异常，变更号未强制绑定恢复点。加入重复字段、人员、时区、版本、恢复点、隔离环境检查和阶段复核。升级和排空按 deploy/backup/book.sql 同时核对未完批次、尝试、候选与报告回执，明细键不写入操作日志。make test-backup、make test-ops 通过，含只读角色 SQL 和 16 项运维回归。见 results/full/change-guard-red.txt、change-guard.txt。
- 2026-12-27 P21 为全部离线输入和 Maven 依赖保存摘要，源清单缺件报告含名称与预期摘要。make maven-cache 仅提取 238 个 POM、插件和 JAR，干净临时 Maven 仓库运行 mvn -o -B clean verify 通过。见 results/full/release-pin-red.txt、release-pin.txt。补充版本元数据，限制新发布使用与审核清单一致的输入。
- 2026-12-27 P05、P21、P24 旧镜像 1.0.0-lab.4 增加数据库区域断言后失败，确认空库默认 en_US.utf8，与只提供 C 区域的验证环境不一致。新建数据库锁定 C 和 UTF8，不对历史数据库重建。make test-ops 的 17 项运维回归通过。待构建并重测镜像和恢复。见 results/full/locale-red.txt。
- 2026-12-27 P26 虚拟机关机后复跑 make test-load，五批通过。三轮 300 万行峰值，齐件至门户最慢 177.637 秒，Worker 最慢 60.879 秒，无 OOM、无换入，后两批整机换出 20 和 1863 页。2 倍过载保护与重算通过。见 ../tests/bench/service-20261227T091657Z.ndjson、results/full/load-2.txt。A20 仍须现场资格测试。09:26 UTC 启动第二台无外网的全新虚机。
- 2026-12-27 P17–P18 从真实门户截图发现差异原因显示原始数组、手机列表右列需要横滑。新增按中文状态和原因筛选、窄屏逐项视图、浏览器外部请求及响应缓存校验。make test-portal-js、make test-stack 通过，八个角色执行，六页两档宽度，双修订签收及币种筛选零条、金额筛选两条，检查 11 个文件 287 行普通日志。见 results/full/filters-red.txt、filters-green.txt。此改动晚于 lab.5 封包。
- 2026-12-27 P19–P23 lab.5 新建数据库 C、C、UTF8，容器执行全量备份和 WAL 位点暂停恢复通过。cold2 空缓存预检，DNF 完成，节点就绪。从空机启动至 09:33:54 UTC 的 K3s、containerd 日志中未检出外部仓库请求，回环源存在导入前重试。见 results/full/lab5-images.txt、cold2-network.txt。外层授时进程退出后已在原隔离网络命名空间重启，客机仍显示时钟同步。
- 2026-12-27 P05、P08、P09、P25 模块数据库回归采用隔离 Unix 套接字及真实多连接 PostgreSQL，test-standalone 与 test-sql 保留单用户途径。make test-scan 通过，含 A07、A08，见 results/full/pg-scan-multi.txt。
- 2026-12-27 P19–P23 冷机 Fedora 44、4 vCPU、8448 MiB、SELinux Enforcing、仅回环外层网络。1.0.0-lab.5 从 09:27:57 至 09:38:22 UTC 连续安装至冻结状态。195 个 RPM 已预先验证，DNF 提示的两个本地包已按独立签名方验证。安装器首次 HTTPS 探测拒连，随即重试成功。make test-entry 和 make verify-offline PROFILE=compact 均通过。八个 TEST 账号及一份全备已生成。见 results/full/cold2-init5.txt、cold2-verify5.txt。此记录仅为安装和读取核验，后续另记启动、重装、升级和恢复。
- 2026-12-27 P04、P19、P21 运行核验新增卷绑定身份、只读权限、资源、网络策略、服务账号和探针检查。两种配置的 22 个漂移用例先失败，修正后 make test-ops 通过。以 cold2 冻结及已拉起各组件时的实时对象对照通过，见 results/full/runtime-pv-red.txt、runtime-pv.txt。此增强在后续发行版随包交付。
- 2026-12-27 P13–P18、P21 cold2 的 lab.5 已从冻结激活，仅 TEST01。真实 HTTPS、Chromium 159 双修订与双签收通过，原差异工单保留，两次发布，仅一份当前版。汇合 461 行受控日志的敏感样本检查通过。见 results/full/cold2-e2e5.txt、cold2-published.txt、cold2-privacy.txt。演练账号和变更记录均为隔离测试专用，不构成签收批准。
- 2026-12-27 P23–P24 备份 SQLite 除结构外比对最新有效的 recon 命名空间 UID。错误 UID 拒绝回归与只读校验通过，实际 K3s 快照也通过。见 results/full/cluster-id-red.txt、cluster-id-green.txt。恢复端处理 Fedora GID 999 已分配给其他组的情形，使用独立的无登录账号和同名主组。完整恢复另记。
- 2026-12-27 P21 重复安装 lab.5 前后受控快照一致，耗时 51 秒，见 results/full/cold2-reinstall5.txt。以 df8d897 构建 lab.6，镜像内 WAL 命名点恢复通过，见 results/full/lab6-images.txt。下一步在与 lab.5 相同的受控实例核验升级与回退。
- 2026-12-27 P22、P24、P26 实际重启观察到启动间隔可能短于 150 秒。补充按启动代号、计时延迟和时钟回拨分别记录 GAP。uptime 时间字段改名为 kernel_started，避免误当作可用时间。make test-alerts、make test-ops 通过，见 results/full/watchdog-boot-{red,green}.txt、test-ops-reboot.txt。隔离压测保持定时备份工作，独占压测锁。两侧文件按完整业务日原子提交，匹配 SELinux 共享卷标签。抽样换页持续 30 秒时阻断通过。新增测试见 results/full/qualify-atomic-{red,green}.txt，完整负载需再跑。
- 2026-12-27 P08、P09、P19、P20、P22–P25 在隔离实例上中断进度为 3,000 的 Worker，提交第二日双侧文件并重启客机。只读核验通过后恢复，重复恢复未改变门禁版本。重启至两个候选可查共 352 秒。未自动发布，两份历史签收均保留。服务重建时门户返回 502，重绘代理后两项探针和告警关闭均通过。见 lab-validation.md、results/full/cold2-reboot.txt、cold2-service.txt。
- 2026-12-27 P03、P16、P27–P29 新增 db/activation.sql 和发布前核验状态绑定。审批锁与放行锁串行，实际独立 PostgreSQL 阻塞关系验证了旧状态被拒、复查后可放行。正式范围从禁用到启用须在冻结期复核。影子证据使用签名核验的原文，识别相同公钥及人员，严格核对台账列、日历及生产映射。make test-db、make test-standalone、make test-ops 与真实浏览器测试通过，见 results/full/activation-db.txt、activation-ops.txt、gate-{red,stack}.txt 以及 shadow-binding-{red,green}.txt。无真实签署材料，A24 未通过。
- 2026-12-27 P30 补充签名交接记录的字段、版本和时间验证。新增 deploy/backup/handover.sql，将两批生产发布与送达、签收逐项关联。以真实浏览器生成的两份 TEST 报告验证，拒绝重复、误当生产、错误版本、签收前登记。见 results/full/handover-stack.txt、handover-ops.txt。make handover-local 和运维测试通过，A26 保持受阻。
- 2026-12-27 P30 原人工验收 PASS 只检查复核人字段。新增对 result.json 已签署字节、不同人员、外部可信公钥及完整附件的核验。缺独立签名和签后篡改均拒绝。六个验收生成器测试通过，见 results/full/acceptance-signed-{red,green}.txt。汇总保持 17 PASS、9 BLOCKED。
- 2026-12-27 P22 独立执行三次中断，分别核查真实积压、扫描间隔和 K3s 主机状态。QUEUE_STALLED、扫描超时和 K3S_DOWN 均有打开、恢复和关闭记录，见 lab-validation.md。
- 2026-12-27 P21、P30 初查 lab.6 的离线文档有 11 个相对链接在部署包外。新增 ops/installed_docs.py 递归检查，只补入引用的公开材料。遗漏的抵消样例已补齐，未批准文件引用拒绝。make test-deploy 通过，见 results/full/manual-links-red.txt、manual-golden-red.txt 和 manual-links-green.txt。
- 2026-12-27 P21、P30 新增 SOURCE.sha256 并通过物料清单关联构建输入和三个可执行制品。新增 make reproduce，使用临时空 Go 缓存和锁定的本地 Maven 仓库重编译并逐字节比较。先验证失败，再通过摘要漂移和拒绝符号链接测试。make test-ops 25 项通过，见 results/full/source-manifest-{red,green}.txt 和 rebuild-preflight.txt。实包复现结果另记。
- 2026-12-27 P21 构建 1.0.0-lab.7 及镜像内 WAL 恢复通过。首次离线重编时 Java 网关检查找不到 contracts/operations.json，补带契约后 WAR 字节仍有差异。逐条核对 ZIP，内容一致，权限受 umask 影响。临时修正后两个 Go 程序和 WAR 全部与原件一致。见 results/full/lab7-reproduce.txt、lab7-reproduce-contract.txt、lab7-reproduce-mask.txt。已把两端构建的源文件权限和环境统一，发布 WAR 改用独立目录，工程包支持绑定指定发行版。新增门禁先失败再通过，见 results/full/war-stage-{red,green}.txt。下版用原命令复验。
- 2026-12-27 P05、P19、P21、P23、P29 隔离 V06 用时 133 秒，冻结、排空、逐份核对与恢复后 28 行摘要一致。V01 用时 316 秒完成 lab.5 至 lab.6 冻结替换，核对 12 份迁移摘要、账号、卷和身份，恢复后门户读候选并提交未批准的更正申请。见 lab-validation.md。旧定时备份等待期间换版退出，已在新版补做并保留证据。选定包含申请的 recon_20261227T103122Z 验证完整恢复。
- 2026-12-27 P21、P23 针对升级窗口内定时任务已经选用旧脚本的问题，先复现等待锁时未保护 current 的情况。改用锁定后解析版本，切换结束请求新备份。启用前还要核对审批与共同点的版本，逐项验证清单内的文件数量、基础 WAL 和时间。make test-ops 28 项通过，make test-backup 含四种带完整摘要的矛盾元数据拒绝。见 results/full/backup-lock-{red,green,ops}.txt、backup-point-identity.txt。
- 2026-12-27 P21、P30 提交 838d485 构建 lab.8。make test-images、make reproduce、make source-package RELEASE_DIR=…、make verify-components 全部通过。将组件包、部署包及 238 件 Maven 缓存同时解到新目录，以普通账号在仅回环网络、空用户目录下再次执行 make reproduce，三个制品字节均相同。见 results/full/lab8-{images,reproduce,source-package,verify-components,airgap}.txt。此版为隔离验证用途。
- 2026-12-27 P26 新增五批测量的完整性校验，按尝试完成时间测量 Worker，分别汇总最慢候选日与最慢处理日。一次超时保留其他峰值测量，整体验收仍失败。守恒和资源异常立即停止。make test-ops 29 项通过。见 results/full/peak-rounds-{red,green,ops}.txt。原生服务和隔离客机的实测另记。
- 2026-12-27 P05、P19、P21、P29 隔离 V02 从 lab.6 回到 lab.5，用时 309 秒完成冻结替换。恢复调度后旧门户可读新版未批准申请，28 行账目和申请行摘要前后一致。见 lab-validation.md、results/full/cold2-rollback5.txt、cold2-oldinventory5.txt。两份只读盘点通过，源虚拟机已安全关机。
- 2026-12-27 P13、P15、P18、P24 复现发件连续四次失败后可撤回并丢失 UNKNOWN 复核入口的问题。改为当日报告锁内拒绝撤回或替代，返回 DELIVERY_REVIEW_REQUIRED，保持申请与当前指针。核实后重新审批，原签收保留，每个接收对象追加相应事件，未签收旧记录冻结并关闭逾期提醒。make test-standalone test-portal-js test-delivery 通过，见 results/full/unknown-withdrawal-{red,green}.txt。
- 2026-12-27 P23–P25 新建隔离客机 dr1，从只读副本重建源端 lab.6。首次受阻于系统 pgBackRest 目录仅 UID 26 可读。保持系统权限不变，另用专用暂存区重试，命名点和 28 行账目摘要一致。源码修复改为工作卷内私有配置、临时与暂存目录，用真实卷复核通过。新增流式校验密钥、数据库系统标识及候选、差异、审批、送达与回执关联，真实 PostgreSQL 验证错误发件状态拒绝。见 lab-validation.md、results/full/dr1-*.txt、dr-{config,secrets,relations}-red.txt、restore-matrix.txt。make test-ops test-images test-db 通过。仍缺独立物理介质，未执行正式晋升。
- 2026-12-27 P26、P30 核对早期工具缺失与后续补测记录，验收汇总更新到 17 PASS、9 BLOCKED。隔离机负载测量区分 HTML 首页与 readyz 的 P95，临盘统计不跟随链接并容忍排序块并发消失。全库差异复核在计时结束后执行，未更改 600 秒、5000 行/秒和 900 秒判据。采样等 5 项回归通过，见 results/full/qualification-sampling-{red,green}.txt。
- 2026-12-27 P26 第三组 make test-load 完成 1500 万行合成输入，三轮 300 万行全差异最慢 174.860 秒、Worker 最慢 60.299 秒、最低 49752 行/秒。二倍档受限退出 3，恢复后 20000 条差异核验通过。五个候选均待复核，正式报告与发件均为零。10 份普通日志 1476 行抽检通过。见 results/full/load-3.txt、../tests/bench/service-20261227T105720Z.ndjson。此为开发机原生测量，A20 另需专机。
- 2026-12-27 P21、P26 提交 4d92dbb 构建 lab.9，发行 SHA-256 `202685b5f308d44b578aa8a37596a017e4a1abc3e2a2571ddc4377781e5e3ae1`。make test-ops、test-images、reproduce 通过。见 results/full/qualification-sampling-ops.txt、lab9-{images,reproduce}.txt。新建 cold3 空机从 lab.8 启动离线安装。
- 2026-12-27 P27、P28 新增 `make test-shadow`，将正式核验查询提取到 db/shadow.sql，使用真实数据库、归档、双人角色、两侧上传与独立手工算例核对合成首日与五个有效日。影子发布后无投递、领取、回执。11 条拒绝路径、make test-db 竞态与 make test-ops 31 项通过。见 results/full/shadow-chain-{red,green}.txt、db-shadow.txt。未接触正式对照方或签署 A24。
- 2026-12-27 P05、P17、P30 复现撤销全部角色后可跨环境再授权的缺陷。迁移 013 将账号绑定到原模式，限制运行账号修改范围，独立审批按人员编号忽略大小写。模式不明的存量账号不能仅依草稿推断，整笔迁移回滚。增加已有范围增员、零角色登录拒绝、分离授权、会话撤销、维护任务独立临时 Secret。make test-sql test-enrollment test-ops test-standalone test-db test-fault 全部通过，含两轮并发与 32 项运维测试。见 results/full/{revoke-mode,enrollment,credential-job}-{red,green}.txt、auth-boundary.txt。013 库不可直接交给只支持 012 的包，详见回退手册。
- 2026-12-27 P19、P21 cold3 空机、回环网络、授时有效、SELinux Enforcing。11:07:53–11:18:12 UTC，619 秒从只读 ISO 安装 lab.8，冻结状态通过 6 个控制器核对。命名空间内无外部路由，外部仓库请求为零。7 个专用 TEST 账号，无 RECIPIENT。见 results/full/cold3-{ready,network8,init8,bootstrap8}.txt。
- 2026-12-27 P17、P18、P21 工程提交 d76d475 已跑通 make test-stack 的 8 角色、12 个桌面及手机视图、两版审批签收及 11 个文件 289 行日志核查。lab.10 使用 013，镜像启动、PITR 与字节比对通过。见 results/full/auth-browser.txt、lab10-{images,reproduce}.txt。
- 2026-12-27 P19、P22 新增 make test-monitoring。lab.10 镜像在无路由的独立容器网络运行，使用 standard 原始配置、真实 API 与数据库。11:27:16 UTC 实收一条 ApiDown，11:27:25 指标 up=1，11:27:47 告警清零并核对队列指标。复测 Tomcat、WAL 恢复通过。见 results/full/monitoring-images-{red,green}.txt。未在 16 GiB 专机实测 standard 并发。
- 2026-12-27 P15、P16 单独验证仅读取头部的 HTTP 请求。Go GET 路由此前也会处理 HEAD，数据库产生一条无实际下载的事件。改为下载接口只接受 GET，HEAD 返回 405，DOWNLOAD 和 DOWNLOAD_UNKNOWN 均为零，签收仍被拒绝。make test-standalone 通过。见 results/full/download-head-{red,green}.txt。修复晚于 lab.10。
- 2026-12-27 P21、P26 cold3 保留 7 个独立测试账号从 lab.8 升级到 lab.9。11:24:09–11:29:35 UTC 共 326 秒，12 项迁移摘要不变。匹配新版的备份完成后 11:32:45 激活。管理员与复核人分别提交、批准 TEST01 合成日历，巡检生成 10 个应到项，正式接收角色为零。启动 make qualify，计时结果待核。见 results/full/cold3-{upgrade9,new9,calendar,prequalify}.txt。
- 2026-12-27 P16、P18 值班首页单独显示系统冻结和范围启用状态。按数据库时钟判断巡检间隔，补卷保护、待审、告警及最近五批的历史版本入口。新增冻结后启用的并发断言、发布前后摘要、时钟偏差与页面两版顺序测试。make test-standalone、test-db、test-portal-js、test-stack 通过，Chromium 12 个视图正常，见 results/full/duty-*.txt、views-5.txt。
- 2026-12-27 P16、P18 完成 38 条路由的 OpenAPI 3.1 响应、参数、事件和错误约束。生成同源查询参数登记表。Go 测试用锁定的 JSON Schema 校验库逐次检查集成请求、实际响应和授权错误。先发现文件列表不能与文件详情共用清单字段，再复现审计日期过滤无结果。改为在范围时区分别换算两个当地午夜，覆盖跨日边界。拒绝重复范围、重复分页参数、损坏的编码和未登记参数。make test-api 全部通过，独立 PostgreSQL 集成耗时 99.912 秒，make test-stack 核对双版、双回执，11 份日志共 285 行。见 results/full/schema-*.txt、query-red.txt。
- 2026-12-27 P05、P13、P14、P18、P23、P26 新增迁移 014。分段登记首次发布的差异身份，按业务日原子更新发布、关闭与重开统计。新增恢复核对视图及篡改拒绝测试，拒绝把未通过复核的旧尝试计入当前结果。10 万条差异对照，批准后首页请求 175.70 ms 降至 8.43 ms。见 results/full/published-small-{1,2}.txt。开始 150 万条发布与更正压测。
- 2026-12-27 P05、P30 `make dictionary` 从真实 PG16 空库生成 [41 张表、3 个视图、315 个字段](data-dictionary.md)。每次 verify-local 都检查字段与迁移摘要。测试运行中改动了 ops/test-db.sh，原脚本读偏移不匹配导致命令退出 127。停止编辑后重跑 make check-dictionary test-ops test-db，32 个运维用例、多连接与竞态测试全部通过。见 results/full/{dictionary-red,tally-red,tally-first,tally-3,tally-db,tally-db2}.txt。
- 2026-12-27 P13、P14、P26 make test-published 完整两版共 600 万行。首版 150 万条差异，独立审批请求 171.46 ms，首页 7.86 ms，首次翻页 11.82 ms。第二版全部相符，旧差异转消失待复核、确认一条后未结数为 1499999。无投递或发件，10 个日志文件 130 行核验通过。仅验证发布与差异工作台，见 [实测表](../tests/bench/README.md)。
- 2026-12-27 P16、P17、P18、P26、P30 递归检查传给页面的 JSON、ZIP 四个成员、会话材料与普通日志。先修正 204 空响应和浏览器载入未结束时的读取错误，再修正验收进程错误丢弃本地 Chromium 路径。隔离重跑 20261227T121004.302515Z-dd1f1d47 用时 31.545 秒，135 个 JSON、12 次登录 Cookie、8 个 ZIP 成员、11 份日志 286 行，注销后拒用、越权下载拒绝。A17 技术实测 PASS，独立核验 BLOCKED。保留最初失败 20261227T120928.356046Z-88c82997，10 项验收生成器测试通过。见 results/full/{canary-*,technical-*,ce-diagnostic}.txt 与 acceptance-results.md。
- 2026-12-27 P05、P21、P23 以 1920c2f 构建 lab.11，覆盖 014 迁移、JSP、监控、全备及 WAL 定点恢复 recon_20261227T121232Z。离线重建两个 Go 程序和 WAR 字节一致，见 [构建与恢复](results/full/lab11-images-rebuild.txt)。P26 隔离 QEMU 纯软件仿真压测中，首轮全差异已超预算，保留原阈值等候完整结果。
- 2026-12-27 P04、P09、P18–P21、P24、P25 新增 tests/lab 工程复测入口。test-lab-media 对 lab.11 实际制盘，复核 Fedora 摘要、独立回环和时钟、七盘 UUID、证书与临时账号，4 项保护测试和 ShellCheck 通过，见 [制盘记录](results/full/lab11-test-media.txt)。32 项运维回归通过。test-lab 与 test-lab-reboot 待当前压测完成后用候选包执行，不将制盘结果计为空机通过。
- 2026-12-27 P05、P21、P22、P25 迁移使用独立事务时限，保留锁等待及业务连接时限，按 Job UID 检查，迁移后重新校验授权窗口。make test-history 载入 1500001 个已发布差异身份、失租尝试、重复项和待审批记录，第 012 到 014 版耗时 2.772 秒，历史数量、视图可见性、会话超时复原和重复迁移通过，见 [历史库回归](results/full/history-large.txt)。原版本升级冲突与回滚测试通过。隔离 K3s 首次按推测名称查找升级任务，未找到时拒绝继续。复测按实际动态名称、首装名称均通过，非迁移任务被拒绝，见[原始命令结果](results/full/migration-wait.txt)。[lab.11 标准监控](results/full/lab11-monitoring.txt)通过六条规则、API 缺失时触发和启动后解除，以及数据库定点恢复。
- 2026-12-27 P14、P16、P26 查实稀疏原因查询先按主键倒扫，改为同一快照内探查后择路。对更正后无差异的业务日，待处理和重开筛选利用人工事件定位。150 万条时空原因从 3754.77 降至 13.03 ms，二版待处理和重开空查询分别 12.53 和 12.60 ms。跨 1025 条连续翻 23 页，复查退回、重开和组合筛选。make test-published-small、test-published、test-standalone、test-cases 通过，保留[历轮明细](../tests/bench/README.md)。
- 2026-12-27 P25、P26 新增逐日容量观测日志，记录齐件、分段进度、内存、磁盘、门户延迟、首次读到候选和核验结论。异常只写类别，不写命令原文。日结果和汇总以独占硬链接原子发布，旧证据不会被覆盖。模拟超时、实际 SIGKILL 测试子进程、无效浮点与同名重入均保留正确边界，34 项运维测试通过，见[回归记录](results/full/test-journal.txt)。cold3 在测程序仍为原 lab.9，未热替换。
- 2026-12-27 P19、P20、P23、P26 新增 tests/bench/release_load.py。首次发现 Podman 无法设置 tmpfs uid，改为各容器独占的粘滞位临时目录。make test-release-check VERSION=1.0.0-lab.11 实测发行镜像、只读文件系统、实际 UID 与 cgroup v2、无外网、迁移、激活、双人 HTTPS 日历、扫描及全备。退出时再次核对五个服务资源与 OOM。见[启动记录](results/full/compact-boot.txt)、[34 项运维检查](results/full/ops-release.txt)。独立客机压测结束后执行五轮完整原生负载。
- 2026-12-27 P06–P08、P16、P25 实库复现半到件后日历休市再开市，已验收 A 仍停用，B 入库后无批次。改为首批入队前同步两侧规则和到期时间，保留校验状态。另复现 DST 切换日跨日时限提前 1 小时，以及补跑预览接受非标准日期。按当地日期先定次日、再独立定位时刻，拒绝不存在或重叠的时刻、年份 0000 与非约定写法。保留[失败](results/full/cal-revision-red.txt)、[只读制品清理](results/full/cal-revision-cleanup.txt)、[日期](results/full/cal-replay-red2.txt)和[时钟](results/full/walltime-red.txt)记录。make test-calendar-revision 和[时区与接入](results/full/walltime-green.txt)通过。make test-db test-stack 通过，独立 PG 集成 111.505 秒，浏览器检查 12 个视图、137 个 JSON、双签收和 289 行日志，见[全链回归](results/full/cal-all-green.txt)。
- 2026-12-27 P06、P08、P09、P13、P16、P25、P27–P29 新增 make test-input-versions。复现[负金额新到件隔离后旧候选获批](results/full/input-red.txt)。改为同日控制锁内先找两侧更正链最新文件，再核验两侧状态。已隔离版本阻止回用旧输入，申请和批准重新校验快照和更正规则，迟发现的旧版重复键保留新版有效状态。见[跨六次修订的回归](results/full/input-race.txt)。影子测试增加撤回和未入队的隔离更正，复现[五天仍全部计入](results/full/shadow-stale-red.txt)，修复后只剩三天有效记录，现场核验拒绝测试基线。[make test-shadow test-ops](results/full/shadow-stale-green.txt)和[make test-standalone test-db](results/full/input-all-green.txt)通过。独立数据库竞态测试 131.193 秒。合成影子数据仍只计入自动化测试。
