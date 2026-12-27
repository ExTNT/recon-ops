# 开发与续做记录

状态只描述工程进度。正式验收见 docs/acceptance.md。重入先复测失败项。

|编号|任务|状态|主要文件|命令|结果与证据|阻塞与下一步|
|---|---|---|---|---|---|---|
|P01|单机基础|VERIFIED|`Makefile`、`go.mod`、`ops/preflight.sh`、`docs/host-inventory.md`|`make doctor`|开发可继续 results/doctor.txt|缺 K3s 与独立介质|
|P02|业务约定|VERIFIED|`contracts/manifest.schema.json`、`contracts/trades-v1.md`、`tests/fixtures/`、`internal/domain/`|`make test-contract`|通过 results/core.txt 与 A10.json|继续压力及中断回归|
|P03|运行边界|IMPLEMENTED|`configs/schema/`、`docs/operations-boundary.md`、`internal/config/`|`make test-config`|真实 PG 串行通过 results/chain-1.txt|待多连接与隔离机复测|
|P04|持久化|IMPLEMENTED|`deploy/storage/`、`ops/check-volumes.sh`、`internal/storage/`|`make test-storage`|临时目录通过 results/unit.txt|待实机独立卷与故障演练|
|P05|数据库迁移|IMPLEMENTED|`db/migrations/`、`internal/store/pg/`、`cmd/recon/migrate.go`|`make test-db`|SQL 和重复迁移通过 results/db.txt|监听受限，待上版兼容演练|
|P06|同机接入|IMPLEMENTED|`internal/ingest/`、`tests/integration/ingest/`|`make test-ingest`|真实 PG 串行通过 results/chain-1.txt|待多连接与隔离机复测|
|P07|交易日历|IMPLEMENTED|`internal/calendar/`、`tests/fixtures/calendar/`|`make test-calendar`|真实 PG 串行通过 results/chain-1.txt|待多连接与隔离机复测|
|P08|调度与巡检|IMPLEMENTED|`internal/schedule/scan.go`、`internal/alerts/`、`cmd/recon/scan.go`|`make test-scan`|真实 PG 串行通过 results/chain-1.txt|待多连接与隔离机复测|
|P09|租约接管|IMPLEMENTED|`internal/schedule/lease.go`、`internal/schedule/replay.go`、`internal/app/worker.go`|`make test-lease`|真实 PG 串行通过 results/chain-1.txt|待多连接与隔离机复测|
|P10|文件处理|VERIFIED|`internal/reconcile/parser.go`、`sort.go`、`merge.go`、`cmd/recon/check.go`|`make test-parser`|通过 results/core.txt 与 A10.json|继续压力及中断回归|
|P11|逐笔对账|VERIFIED|`internal/reconcile/match.go`、`internal/reconcile/diff.go`、`tests/golden/`|`make test-match`|通过 results/core.txt 与 A10.json|继续压力及中断回归|
|P12|守恒校验|VERIFIED|`internal/reconcile/control.go`、`internal/reconcile/summary.go`|`make test-core`|通过 results/core.txt 与 A10.json|继续压力及中断回归|
|P13|报告版本|IMPLEMENTED|`internal/report/`、`internal/publish/`、`tests/integration/publish/`|`make test-publish`|真实 PG 串行通过 results/chain-1.txt|待多连接与隔离机复测|
|P14|差异处置|IMPLEMENTED|`internal/cases/`、`db/queries/cases/`|`make test-cases`|真实 PG 串行通过 results/chain-1.txt|待多连接与隔离机复测|
|P15|回执管理|IMPLEMENTED|`internal/delivery/`、`cmd/recon/dispatch.go`|`make test-delivery`|真实 PG 串行通过 results/chain-1.txt|待多连接与隔离机复测|
|P16|Go API|IMPLEMENTED|`contracts/openapi.yaml`、`internal/httpapi/`、`tests/contract/`|`make test-api`|真实 PG 串行通过 results/chain-1.txt|待多连接与隔离机复测|
|P17|身份权限|IMPLEMENTED|`internal/auth/`、`internal/audit/`、`docs/rbac.md`、`tests/security/`|`make test-auth`|真实 PG 串行通过 results/chain-1.txt|待多连接与隔离机复测|
|P18|运维门户|IMPLEMENTED|`portal/pom.xml`、`portal/src/`、`tests/e2e/`|`make test-portal`|本地编译 WAR，见 portal.md|待 JDK17 Maven 与浏览器|
|P19|单节点 K3s|IMPLEMENTED|`deploy/k3s/base/`、`deploy/k3s/overlays/`、`deploy/images/`、`ops/install.sh`|`make test-deploy`|本地脚本和静态检查|待现场对应场景验收|
|P20|入口联调|IMPLEMENTED|`deploy/nginx/`、`ops/render-nginx.sh`、`ops/verify.sh`|`make test-entry`|本地脚本和静态检查|待现场对应场景验收|
|P21|离线发布|IN_PROGRESS|`ops/build-release.sh`、`ops/upgrade.sh`、`ops/rollback.sh`、`deploy/versions.lock`|`make verify-offline`|完善验证与交付|查看 acceptance.md|
|P22|监控|IMPLEMENTED|`deploy/systemd/`、`deploy/monitoring/`、`ops/watchdog.sh`、`runbooks/alerts.md`|`make test-alerts`|本地脚本和静态检查|待现场对应场景验收|
|P23|备份|IMPLEMENTED|`deploy/backup/`、`ops/backup.sh`、`ops/check-backup.sh`、`runbooks/backup.md`|`make test-backup`|本地脚本和静态检查|待现场对应场景验收|
|P24|重启恢复|IMPLEMENTED|`ops/recover-boot.sh`、`ops/restore-isolated.sh`、`runbooks/recovery.md`|`make drill-restore`|本地脚本和静态检查|待现场对应场景验收|
|P25|故障测试|IN_PROGRESS|`tests/fault/`、`runbooks/failures.md`|`make test-fault`|完善验证与交付|查看 acceptance.md|
|P26|性能与权限|IN_PROGRESS|`tests/perf/`、`tests/security/`、`ops/capacity.sh`|`make qualify`|完善验证与交付|查看 acceptance.md|
|P27|开始影子运行|IMPLEMENTED|`ops/shadow.sh`、`docs/shadow/baseline.md`|`make shadow-check`|本地脚本和静态检查|待现场对应场景验收|
|P28|影子核对|IMPLEMENTED|`ops/compare-shadow.sh`、`docs/shadow/ledger.csv`|`make shadow-verify`|本地脚本和静态检查|待现场对应场景验收|
|P29|切换与回退|IMPLEMENTED|`ops/cutover.sh`、`runbooks/change.md`、`runbooks/rollback.md`|`make drill-cutover`|本地脚本和静态检查|待现场对应场景验收|
|P30|交接|IN_PROGRESS|`README.md`、`runbooks/handover.md`、`docs/acceptance.md`、`docs/known-limitations.md`|`make handover-check`|完善验证与交付|查看 acceptance.md|

## 执行日志

- 2026-12-27 读取计划全文。空工程，Fedora 44 WSL，Go 1.26.12，JRE 25，PostgreSQL 16.15。缺 Maven、JDK 17、K3s、独立介质。默认 .git 只读，隔离 Git 工作树。Go 依赖由本机模块缓存导入。
- 2026-12-27 先跑配置、文件与迁移失败用例，再实现校验。见 results/*-red.txt。已用 PG16 单用户进程在独立目录串行执行空库升级、重跑、接入、过期接管、候选、独立发布、签收、B 更正、回执重放及权限拒绝。套接字启动失败见 results/socket.txt。修正单用户测试退出清理误调用 pg_ctl 的问题。完整 20 连接测试保留在 make test-db。
