# 值班、告警和容量

## 日常检查

先看门户的范围、当地业务日、缺日历、缺件、处理、签收、未结差异和上次扫描。每班执行 `ops/verify.sh`、`ops/check-backup.sh "$ID"`、`systemctl list-timers 'recon-*'`、`journalctl -u recon-watchdog --since today`。受控终端核对 `/var/lib/recon-watchdog/health.json` 的当前异常和交接责任人。主机定时器独立于 K3s，每分钟对集群、代理、API 指标、卷空间、inode、WAL 检查和共同恢复点取样。停电期间本机不会送出通知。发生 GAP 时记录最后一次有效检查和第一次恢复时间。BOOT 代表两次检查间启动代号改变，即使间隔不到 150 秒也会记录。DELAY 代表同一次启动中间隔超过 150 秒，CLOCK 代表主机时间回拨。间隔表示巡检不可观测范围，真实停机时长需核对启动、入口和任务日志。

首次异常记录 OPEN，持续异常每 30 分钟 REMINDER，恢复后 RECOVERED 和 CLOSED。业务告警在门户认领并按对象跟踪。主机事件确认由受权管理员在定时器无运行任务时执行下列命令。核对实际人员编号并保留独立工单。

```bash
flock /var/lib/recon-watchdog/.lock python3 -B /srv/recon/current/ops/watchdog.py --ack "$CODE" "$PERSON"
```

standard 增加本地 Prometheus 和 Alertmanager。Prometheus 只从 API 拉低基数指标，保留 24 小时且限制容量，告警组本地可查，无外发接收人。节点和容器重建可能丢失短期指标。交班和正式证据使用业务库、宿主机日志及核准的独立留存。compact 保留独立主机检查。

| 信号 | 值班动作 |
| --- | --- |
| K3S_DOWN、ENTRY_DOWN、API_DOWN | 查 systemd、DNS、Pod Events 和 Service 地址。检查 Nginx 代理、Tomcat 与迁移状态。API 无法观测期间保留此前业务告警。 |
| recon_scan_age_seconds 大于 240 | 检查 CronJob 挂起状态、正在执行的 Job、日历和范围水位，核对同一范围未闭合的业务日。 |
| recon_queue_depth 持续不变 10 分钟且非零 | 对比批次和尝试进度，优先处理临近截止时间的当日任务。 |
| recon_expired_leases 非零 | 查令牌、最后心跳和运行开关。等待旧尝试失效后接管，不能改库续命。 |
| recon_overdue_receipts 或 recon_open_alerts 非零 | 核对接收人、报告版本及回执。未确认前不重发。 |
| MOUNT、STAT、SPACE、STOP | 先认卷和 UUID，再检查容量、inode、WAL 和临盘。达 75% 预警，85% 限制重任务。只处置已过期、无引用、无租约的临时制品。 |
| WAL_UNVERIFIED、RECOVERY_POINT_STALE | 10 分钟无 WAL 核验或 15 分钟无有效共同恢复点，报告保护不足，核对写活动及归档失败原因。 |

Nginx 日志位于 `/var/lib/recon/nginx/`，仅含时间、请求号、方法、状态码和时延。限制宿主 journal、容器日志和 Nginx 日志保留，按已批准策略调整轮转。禁止记录凭据、报表、完整请求头或成交明细。保全调查中的审计和文件，暂停对应清理。门户 Service 重建后执行 `ops/render-nginx.sh --apply "$ID"` 与 `ops/verify.sh`。API Service 重建时把实际 ClusterIP 更新到 0644 的 `/etc/recon-metrics-ip`，复测独立巡检。

## 容量

执行 `ops/capacity.sh` 依次提供每日原件字节、保留天数、数据库与索引字节、临盘峰值、系统和镜像字节、WAL 字节、预留百分数、积压总行数、每秒持续处理行数、每秒新增行数。结果不包含异盘备份。净处理速度非正时返回失败。空间评估要另加报告、差异增长、保留版本、升级并行副本和调查冻结的开销。

A20 只允许在专用隔离机执行。实例内仅有一个启用的 TEST 范围，不含领取人。审批日历中选取五个已建应到且无到件的有效日期，队列为空，停用任何外部接收路径。确保临盘、数据库和 WAL 有足够空间。按变更手册登记 `qualify` 操作。设置 `RECON_ISOLATED_INSTANCE`、`RECON_QUALIFY_SCOPE`、`RECON_QUALIFY_CHANGE` 和以逗号分隔的 `RECON_QUALIFY_DAYS`，运行 `make qualify`。脚本向专用投递目录实际写入多分片，停止后保留证据，不覆盖旧版本。

负载顺序为每侧 100 万倾斜、三轮每侧 150 万全差异、每侧 200 万混合。两侧分片在同一挂载点的隐藏目录中准备，核实权限与标签，取整个业务日目录原子改名之前的宿主时钟作为起点，核对 PostgreSQL 候选时间。按日保留 `/var/lib/recon/qualify/变更号/` 的服务端耗时、排队、Worker 生命周期内存高水位、临盘抽样峰值、数据库 WAL 差额、全机 I/O、门户 HTML 首页和 readyz 的 HTTPS 200 响应时延及最长活动查询抽样。每个接口按日记录样本数、最大耗时和 P95。临盘统计为普通文件已分配的 512 字节块，跳过采样期间消失的排序块，不跟随链接。仅在此次受控 TEST 库、迁移完成后安装 pg_stat_statements 扩展到独立 recon_perf 模式，仅清当前数据库 recon_app 的计数。每轮保存最慢完成查询标识和耗时、分页计划、系统 OOM 和换页增量。连续有换入或换出的采样区间达到 30 秒即按持续换页阻断，这是本工程的初始判据。压测独占测试实例的负载生成权，允许系统备份继续执行。二倍档先在命令行验证超额临时空间返回 RESOURCE_LIMIT 且无输出，再正常投递同一份输入，核实数据库的所有差异。另执行 A21 的服务受限与恢复验证。采样可能遗漏瞬时峰值，现场还应记录真实页面交互延迟和宿主持续换页。对峰值三轮逐一验证 600 秒、5000 行/秒和 900 秒预算。计时未达标需保留瓶颈证据并重新测试。

复核时同时检查每日结果和 `peaks.json`。Worker 计时到数据库记录的尝试完成时刻，端到端计时到第一次查询确认，包含事务提交和轮询。最慢 Worker 与最晚可查的候选可能属于不同轮次。候选可查后另用只读查询逐行核实实际差异，核验超时单独计错，不挤占核算预算。一次峰值不达时间或速率指标仍保留其余轮次，最终命令返回失败并列出未达标日期。缺轮、重复日期、吞吐量与行数和时长不一致不能通过。遇到守恒、存储、内存或观测错误应立即停止并保留已有记录。
