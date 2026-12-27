# A01–A26 最新验收记录

NOT_RUN 0 · PASS 17 · FAIL 0 · BLOCKED 9

postgres-standalone 表示真实 PostgreSQL 16 单用户串行执行。postgres 多连接项须独立启动服务。

共保留 104 次执行记录，含 1 次失败。下表按有时区的执行时间逐项取最新运行，独立于生产签收。

受控证据位于 `evidence/<运行号>/<编号>/result.json`。执行 `make acceptance CASE=A10` 可单项复测。

技术实测栏是人工验收前另行执行的自动检查。签收项仍需独立复核，详细测量见同一运行目录的 technical.json。

|编号|环境|场景|状态|技术实测|运行号|
|---|---|---|---|---|---|
|A01|postgres|日历 · 休市与跨日|PASS|—|20261227T202456.987733Z-3f28336a|
|A02|postgres-standalone|日历 · 缺件与零成交|PASS|—|20261227T075309.143300Z-bf949e04|
|A03|postgres-standalone|接入 · 半文件与错版本|PASS|—|20261227T075313.464433Z-55872743|
|A04|postgres-standalone|接入 · 重复与非法记录|PASS|—|20261227T075318.464429Z-9597d5a4|
|A05|postgres-standalone|接入 · 原件留存|PASS|—|20261227T075325.011892Z-502a8029|
|A06|postgres-standalone|调度 · 整点漏触发|PASS|—|20261227T075329.163024Z-b750b3b2|
|A07|postgres|调度 · 并行补跑|PASS|—|20261227T080928.721316Z-76603dea|
|A08|postgres|调度 · 旧执行回写|PASS|—|20261227T081006.256454Z-51882fcb|
|A09|local|对账 · 完全一致与行序变化|PASS|—|20261227T203922.667402Z-da5312b9|
|A10|local|对账 · 总额相等但逐笔不同|PASS|—|20261227T203923.342818Z-f9ac3174|
|A11|local|对账 · 单边与守恒|PASS|—|20261227T203924.460766Z-cf6e9f1c|
|A12|postgres-standalone|对账 · 途中异常退出|PASS|—|20261227T075335.774357Z-c9dd5f4d|
|A13|postgres-standalone|报告 · 候选与发布|PASS|—|20261227T075342.060957Z-f6fa8699|
|A14|postgres-standalone|报告 · 更正及处置|PASS|—|20261227T075346.119717Z-422e0404|
|A15|postgres-standalone|回执 · 回执丢失与重复|PASS|—|20261227T075350.160331Z-d8b12bdc|
|A16|postgres-standalone|权限 · 访问限制|PASS|—|20261227T075354.194200Z-c7abae04|
|A17|operator|权限 · 敏感数据|BLOCKED|PASS|20261227T203817.599264Z-3cc74535|
|A18|operator|部署 · 本机离线安装|BLOCKED|PASS|20261227T203651.968767Z-bcc1dbc3|
|A19|operator|部署 · 迁移与应用回退|BLOCKED|—|20261227T075358.309504Z-9dae2633|
|A20|operator|性能 · 整批峰值|BLOCKED|PASS|20261227T182847.560097Z-c835b6b7|
|A21|postgres-standalone|性能 · 磁盘不足|PASS|—|20261227T173750.081401Z-d4f3e1b6|
|A22|operator|恢复 · 主机重启|BLOCKED|—|20261227T075404.676261Z-4208a6d7|
|A23|operator|恢复 · 异盘重建|BLOCKED|PASS|20261227T203654.066517Z-421e37e5|
|A24|operator|切换 · 影子核对|BLOCKED|PASS|20261227T203904.846806Z-f5518084|
|A25|operator|切换 · 切换与回撤|BLOCKED|—|20261227T075404.777769Z-ab2e554a|
|A26|operator|交接 · 可操作性|BLOCKED|PASS|20261227T203614.712111Z-dc900c37|

## 隔离检查范围

下表仅列技术检查已完成的场景。合成业务日、虚拟磁盘与测试签收均不计作现场证据。

|编号|技术检查范围与结果|
|---|---|
|A17|隔离浏览器 · 182 次 JSON 响应，350 行日志|
|A18|隔离客机 compact · 1.0.0-lab.21 · 6 个控制器，2 条签收|
|A20|本机非特权 K3s 1.0.0-lab.20 · 峰值最慢 187.142 秒|
|A23|隔离客机 compact · 1.0.0-lab.21 · 共享宿主介质，耗时 2224.40 秒|
|A24|合成 5 日 · 差异 10 条，发件 0 条|
|A26|合成 TEST · 交接文件 27 份，已签收批次 2 个|

本地对账和数据库用例的分项实测保存在 `observed.json`，脱敏计数与摘要列入 `evidence/report.json` 的 measurements 字段。
