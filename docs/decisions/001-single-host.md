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

差异身份和每次出现预先按尝试建索引。对外读取通过已发布报告关联，未批准尝试不能出现在正式工作台。审批事务切换控制指针和发件记录，避免在审批窗口复制明细。下载先校验封存文件及摘要，复核授权后从已经打开的文件描述符发出 ZIP。分别记录传输开始与完成，服务端完成仍不能证明浏览器收到全部字节，接收人还须独立核对并签收。

队列短事务按运行开关、范围、业务日、批次、尝试顺序加锁。领取按容量串行判定，业务明细查询不跳锁。使用 [PostgreSQL 行锁说明](https://www.postgresql.org/docs/16/sql-select.html) 复核队列及事务实现。认证与范围控制参考 [OWASP 会话管理](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html) 和 [访问授权](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html)。

受限开发环境不允许监听套接字。tests/standalone 仅在测试中通过进程管道向 PostgreSQL 16 单用户后端发送 SQL，把实际返回值交给 pgx 读取。它不能验证多连接、数据库网络认证、扩展协议绑定或真实 HA 行为。生产构建不包含该包。需要独立服务的检查始终保留。
