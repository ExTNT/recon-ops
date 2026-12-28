# A01–A26 最新验收记录

NOT_RUN 0 · PASS 17 · FAIL 0 · BLOCKED 9

postgres-standalone 表示真实 PostgreSQL 16 单用户串行执行。postgres 多连接项须独立启动服务。

共保留 153 次执行记录，含 1 次失败。下表按有时区的执行时间逐项取最新运行，独立于生产签收。

受控证据位于 `evidence/<运行号>/<编号>/result.json`。执行 `make acceptance CASE=A10` 可单项复测。

技术实测栏是人工验收前另行执行的自动检查。签收项仍需独立复核，详细测量见同一运行目录的 technical.json。

|编号|环境|场景|状态|技术实测|运行号|
|---|---|---|---|---|---|
|A01|postgres|日历 · 休市与跨日|PASS|—|20261228T004426.022583Z-a448e174|
|A02|postgres|日历 · 缺件与零成交|PASS|—|20261228T005715.854509Z-746a59ea|
|A03|postgres-standalone|接入 · 半文件与错版本|PASS|—|20261228T004443.006519Z-2ed3882f|
|A04|postgres-standalone|接入 · 重复与非法记录|PASS|—|20261228T005726.083950Z-d408a0c7|
|A05|postgres|接入 · 原件留存|PASS|—|20261228T011224.622655Z-18e5a02b|
|A06|postgres|调度 · 整点漏触发|PASS|—|20261228T010946.748540Z-1d4660c2|
|A07|postgres|调度 · 并行补跑|PASS|—|20261228T012218.036328Z-b1d06d39|
|A08|postgres|调度 · 旧执行回写|PASS|—|20261228T013619.722068Z-61cce8da|
|A09|local|对账 · 完全一致与行序变化|PASS|—|20261228T025134.754014Z-28847cd1|
|A10|local|对账 · 总额相等但逐笔不同|PASS|—|20261228T025141.445062Z-6be8123f|
|A11|local|对账 · 单边与守恒|PASS|—|20261228T025146.590063Z-371cde14|
|A12|postgres-standalone|对账 · 途中异常退出|PASS|—|20261228T012457.157310Z-17e77913|
|A13|postgres|报告 · 候选与发布|PASS|—|20261228T015041.419415Z-8819b329|
|A14|postgres|报告 · 更正及处置|PASS|—|20261228T020314.807617Z-fa99ff62|
|A15|postgres|回执 · 回执丢失与重复|PASS|—|20261228T013942.879565Z-0a278647|
|A16|postgres|权限 · 访问限制|PASS|—|20261228T015220.395475Z-216aa9f2|
|A17|operator|权限 · 敏感数据|BLOCKED|PASS|20261228T035344.216050Z-e4f9e993|
|A18|operator|部署 · 本机离线安装|BLOCKED|PASS|20261228T054557.057464Z-d74317ce|
|A19|operator|部署 · 迁移与应用回退|BLOCKED|—|20261227T075358.309504Z-9dae2633|
|A20|operator|性能 · 整批峰值|BLOCKED|PASS|20261228T041513.884236Z-068690e2|
|A21|postgres-standalone|性能 · 磁盘不足|PASS|—|20261228T020458.013744Z-7c8c89be|
|A22|operator|恢复 · 主机重启|BLOCKED|PASS|20261228T054604.581824Z-8b03277d|
|A23|operator|恢复 · 异盘重建|BLOCKED|PASS|20261227T203654.066517Z-421e37e5|
|A24|operator|切换 · 影子核对|BLOCKED|PASS|20261228T035437.808260Z-1afd7ee4|
|A25|operator|切换 · 切换与回撤|BLOCKED|—|20261227T075404.777769Z-ab2e554a|
|A26|operator|交接 · 可操作性|BLOCKED|PASS|20261228T035449.135006Z-e8a7d507|

## 隔离检查范围

下表仅列技术检查已完成的场景。合成业务日、虚拟磁盘与测试签收均不计作现场证据。

|编号|技术检查范围与结果|
|---|---|
|A17|隔离浏览器 · 179 次 JSON 响应，347 行日志|
|A18|隔离客机 standard · 1.0.0-rc.1 · 8 个控制器，2 条签收|
|A20|本机非特权 K3s 1.0.0-rc.1 · 峰值最慢 246.898 秒|
|A22|隔离客机 standard · 1.0.0-rc.1 · 补跑核验 896.76 秒|
|A23|隔离客机 compact · 1.0.0-lab.21 · 共享宿主介质，耗时 2224.40 秒|
|A24|合成 5 日 · 差异 10 条，发件 0 条|
|A26|合成 TEST · 交接文件 27 份，已签收批次 2 个|

本地对账和数据库用例的分项实测保存在 `observed.json`，脱敏计数与摘要列入 `evidence/report.json` 的 measurements 字段。
