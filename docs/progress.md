# 开发与续做记录

状态只描述工程进度。正式验收见 docs/acceptance.md。重入先复测失败项。

|编号|任务|状态|主要文件|命令|结果与证据|阻塞与下一步|
|---|---|---|---|---|---|---|
|P01|单机基础|VERIFIED|`Makefile`、`go.mod`、`ops/preflight.sh`、`docs/host-inventory.md`|`make doctor`|开发可继续 results/doctor.txt|缺 K3s 与独立介质|
|P02|业务约定|VERIFIED|`contracts/manifest.schema.json`、`contracts/trades-v1.md`、`tests/fixtures/`、`internal/domain/`|`make test-contract`|通过 results/core.txt 与 A10.json|继续压力及中断回归|
|P03|运行边界|IN_PROGRESS|`configs/schema/`、`docs/operations-boundary.md`、`internal/config/`|`make test-config`|单元通过 results/unit.txt|复测数据库及挂载|
|P04|持久化|IN_PROGRESS|`deploy/storage/`、`ops/check-volumes.sh`、`internal/storage/`|`make test-storage`|单元通过 results/unit.txt|复测数据库及挂载|
|P05|数据库迁移|IN_PROGRESS|`db/migrations/`、`internal/store/pg/`、`cmd/recon/migrate.go`|`make test-db`|单用户模式通过 results/db.txt|绑定被拒 results/socket.txt，待多连接|
|P06|同机接入|IN_PROGRESS|`internal/ingest/`、`tests/integration/ingest/`|`make test-ingest`|数据库与契约已建|验证实际交易链|
|P07|交易日历|IN_PROGRESS|`internal/calendar/`、`tests/fixtures/calendar/`|`make test-calendar`|单元通过 results/unit.txt|复测数据库及挂载|
|P08|调度与巡检|IN_PROGRESS|`internal/schedule/scan.go`、`internal/alerts/`、`cmd/recon/scan.go`|`make test-scan`|数据库与契约已建|验证实际交易链|
|P09|租约接管|IN_PROGRESS|`internal/schedule/lease.go`、`internal/schedule/replay.go`、`internal/app/worker.go`|`make test-lease`|数据库与契约已建|验证实际交易链|
|P10|文件处理|VERIFIED|`internal/reconcile/parser.go`、`sort.go`、`merge.go`、`cmd/recon/check.go`|`make test-parser`|通过 results/core.txt 与 A10.json|继续压力及中断回归|
|P11|逐笔对账|VERIFIED|`internal/reconcile/match.go`、`internal/reconcile/diff.go`、`tests/golden/`|`make test-match`|通过 results/core.txt 与 A10.json|继续压力及中断回归|
|P12|守恒校验|VERIFIED|`internal/reconcile/control.go`、`internal/reconcile/summary.go`|`make test-core`|通过 results/core.txt 与 A10.json|继续压力及中断回归|
|P13|报告版本|IN_PROGRESS|`internal/report/`、`internal/publish/`、`tests/integration/publish/`|`make test-publish`|数据库与契约已建|验证实际交易链|
|P14|差异处置|IN_PROGRESS|`internal/cases/`、`db/queries/cases/`|`make test-cases`|数据库与契约已建|验证实际交易链|
|P15|回执管理|IN_PROGRESS|`internal/delivery/`、`cmd/recon/dispatch.go`|`make test-delivery`|数据库与契约已建|验证实际交易链|
|P16|Go API|IN_PROGRESS|`contracts/openapi.yaml`、`internal/httpapi/`、`tests/contract/`|`make test-api`|数据库与契约已建|验证实际交易链|
|P17|身份权限|IN_PROGRESS|`internal/auth/`、`internal/audit/`、`docs/rbac.md`、`tests/security/`|`make test-auth`|数据库与契约已建|验证实际交易链|
|P18|运维门户|IN_PROGRESS|`portal/pom.xml`、`portal/src/`、`tests/e2e/`|`make test-portal`|开发中|执行模块回归|
|P19|单节点 K3s|IN_PROGRESS|`deploy/k3s/base/`、`deploy/k3s/overlays/`、`deploy/images/`、`ops/install.sh`|`make test-deploy`|开发中|执行模块回归|
|P20|入口联调|TODO|`deploy/nginx/`、`ops/render-nginx.sh`、`ops/verify.sh`|`make test-entry`|待测|按依赖验证|
|P21|离线发布|TODO|`ops/build-release.sh`、`ops/upgrade.sh`、`ops/rollback.sh`、`deploy/versions.lock`|`make verify-offline`|待测|按依赖验证|
|P22|监控|TODO|`deploy/systemd/`、`deploy/monitoring/`、`ops/watchdog.sh`、`runbooks/alerts.md`|`make test-alerts`|待测|按依赖验证|
|P23|备份|TODO|`deploy/backup/`、`ops/backup.sh`、`ops/check-backup.sh`、`runbooks/backup.md`|`make test-backup`|待测|按依赖验证|
|P24|重启恢复|TODO|`ops/recover-boot.sh`、`ops/restore-isolated.sh`、`runbooks/recovery.md`|`make drill-restore`|待测|按依赖验证|
|P25|故障测试|TODO|`tests/fault/`、`runbooks/failures.md`|`make test-fault`|待测|按依赖验证|
|P26|性能与权限|TODO|`tests/perf/`、`tests/security/`、`ops/capacity.sh`|`make qualify`|待测|按依赖验证|
|P27|开始影子运行|TODO|`ops/shadow.sh`、`docs/shadow/baseline.md`|`make shadow-check`|待测|按依赖验证|
|P28|影子核对|TODO|`ops/compare-shadow.sh`、`docs/shadow/ledger.csv`|`make shadow-verify`|待测|按依赖验证|
|P29|切换与回退|TODO|`ops/cutover.sh`、`runbooks/change.md`、`runbooks/rollback.md`|`make drill-cutover`|待测|按依赖验证|
|P30|交接|TODO|`README.md`、`runbooks/handover.md`、`docs/acceptance.md`、`docs/known-limitations.md`|`make handover-check`|待测|按依赖验证|

## 执行日志

- 2026-12-27 读取计划全文。空工程，Fedora 44 WSL，Go 1.26.12，JRE 25，PostgreSQL 16.15。缺 Maven、JDK 17、K3s、独立介质。默认 .git 只读，隔离 Git 工作树。Go 依赖由本机模块缓存导入。
