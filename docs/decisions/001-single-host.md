# 001 单机边界与恢复依据

采用 Go 模块化单进程二进制，按模式启动。PostgreSQL 16 是业务权威来源。K3s SQLite 保存集群状态，两者按不同备份链恢复。门户只通过内网 API 读取业务。宿主机负责 TLS、挂载依赖和独立巡检。原件、报告、数据库、排序临盘与备份独立配置。云服务不在运行依赖内。

## 代码位置

|计划中的责任|实际实现|
|---|---|
|migrate、scan、dispatch 等命令|cmd/recon/main.go，服务循环在 internal/app/service.go|
|数据库、审计、告警|internal/store/pg/db.go 的事务及同事务事件函数，迁移由 db/migrations.go 嵌入|
|差异查询、差异处置|db/migrations/008_case_visibility.sql、internal/cases、internal/httpapi/query.go|
|接入、调度、计算、封存|internal/ingest、internal/calendar、internal/schedule、internal/app/worker.go、internal/reconcile、internal/report|
|审批、投递、身份和探针|internal/publish、internal/delivery、internal/auth、internal/metrics、internal/httpapi|
|收件及发布集成测试|internal/ingest/database_test.go、tests/integration/workflow_test.go|
|各模块 make 入口|Makefile 引入 engine.mk、portal.mk 和 ops.mk|

### 开发计划的路径映射

工程源码包含[完整计划](../../单机证券日终对账平台_Codex生产级详细开发计划.md)。下表列出文件简称、共用入口及按业务包合并的实现。收到部署介质时，可从工程组件包或 Git 副本查阅代码。

|工单|计划路径|实际路径|查找内容|
|---|---|---|---|
|P05|`cmd/recon/migrate.go`|`cmd/recon/main.go`、`internal/store/pg/db.go`、`db/migrations.go`|migrate 子命令、Migrate 事务和嵌入式迁移|
|P06|`tests/integration/ingest/`|`internal/ingest/database_test.go`、`tests/integration/input_progress_test.go`、`tests/integration/input_versions_test.go`|拒收、分片进度和版本链|
|P08|`internal/alerts/`|`internal/store/pg/db.go`、`internal/schedule/watch.go`、`internal/httpapi/alert.go`|Alert 落库、巡检及认领和恢复|
|P08|`cmd/recon/scan.go`|`cmd/recon/main.go`、`internal/schedule/scan.go`|scan 子命令和业务日扫描|
|P10|`sort.go`|`internal/reconcile/sort.go`|受内存及临盘约束的排序|
|P10|`merge.go`|`internal/reconcile/merge.go`|归并和重复校验|
|P13|`tests/integration/publish/`|`tests/integration/workflow_test.go`、`tests/integration/recovery_test.go`、`tests/integration/publication_crash_test.go`|审批竞争、指针切换、停库和响应丢失|
|P14|`db/queries/cases/`|`internal/cases/cases.go`、`internal/httpapi/query.go`、`db/migrations/008_case_visibility.sql`、`db/migrations/018_case_transitions.sql`|查询、处置、可见范围和事件约束|
|P15|`cmd/recon/dispatch.go`|`cmd/recon/main.go`、`internal/app/service.go`、`internal/delivery/delivery.go`|dispatch 子命令、服务循环及投递事务|
|P17|`internal/audit/`|`internal/store/pg/db.go`、`internal/httpapi/server.go`、`internal/httpapi/query.go`|同事务 Audit、拒绝事件和审计检索|

差异身份和每次出现预先按尝试建索引。对外读取通过已发布报告关联，未批准尝试不能出现在正式工作台。审批事务切换控制指针和发件记录，避免在审批窗口复制明细。下载先校验封存文件及摘要，复核授权后从已经打开的文件描述符发出 ZIP。分别记录传输开始与完成，服务端完成仍不能证明浏览器收到全部字节，接收人还须独立核对并签收。

队列短事务按运行开关、范围、业务日、批次、尝试顺序加锁。领取按容量串行判定，业务明细查询不跳锁。使用 [PostgreSQL 行锁说明](https://www.postgresql.org/docs/16/sql-select.html) 复核队列及事务实现。认证与范围控制参考 [OWASP 会话管理](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html) 和 [访问授权](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html)。

`tests/standalone` 通过进程管道向 PostgreSQL 16 单用户后端发送 SQL，把实际返回值交给 pgx 读取。生产构建不包含该包。多连接并发和租约接管使用独立服务和私有 Unix 套接字，数据库网络认证另在隔离部署中验证。单机架构不提供跨主机高可用。
