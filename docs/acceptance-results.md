# A01–A26 最新验收记录

NOT_RUN 0 · PASS 17 · FAIL 0 · BLOCKED 9

postgres-standalone 表示真实 PostgreSQL 16 单用户串行执行。postgres 多连接项须独立启动服务。

共保留 220 次执行记录，含 1 次失败。下表按有时区的执行时间逐项取最新运行，独立于生产签收。

受控证据位于 `evidence/<运行号>/<编号>/result.json`。执行 `make acceptance CASE=A10` 可单项复测。

技术实测栏是人工验收前另行执行的自动检查。签收项仍需独立复核，详细测量见同一运行目录的 technical.json。

|编号|环境|场景|状态|技术实测|运行号|
|---|---|---|---|---|---|
|A01|postgres|日历 · 休市与跨日|PASS|—|20261228T145923.734082Z-9afeed21|
|A02|postgres|日历 · 缺件与零成交|PASS|—|20261228T145923.734082Z-9afeed21|
|A03|postgres-standalone|接入 · 半文件与错版本|PASS|—|20261228T145923.734082Z-9afeed21|
|A04|postgres|接入 · 重复与非法记录|PASS|—|20261228T145923.734082Z-9afeed21|
|A05|postgres|接入 · 原件留存|PASS|—|20261228T145923.734082Z-9afeed21|
|A06|postgres|调度 · 整点漏触发|PASS|—|20261228T145923.734082Z-9afeed21|
|A07|postgres|调度 · 并行补跑|PASS|—|20261228T145923.734082Z-9afeed21|
|A08|postgres|调度 · 旧执行回写|PASS|—|20261228T145923.734082Z-9afeed21|
|A09|local|对账 · 完全一致与行序变化|PASS|—|20261228T145919.347769Z-4e0b16d9|
|A10|local|对账 · 总额相等但逐笔不同|PASS|—|20261228T145919.347769Z-4e0b16d9|
|A11|local|对账 · 单边与守恒|PASS|—|20261228T145919.347769Z-4e0b16d9|
|A12|postgres|对账 · 途中异常退出|PASS|—|20261228T145923.734082Z-9afeed21|
|A13|postgres|报告 · 候选与发布|PASS|—|20261228T145923.734082Z-9afeed21|
|A14|postgres|报告 · 更正及处置|PASS|—|20261228T145923.734082Z-9afeed21|
|A15|postgres|回执 · 回执丢失与重复|PASS|—|20261228T145923.734082Z-9afeed21|
|A16|postgres|权限 · 访问限制|PASS|—|20261228T145923.734082Z-9afeed21|
|A17|operator|权限 · 敏感数据|BLOCKED|PASS|20261228T151723.581695Z-54a46359|
|A18|operator|部署 · 本机离线安装|BLOCKED|PASS|20261228T170551.761094Z-0711bcfa|
|A19|operator|部署 · 迁移与应用回退|BLOCKED|PASS|20261228T205839.231087Z-a3344f20|
|A20|operator|性能 · 整批峰值|BLOCKED|PASS|20261228T153715.335054Z-90393aa4|
|A21|postgres|性能 · 磁盘不足|PASS|—|20261228T145923.734082Z-9afeed21|
|A22|operator|恢复 · 主机重启|BLOCKED|PASS|20261228T170558.454574Z-8427848b|
|A23|operator|恢复 · 异盘重建|BLOCKED|PASS|20261227T203654.066517Z-421e37e5|
|A24|operator|切换 · 影子核对|BLOCKED|PASS|20261228T151817.343915Z-0c6729cc|
|A25|operator|切换 · 切换与回撤|BLOCKED|PASS|20261228T205852.335521Z-9f2c7121|
|A26|operator|交接 · 可操作性|BLOCKED|PASS|20261228T151723.581695Z-54a46359|

## 隔离检查范围

下表仅列技术检查已完成的场景。合成业务日、虚拟磁盘与测试签收均不计作现场证据。

|编号|技术检查范围与结果|
|---|---|
|A17|隔离浏览器 · 179 次 JSON 响应，348 行日志|
|A18|隔离客机 standard · 1.0.0-rc.4 · 8 个控制器，2 条签收|
|A19|隔离客机 compact · 1.0.0-rc.4 · 上一版 1.0.0-rc.3|
|A20|本机非特权 K3s 1.0.0-rc.4 · 峰值最慢 244.904 秒|
|A22|隔离客机 standard · 1.0.0-rc.4 · 补跑核验 870.36 秒|
|A23|隔离客机 compact · 1.0.0-lab.21 · 共享宿主介质，耗时 2224.40 秒|
|A24|合成 5 日 · 差异 10 条，发件 0 条|
|A25|隔离客机 compact · 1.0.0-rc.4 · 上一版 1.0.0-rc.3|
|A26|合成 TEST · 交接文件 27 份，已签收批次 2 个|

本地对账和数据库用例的分项实测保存在 `observed.json`，脱敏计数与摘要列入 `evidence/report.json` 的 measurements 字段。
