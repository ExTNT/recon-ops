# 单机证券日终对账平台

系统核对 A、B 两侧独立导出的成交明细。逐笔识别同键差异和单边记录，分币种及证券检查守恒。经独立复核后才发布，领取和签收分别留痕。更正使用新修订，历史报告与回执保留。系统没有写回上游、交易或资金操作接口。

**工程交付版 1.0.0-rc.4**　P01–P30 已完成工程核验，A01–A26 均有[按版本登记的实测结果](docs/results/tested-1.0.0-rc.4.json)。交付源码、单机离线安装包、运维手册和工程验收记录。本次免做目标主机部署、独立物理介质演练、五个真实业务日的影子核对及独立人工签收。正式输出保持停用。[验收报告](docs/acceptance.md#本次工程交付范围)区分工程实测与生产准入。

## 从交付包开始

|要做的事|从这里开始|
|---|---|
|核对收到的文件和版本|按[离线接收核对单](runbooks/receive.md)核对传输包和内层清单，使用随附的 Git 历史在空目录复核。|
|查看工程完成情况|[工单台账](docs/progress.md)按 P01–P30 列出实现和证据。[验收矩阵](docs/acceptance.md#验收矩阵)列出 A01–A26 的结果与免做事项。|
|准备单机安装|先读[安装手册](runbooks/install.md)，核对配置、磁盘、时间和证书，再从 `recon-ops` 发行目录执行预检。|
|学习日终操作|从[六页门户操作实录](docs/guide/shift.md)查看一笔差异从发现、更正到交班的处理过程。|
|排查故障与评估恢复能力|结合[故障处置](runbooks/failures.md)、[隔离演练记录](docs/lab-validation.md)和[上线前限制](docs/known-limitations.md)区分工程实测与现场条件。|

发行目录保存构建时的说明。随交付的源码仓库另含制盘后取得的各项测量、最终验收报告和交接记录。

## 本地复现

已有交付包时先[离线核对工程测试](runbooks/receive.md#复算本次工程测试覆盖)。开发续做时先[按版本查完成记录](docs/commands.md#按版本复用已完成的测试)。下列命令供首次复现和补测使用。

Linux amd64，Go 1.26.0 及以上，Python 3.11 及以上。发布锁定版本见 [版本约束](deploy/versions.lock)。Go 依赖随源码放在 vendor 目录，Make 默认使用本机工具链，可离线编译。只读检查、解析和核算不需要集群。

```bash
make help
make doctor
make test-contract test-core build
bin/recon check --scope TEST01 --business-date 2026-12-18 --input tests/fixtures/offset
```

两边各两笔，金额总计均为 30000 分。预期输出 DIFF、两条金额差异、守恒通过，程序退出 0。金额、数量和明细编号在系统边界按字符串传递。查看真实输入时优先使用 `--summary-only`，不要将交易明细写进普通日志。

单用户集成测试需普通用户、PostgreSQL 16、Go 和 Python。测试创建私有临时目录，结束后只回收本次实例。

```bash
make test-sql test-standalone
```

故障和并发测试还需 C 编译器、可用的 Unix 套接字和本机回环，以及允许普通用户使用的用户与挂载命名空间。离线验证门户时将 `RECON_MAVEN_REPO` 指向解包后的 Maven 仓库。命令将校验锁定的依赖并用临时仓库执行离线构建。

```bash
make test-fault
make acceptance CASE=A10
make acceptance-report
```

`make verify-local` 增加 Go 竞态、静态检查、门户脚本、运维回归。完整验证 `make verify` 还需本地套接字、JDK 17、Maven 及其依赖。`make test-stack` 在私有临时目录执行 HTTPS 浏览器链，已安装系统的 `make test-e2e` 仅对明确标记的隔离机执行。命令、权限和产物见 [命令说明](docs/commands.md)。

## 安装与使用

1. 先通过独立渠道核对发行摘要，再在专用主机解开 `recon-ops-1.0.0-rc.4-linux-amd64.tar.gz`，从解包目录执行 `sha256sum -c CHECKSUMS`。按[安装手册](runbooks/install.md)准备证书、授时、卷和变更记录。只有重新制作发行介质时才需要构建机。
2. 完整发行包在单台 Fedora 44 amd64 主机上离线安装。先执行 `ops/install.sh` 只读预检，确认实例、独立介质、空数据目录和证书后才可显式初始化。禁止在已有集群上运行首装。首次安装保持调度、Worker 和发件关闭。
3. 通过[身份手册](docs/rbac.md)交接独立凭据。访问本机 `https://127.0.0.1:8443/ops/`，由管理员录入版本化配置、另一位复核人批准。未经确认的正式范围停用。合成数据只供 TEST 范围使用。参照[门户手册](docs/portal.md)和[状态迁移](docs/state-transitions.md)操作。
4. 故障处置按[告警](runbooks/alerts.md)、[失败定位](runbooks/failures.md)、[备份](runbooks/backup.md)、[恢复](runbooks/recovery.md)执行。变更前核对[影子运行](docs/shadow/baseline.md)、[切换](runbooks/change.md)、[回退](runbooks/rollback.md)和[交接](runbooks/handover.md)。

## 工程导航

- 在工程源码根目录执行 `make check-plan`，核对[工单进度](docs/progress.md)与[路径映射](docs/decisions/001-single-host.md#开发计划的路径映射)。实际通过情况另见验收报告。
- [输入协议](contracts/trades-v1.md)、[清单约束](contracts/manifest.schema.json)、[内部 API](contracts/openapi.yaml)、[数据库字段字典](docs/data-dictionary.md)、[引擎测试](docs/engine.md)
- [运行边界](docs/operations-boundary.md)、[结构决策](docs/decisions/001-single-host.md)、[开发机盘点](docs/host-inventory.md)
- [验收索引](tests/acceptance/index.yaml)、[自动汇总](docs/acceptance-results.md)、[变更演练记录](docs/changes.md)

仓库只放合成输入及脱敏记录。任何正式口令、私钥和客户数据都不得打入源码、镜像或 Git 历史。

## 交付物校验

收到整套 `recon-transfer-1.0.0-rc.4-linux-amd64.tar` 时先[确认传输包](runbooks/receive.md#收到单个传输包时)。解开后，从 `RECEIPT.md` 查看本次接收核对结果。安装包、离线依赖、工程源码、回退材料和验收索引均在同级的交付子目录中。

按[离线接收清单](runbooks/receive.md)核对 `dist/recon-delivery-版本-linux-amd64/`。从独立渠道取得并核对 SHA256SUMS 自身的摘要，再在该目录执行 `sha256sum -c SHA256SUMS`。交付目录内有当前与回退发行包、源码与工程制品、离线 Maven 依赖、Git 历史、验收汇总和脱敏索引。`make verify-delivery` 还会在私有临时目录核对各包之间的对应关系。

`recon-evidence-*.tar.gz` 只含可公开的五份索引文件。接收方按[索引复核步骤](runbooks/handover.md#导出和复核验收索引)执行 `make verify-evidence`。`make acceptance-report` 从执行机的 `evidence/` 读取受控原始记录，空目录重算会得到未执行状态。复测前请保留收到的汇总和索引。

将工程包及同名 .sha256 放在源码树的 dist 目录，运行 `make verify-components`。脚本在独立临时目录检查完整清单、镜像、WAR 和 A10 结果，以禁用下载的 Go 工具链重建静态程序并比对字节，再运行真实 PostgreSQL 16 串行工作流。仅运行来自受信来源的包，交付摘要须经独立渠道核对。
