# 单机日终对账验收报告

版本 1.0.0-rc.1　·　2026-12-27　·　开发机 Fedora 44 WSL2 amd64　·　仅合成数据

|判定层级|结论|边界|
|---|---|---|
|工程实现|已交付可编译源码、工程组件和运行手册，完整发行构建受阻|P01–P30 的文件、命令、结果和缺项见[开发记录](progress.md)。正式工具链构建和现场演练待完成。|
|目标主机部署|BLOCKED|未指定专用主机，没有执行实际首装、升级、重启、异盘恢复或正式投递。|
|生产准入|BLOCKED|11 项验收缺证，V01–V07 均未完成现场闭环，未取得业务及运维签字。保持正式范围停用。|

## 验收结果

**15 个 PASS，11 个 BLOCKED，0 个 FAIL，0 个 NOT_RUN。** 统计对象是 A01–A26 最近一次运行。历史研发失败和严格构建失败均保留，不能用单项汇总代替完整验证。逐条环境、运行号见[自动生成记录](acceptance-results.md)，逐条命令与断言见[验收索引](../tests/acceptance/index.yaml)，原始执行顺序见[运行日志](results/acceptance-final.txt)。

|场景|状态|依据和边界|
|---|---|---|
|A01–A06|PASS|PostgreSQL 16 临时单用户库。休市、跨日、缺件、零成交、分片、非法与重复键、历史原件、停机 100 天后的补建和告警去重。|
|A07、A08|BLOCKED|[数据库监听失败](results/verify.txt)。串行实测过期、接管和旧令牌拒绝。仍需两个后端、20 个领取者及扫描和人工补跑重合。|
|A09–A11|PASS|本机编译程序与正式引擎。乱序、抵消、单边、跨币种与分证券守恒，见[引擎用例](results/local-final.txt)。|
|A12–A16|PASS|真实单用户库及 Go HTTP 处理器。故障重试、审批、更正、旧意见与回执保留、权限及拒绝审计。断开下载后的首次签收被拒绝，完成后可独立签收。|
|A17–A20|BLOCKED|分别缺人工脱敏检查、空缓存断网安装及浏览器链路、上一发行版本和目标主机完整压测。|
|A21|PASS|业务临盘配额限为 1 字节触发 RESOURCE_LIMIT 和告警。恢复到 64 MiB 后同批新尝试成功，原件和当前报告仍在。没有填满主机磁盘。|
|A22–A26|BLOCKED|依次缺重启计时、异盘恢复、五个连续有效日独立对照、获批切换回撤和独立交接。具体入口见[未闭事项](known-limitations.md)。|

现场核对只生成待办清单。索引中的 NOT_RUN 是新环境的初值。受控证据目录独立存放，按运行号保留 result.json、命令、输入或源码摘要、断言及证据摘要。make acceptance-report 检查通过记录的执行、复核及附件完整性。不得把人工勾选或脚本预检替代现场签收。

## 关键业务结果

1. 用编译产物执行下列命令。[实测 JSON](results/A10.json) 中 A、B 各 2 笔，合计均为 30000 分。T001/01 相差 −1000 分，T002/01 相差 +1000 分。结果 DIFF，匹配 0，差异 2，单边均 0，守恒通过，退出 0。输入错误、资源限制、被破坏的排序块分别返回 2、3、4。
2. [数据库工作流](../tests/integration/workflow_test.go) 创建隔离目录及数据库，执行全量迁移、独立账号初始化、规则提交与复核、原件归档、扫描与领取。首版经独立批准后可下载签收。仅上传 B 更正数据时不排新批，完成清单后生成修订 2。审批前指针仍为 1，审批后修订 2 为 MATCHED。重放旧审批未改回 1。旧差异及回执保留，差异消失和复发均可追溯。
3. [故障回归](results/fault-final.txt) 另测了排序和分段输出时终止子进程、重试隔离、发布指针切换事务在提交前强制回滚、重复回执、撤回、跨版本迁移失败回滚及摘要漂移。下载事件过早入库的问题见[失败记录](results/download-red.txt)和[修复复测](results/download.txt)。[恢复回归](results/recovery-2.txt)另验证发件连续四次无法读取制品后转 UNKNOWN，错误核实和提前解冻被拒绝，复核后仅原队列项继续。尚需现场断电、旧进程复活、更正签收并发及实际网络中断验证。

```bash
make build
bin/recon check --scope TEST01 --business-date 2026-12-18 --input tests/fixtures/offset
make test-sql test-standalone test-fault
make acceptance CASE=A10
make acceptance-report
```

## 工具链与部署证据

- [开发机盘点](host-inventory.md)及[运行边界](operations-boundary.md)。Go 依赖已 vendor。单用户测试通过私有进程流驱动真实 PostgreSQL 16.15，生产程序使用 pgx。协议、并发和监听边界见[决策记录](decisions/001-single-host.md)。
- [make verify-local](results/local-final.txt)、[开启竞态检测的数据库链](results/race-final.txt)、[make test-fault](results/fault-final.txt)通过。覆盖 SQL 迁移 001–012、角色、约束、临时库、合约、Go 竞态及 vet、ShellCheck、37 个 compact 资源、41 个 standard 资源、告警和备份脚本。内部脚本指出 TCP 未能绑定，入口验收单独受阻。
- [工程 WAR](results/portal-final.txt)由 OpenJDK 25 编译器使用 Java 17 目标构建。六组脚本测试、38 条网关映射和内存容器检查通过。Tomcat 10.1 及隔离浏览器尚未验证。
- [make verify](results/verify.txt)在启动独立 PostgreSQL 服务时退出非零。[正式构建与现场入口](results/blocked.txt)按缺项拒绝执行。make handover-local 只验证文档存在，[独立签收](results/handover.txt)仍受阻。
- 完整发行包须按[安装手册](../runbooks/install.md)从受信离线依赖生成。当前工程包内有 Go 源码、Java 工程、静态程序、Go OCI 镜像、开发 WAR、SQL、清单、脚本、测试、手册、物料摘要和逐项校验和。工程包没有正式 version 标记，不能执行首装。[工程包解包验证](results/components.txt)复跑了清单校验、A10、禁用下载的 Go 重建比对、迁移及业务链。

## 性能与后续

三轮纯核算每轮两侧共 300 万行、12 片、150 万处差异，耗时 9.274、9.224、9.322 秒，最慢轮 321789 行/秒。见[原始测量](../tests/perf/six-parts.ndjson)。另在单用户临时库执行三轮 1% 差异链路，每轮落库 15000 条差异，齐件至候选可查分别 9.173、9.072、9.093 秒。最慢轮扫描 1965 毫秒、Worker 7207 毫秒，WAL 增量 27034744 字节。

**全差异写库**　当前分段写入实现三轮齐件至候选可查分别为 78.227、77.890、76.993 秒，每轮实际写入 150 万条差异。最慢为第 1 轮，扫描和排队 2020 毫秒，Worker 76206 毫秒。三轮均通过守恒检查。见[逐轮资源与执行计划](../tests/bench/full-stage.ndjson)。

详见[测量方法与分项记录](../tests/bench/README.md)。开发机测试直接触发扫描，不含定时等待、容器开销、目标机并发与真实连续归档。A20 仍需隔离机运行 make qualify。关闭顺序及责任人见[限制清单](known-limitations.md)、[变更演练记录](changes.md)和[交接手册](../runbooks/handover.md)。
