# 单机日终对账验收报告

工程交付版 1.0.0-rc.4　·　2026-12-29（上海时间）　·　Fedora 44 amd64　·　仅合成数据

**工程验收完成。** [30 项工单](progress.md)均已核验，26 个场景均有[本版完成记录](results/tested-1.0.0-rc.4.json)。A01–A16、A21 共 17 项自动验收通过。A17–A20、A22–A26 共 9 项在工程环境通过技术检查，现场条件按约定免做。未启用正式输出。

**版本说明**　rc.4 修复[双版本客机验收工具的计数错误](lab-validation.md#前向迁移记录复核)，业务程序、维护任务及临时凭据的 UID 校验、23 份数据库迁移均沿用 rc.3。新版本的工程验收按其自身的源码、制品和运行号登记，历史结果单独保留。

|判定对象|结论|证据范围|
|---|---|---|
|工程实现|已完成应用、部署及运维脚本，具备单机断网安装能力|[P01–P30 台账](progress.md)记录文件、验证命令及实测范围。|
|目标主机部署|本次免做，现场状态 BLOCKED|在 Fedora 44 无外网虚拟机验证 compact 及 standard 的离线安装。未接入生产主机。|
|生产准入|本次不申请，现场状态 BLOCKED|正式范围停用。未发起真实业务切换或向正式接收人发件。|

## 本次工程交付范围

2026-12-28 经委托方确认，本次交付以离线可部署的软件、脚本、手册及可复核的工程测试为准。下列现场工作不影响本次交付完成。后续实际投产时，仍须按[现场条件](known-limitations.md)逐项核准。

|本次免做的现场工作|仍执行的工程验证|涉及验收|
|---|---|---|
|指定生产主机的部署、变更与实机性能认证|断网客机安装、重复安装、升级回退、原盘重启、隔离 K3s 性能和故障测试|A18、A19、A20、A22|
|独立物理介质上的整盘灾备认证|真实全备及 WAL 回放、独立虚拟卷重建、恢复后数据与签收核验|A23、V05|
|获批的连续五个真实业务日核对、现场切换及正式输出|合成业务日验证影子隔离、核对与拒绝路径，在 TEST 范围演练排空及恢复|A24、A25、V07|
|独立安全审查、现场签收与交接签字|会话撤销、权限与日志检查、两批 TEST 业务、交接清单与离线接收复核|A17、A26 及全部人工复核项|

客户免做的事项沿用原矩阵的 `BLOCKED` 状态。测试账号、合成业务日及同宿主虚拟磁盘均不能用于签署现场结论。每次隔离测量仍须单独核实证据，失败实例继续留存。

## 交付核对

完整传输包为 `recon-transfer-1.0.0-rc.4-linux-amd64.tar`。按[接收核对单](../runbooks/receive.md)核对外层摘要、`RECEIPT.md` 和内层 `SHA256SUMS`。外层核验单在源码提交确定后生成，给出实际提交、制品摘要、离线重建与空目录接收结果。

|交付内容|核对依据|
|---|---|
|`recon-ops-1.0.0-rc.4-linux-amd64.tar.gz`|[发行检查](results/full/rc4-media-inventory.txt)对应制盘时的代码与手册。试验回退介质为 rc.3。安装时使用[安装手册](../runbooks/install.md)。|
|`recon-components-1.0.0-rc.4-linux-amd64.tar.gz` 和 `recon-ops.bundle`|工程包和本地 Git 历史包含制盘后取得的实测、工单状态及本报告。按版本记录复算工程覆盖，无需重新运行同一批业务测试。|
|`recon-evidence-1.0.0-rc.4-ce5a31ec80d762d1.tar.gz`|[脱敏索引导出与读回](results/full/rc4-evidence.txt)核对五个文件、221 份历次记录、当前发行清单及可见汇总。归档 SHA-256 为 `4dbbabe91e71b0bbd7ae4e1df4bf1151596f7aeb1db08a636c49aa70c20f0554`。原始日志和凭据保留在受控环境。|

## 验收结果

查阅顺序为[逐项验收](#验收矩阵)、[业务结果与故障注入](#关键业务结果)、[变更记录](changes.md)、[隔离安装与恢复](lab-validation.md)、[性能](#性能与后续)。接收整套介质时按[离线核对单](../runbooks/receive.md#复算本次工程测试覆盖)复算本版覆盖。现场签字和正式切换另行办理。

**矩阵最新运行有 17 个 PASS，9 个 BLOCKED，0 个 FAIL，0 个 NOT_RUN。** 统计取 [A01–A26 最新运行](acceptance-results.md)。每个场景的命令及断言见[验收索引](../tests/acceptance/index.yaml)。开发故障和修复前的结果另外保留。表中的 BLOCKED 指正式验收条件未满足，下列隔离演练和多连接实测可供复核。

### 自动验收的代码版本

#### rc.4 代码版本

`1.0.0-rc.4` 的 A01–A16 和 A21 均通过。提交 `fc683b5` 的 667 项构建输入清单 SHA-256 为 `00da67b5b0dc07cea4f21f8dc7fd86c81d536a01b5826a3f2fe410766628f680`。与 rc.3 的[逐项对比](results/full/rc4-input-delta.txt)涵盖同一组文件。[两组实测](results/full/rc4-auto-1.txt)分别核验 17 项业务结果。[按运行号和摘要复核](results/full/rc4-source-cases.txt)均为 `CURRENT_SOURCE`，见[本版完成记录](results/tested-1.0.0-rc.4.json)。

|运行号|范围|执行方式|
|---|---|---|
|`20261228T145919.347769Z-4e0b16d9`|A09–A11|本地核算一次，分别核对乱序、差额抵消、单边及守恒|
|`20261228T145923.734082Z-9afeed21`|A01–A08、A12–A16、A21|PostgreSQL 16 测试合计约 849 秒，A03 使用单用户模式，其他 13 项由单独的数据库服务实测。分项时间不累加|

#### rc.3 代码版本

`1.0.0-rc.3` 的 A01–A16、A21 全部通过。提交 `d869a65` 的 667 项构建输入与[17 项实测](results/full/rc3-auto-1.txt)对应。构建清单 SHA-256 为 `9bbb8c4c0a97d2d9432e5b9c46a1384a61f3b90a2bd78edecee395e2ed21563b`。[逐项校验](results/full/rc3-source-cases.txt)确认 17 项均为 `CURRENT_SOURCE`，已生成[版本标记](results/tested-1.0.0-rc.3.json)。

|运行号|覆盖|执行方式|
|---|---|---|
|`20261228T122311.027139Z-1c0b840d`|A09–A11|一次本地核算，分别核对乱序、相反差额、单边与守恒|
|`20261228T122315.263627Z-7962d462`|A01–A08、A12–A16、A21|八个目标共用一次数据库套件，A03 采用单用户 PostgreSQL 16，其他 13 项使用独立 PostgreSQL 服务。组内耗时不累加|

#### rc.2 代码版本

`1.0.0-rc.2` 的 A01–A16、A21 已全部通过。17 项使用 `ae44b52` 的同一份源码清单，SHA-256 为 `ded985eaa67c066f7f4e84123d3556822199cf5be9e6da1be339587a81a50e4a`。[分项测量](results/full/rc2-auto-1.txt)和[逐项摘要](results/full/rc2-source-cases.txt)按运行号对应[版本标记](results/tested-1.0.0-rc.2.json)。全部为 `CURRENT_SOURCE`，没有沿用不同源码的测试。

|运行号|覆盖|执行方式|
|---|---|---|
|`20261228T082247.007088Z-227735d0`|A09–A11|一次本地核算，分别核实乱序、抵消及单边差异和守恒|
|`20261228T082251.964274Z-a38cd273`|A01–A08、A12–A16、A21|一个 Make 进程执行八个目标，共用一次多连接测试。A03 另用单用户 PostgreSQL 16，其他 13 项由独立 PostgreSQL 服务实测|

#### 早期源码与历史记录

按委托方确认，已测业务场景复用有效证据。[测试完成标记](results/tested-1.0.0-rc.1.json)保留原始运行号和摘要。A09–A11 使用 `e4cd4d8` 的[三项测量](results/full/src4-rc-core.txt)。另外 14 项使用 `563720c` 的 PostgreSQL 测量，原始清单对比为 `OTHER_SOURCE`。两次构建输入仅相差 `tests/lab/` 下的 `README.md`、`guest.sh`、`roster.sh`、`run.py`、`test_roster.py` 和 `upgrade.py`。这些客机测试文件不参与数据库场景，Go、SQL、依赖、测试数据和执行命令一致。[离线复核程序](../runbooks/receive.md#复算本次工程测试覆盖)逐一读取 Git 对象重算，不修改原判断。

在干净工作区使用提交 `563720c` 执行每个自动场景的 `make acceptance CASE=编号`。第一次完整复核时，144 份受控记录中 A01–A16 和 A21 的最新结果全部对应同一构建源码清单，SHA-256 为 `ee29b66e9d8b5a35e84553ff3bad543f5038d1e414abc3e4a725e32ea5c43df5`。[逐项记录](results/full/src3-rc-cases.txt)列出运行号、环境、耗时和结果文件摘要。核对命令输出见[调度、发布和更正](results/full/src3-rc-a01.txt)、[接入、故障、权限和签收](results/full/src3-rc-a03.txt)及[逐笔核算](results/full/src3-rc-core.txt)。交接时再将这些记录与发行包内 `SOURCE.sha256` 的摘要逐项核对。

### rc.4 发行包与实测文件

从提交 `001175a` 构建。核对[介质清单](results/full/rc4-media-inventory.txt)中 1383 个文件和 53 个目录，名称、类型、权限、大小和逐文件摘要一致。兼容性试验使用 rc.3，两版的 23 份迁移和存储卷布局逐字节一致。

|对象|SHA-256|
|---|---|
|`recon-ops-1.0.0-rc.4-linux-amd64.tar.gz`，938291209 字节|`74cc943bbe5c252503ae26c771153f06d091d8f888abf925598493882079e9c0`|
|发行版 CHECKSUMS|`98a8fa30f1c2d179de23c40ee3822215250c63aac7acb092a9b4aae91e7287f3`|
|发行版 SOURCE.sha256|`00da67b5b0dc07cea4f21f8dc7fd86c81d536a01b5826a3f2fe410766628f680`|
|回退版 CHECKSUMS|`d828be1cd252cd9e684ee5b531843e16cfef33eb4fda8ca8c51a148b50b989c6`|

[镜像实测](results/full/rc4-images.txt)验证启动、重复迁移、JSP 和门户就绪、指标、全备、WAL 取回和指定点恢复，独立 SQL 断言通过。隔离测试期间宿主 IPv4 转发保持禁用。[只读副本](results/full/rc4-readonly-gates.txt)未指定目标、凭据或路由，9 个现场入口和 11 个无参维护脚本全部拒绝执行，结束后逐文件校验通过。

[浏览器与影子测试](results/full/rc4-manual.txt)中 A17 与 A26 共享一次实际操作，A24 独立执行。10 次[制品比对](results/full/rc4-local-bindings.txt)全部匹配，27 份交接文件在测量提交及发行目录的清单摘要均为 `96a9548a697791a32c8c8a6e828e127dee9e98a206714ca098aef170cde32149`。三项技术结果均为 PASS，原入口因缺少独立签字返回 `Error 3`。随后的补充测量见工程包及验收索引。

### rc.3 发行包与实测文件

提交 `78d7ad6` 的发行介质使用上述 667 项输入。[逐文件核对](results/full/rc3-media-inventory.txt)覆盖 1363 个普通文件和 53 个目录，核实名称、类型、长度、权限和文件摘要。53 个文件允许所有者执行。回退试验使用 `1.0.0-rc.2`，逐份核实 23 项迁移与存储卷定义一致。[旧版维护脚本的限制](../runbooks/change.md#回退试验包的清点限制)随回退重新生效。

|核对对象|SHA-256|
|---|---|
|`recon-ops-1.0.0-rc.3-linux-amd64.tar.gz`，938264628 字节|`44160c2609def6fc4d4a148f5294a524fd507497efe313f580cf81c519e1e6f8`|
|发行版 CHECKSUMS|`d828be1cd252cd9e684ee5b531843e16cfef33eb4fda8ca8c51a148b50b989c6`|
|发行版 SOURCE.sha256|`9bbb8c4c0a97d2d9432e5b9c46a1384a61f3b90a2bd78edecee395e2ed21563b`|
|回退版 CHECKSUMS|`56a1195efff837846f724c8f34ebf8634cc0d9a5f39b41799400523a98c22a38`|

[镜像实测](results/full/rc3-images.txt)已启动应用，验证重复迁移、门户就绪、JSP、监控、全备、WAL 取回和指定点恢复。独立 SQL 检查通过。测试在隔离网络完成，宿主机的 IPv4 转发保持禁用。[只读发行目录](results/full/rc3-readonly-gates.txt)在无实例、无路由、无授权时拒绝全部 9 个现场入口和 11 个无参脚本，结束后逐文件摘要不变。

[一次浏览器执行](results/full/rc3-manual.txt)提供 A17 和 A26 两项技术证据。A24 使用合成输入单独执行。[复核实际制品](results/full/rc3-local-bindings.txt)确认 10 次文件摘要比对全部一致，27 份交接文件的整体摘要在执行时提交和发行目录均为 `ab0a2233a72219fa17e16ffb3eeeb09e1d558f6bfc2a3a2031357c530e7d5ddb`。实测后追加的证据随工程包交付。技术记录为 PASS，原始入口在缺现场签字时保留 `Error 3`。

### rc.2 包与实测文件

`1.0.0-rc.2` 由提交 `0e2ed36` 制作。[离线介质检查](results/full/rc2-media-inventory.txt)比对 1339 个普通文件和 53 个目录的名称、类型、权限和长度，逐文件核对摘要。53 个文件允许所有者执行。665 项构建输入与 17 项自动验收完全一致。回退试验包为 `1.0.0-rc.1`，卷定义及 23 份数据库迁移逐字节相同。旧包的[清点限制](../runbooks/change.md#回退试验包的清点限制)在回退时重新适用。

|核对对象|SHA-256|
|---|---|
|`recon-ops-1.0.0-rc.2-linux-amd64.tar.gz`，938240762 字节|`5f932273cf0793ba7fd63a07299dbf73d9d0015b8bc9335715401651089e8393`|
|本版 CHECKSUMS|`56a1195efff837846f724c8f34ebf8634cc0d9a5f39b41799400523a98c22a38`|
|本版 SOURCE.sha256|`ded985eaa67c066f7f4e84123d3556822199cf5be9e6da1be339587a81a50e4a`|
|回退试验包 CHECKSUMS|`62fb6f82e1c96e7a538a136a74fd512862abc184be9584042d30fa35b06d63b6`|

[发行镜像实测](results/full/rc2-images.txt)覆盖重复迁移、JSP、门户就绪、指标、全备、WAL 取回和按指定点恢复，独立 SQL 核验通过。测试使用私有网络，未打开宿主 IPv4 转发。

[三项本机实测](results/full/rc2-manual.txt)已登记。A17 和 A26 共用一次浏览器流程，分别验证隐私和交接，A24 单独运行。关联原始运行号后，[核对 10 个文件摘要及 27 份交接文件](results/full/rc2-local-bindings.txt)全部相符。交接文件由执行时的 Git 对象和解包介质分别计算，后续补充的结果随最终工程包交付。日志中 `Error 3` 表示仍需人工复核，独立记录中的技术检查均为 PASS。

### rc.1 包与实测文件

`1.0.0-rc.1` 由提交 `09f96ce` 制作。[逐文件检查](results/full/rc1-media-inventory.txt)核对了 1303 个普通文件、53 个目录和 53 个所有者可执行文件。包内有 664 项构建输入，候选包与试验用回退包 `1.0.0-lab.29` 的 23 份迁移文件及存储布局完全一致。[镜像测试](results/full/rc1-images.txt)实际启动服务并执行重复迁移、JSP、就绪检查、指标采集、全备、取回 WAL 和按时间点恢复。容器仅用隔离回环，宿主 IPv4 转发仍关闭。

|核对对象|SHA-256|
|---|---|
|`recon-ops-1.0.0-rc.1-linux-amd64.tar.gz`|`98f190832c5c36eaa7ef74e2d02324cb0b93ea1c9e22a03259df0e199bc5e29d`|
|候选版 CHECKSUMS|`62fb6f82e1c96e7a538a136a74fd512862abc184be9584042d30fa35b06d63b6`|
|候选版 SOURCE.sha256|`e7a5423411a4aa944f83809440fb3ec228782d5e3b3cfa01c4ec1b5db6cb4432`|
|回退版 CHECKSUMS|`1ceafab4a9a836ed750702ea7f4542b69e2cb7eead4e7e9afbdc796c20ce356f`|

[本地实测](results/full/rc1-manual.txt)按编号执行 A17、A24 和 A26。[逐个复核](results/full/rc1-local-bindings.txt)时，用原运行号和结果摘要关联 Go、WAR、影子查询、核对程序、测试数据生成器、交接查询及脚本。10 次文件比对全部一致，执行时 27 份交接文件与同版发行包内清单一致。后续新增验收报告以最终交接的 Git 和工程包为准。日志里的 `Error 3` 表示按照流程保留人工复核项，隔离技术检查的退出码和结果另行验证。

### 验收矩阵

自动项以 [rc.4 的 17 个实测结果](results/full/rc4-auto-1.txt)为准。下表另列首次故障注入、专项测试及旧版演练，便于追溯。

|场景|状态|实际结果与剩余条件|
|---|---|---|
|A01–A06|PASS|真实 PostgreSQL 16，[休市、跨日、分片](results/full/src3-rc-a01-a03.txt)、[缺件、零成交、非法与重复键](results/full/src3-rc-a02-a04.txt)、[历史原件与停机 100 天后的补建](results/full/src3-rc-a05-a06.txt)和告警去重。|
|A07、A08|PASS|[独立 PostgreSQL 服务](results/full/takeover-race.txt)上运行双扫描、人工补跑和 20 个竞争者。[暂停独立进程](results/full/worker-pause-verify.txt)等待原租约到期，接管发布后唤醒旧进程。旧令牌五条路径均被拒绝，批准重放后仍只有一份报告、一条发件记录。|
|A09–A11|PASS|[候选源码实测](results/full/rc4-auto-1.txt)覆盖乱序、抵消、单边、币种及证券守恒。另以[独立 SQL 查询](results/full/src-keys-checks.txt)逐笔比对 82 条差异，包括同键六处不同和 38 位整数。|
|A12–A16|PASS|真实 PostgreSQL 16 及 Go HTTP 处理器，覆盖[故障重试](results/full/src3-rc-a07-a12.txt)、[审批和越权拒绝](results/full/src3-rc-a13-a16.txt)、更正与意见保留、[签收与重放](results/full/src3-rc-a08-a15.txt)。中断下载后的首次签收被拒绝。|
|A17|BLOCKED|[rc.4 技术检查](results/full/rc4-manual.txt)通过，核对 179 次 JSON 响应、12 个日志文件共 348 行、8 个报告文件、退出后令牌拒绝和越权下载拒绝。独立安全复核本次免做。|
|A18|BLOCKED|[rc.4 断网首装](lab-validation.md#候选版断网安装)、真实浏览器双修订、重复安装、权限隔离和告警联动通过。目标主机部署和独立签收本次免做。|
|A19|BLOCKED|[rc.3 与 rc.4 升级、回退及再次升级](lab-validation.md#双版本升级与回退)通过。三次切换核实 23 份迁移，旧版可读新版待批申请和历史签收。正式包和目标数据副本本次免做。|
|A20|BLOCKED|[rc.4 隔离 K3s 五批](../tests/bench/README.md#100-rc4-实测)均达标，三轮峰值最慢 244.904 秒。早期 [lab.9 纯软件仿真](results/full/cold3-peaks.json)三轮均超时。目标主机容量认证本次免做。|
|A21|PASS|临盘配额 1 字节时触发 RESOURCE_LIMIT 和告警，恢复到 64 MiB 后同批成功。[分别耗尽字节和 inode](results/full/src3-rc-a03.txt)时，释放后各成功重试一次。[候选版工作卷剩余 13%](results/full/rc4-reboot-timeline.txt)时触发告警且无候选，释放空间后自动重试 1200 笔通过。|
|A22|BLOCKED|[候选版原盘重启](lab-validation.md#候选版原盘重启)192.60 秒恢复 SSH 和时钟，748.15 秒恢复读写，870.36 秒完成追补和旧回执核对。较 900 秒目标仅余 29.64 秒，现场时限复核本次免做。|
|A23|BLOCKED|[rc.4 三机重建](lab-validation.md#rc4-三机重建)共同恢复点距停机 189 秒。从源机关机到只读回放、新库接管、核对旧签收、两批核算及替代机关机共 6182.44 秒。宿主物理介质共享，无正式 RPO 或 RTO 结论。|
|A24|BLOCKED|[rc.4 的五个合成日](results/full/rc4-manual.txt)检出 10 条差异，1 份影子报告，发件与签收均为 0。更正导致原对照失效后仅剩 3 天合格。真实日历、授权基准及独立五日对照本次免做。|
|A25|BLOCKED|[rc.4 的 V06 排空与恢复](results/full/rc4-upgrade2-journal.txt)中排空用时 102 秒，恢复后复核待批申请和签收均未改变。正式切换 V07 本次免做。|
|A26|BLOCKED|[rc.4 的 27 份交接文件及两批 TEST](results/full/rc4-manual.txt)已检查，错误版本、错误环境和过早签收均为 0。[签名与清单错配测试](results/full/handover-bind3.txt)通过。独立值班员交接及签字本次免做。|

[九个无现场条件的入口](results/full/rc4-readonly-gates.txt)均在业务操作前返回 BLOCKED。现场项执行 `make acceptance CASE=…` 生成核对清单，A17 还会执行隔离服务脱敏复测。`make acceptance-report` 按运行号核实命令、实际结果、复核及证据摘要。受控日志单独保存。复核所需材料及责任人见[限制清单](known-limitations.md)。

## 关键业务结果

1. 用编译产物执行下列命令。[实测 JSON](results/A10.json) 中 A、B 各 2 笔，合计均为 30000 分。T001/01 相差 −1000 分，T002/01 相差 +1000 分。结果 DIFF，匹配 0，差异 2，单边均 0，守恒通过，退出 0。输入错误、资源限制、被破坏的排序块分别返回 2、3、4。
2. [数据库工作流](../tests/integration/workflow_test.go) 创建隔离目录及数据库，执行全量迁移、独立账号初始化、规则提交与复核、原件归档、扫描与领取。首版经独立批准后可下载签收。仅上传 B 更正数据时不排新批，完成清单后生成修订 2。审批前指针仍为 1，审批后修订 2 为 MATCHED。重放旧审批未改回 1。旧差异及回执保留，差异消失和复发均可追溯。
3. [故障回归](results/fault-final.txt) 另测了排序和分段输出时终止子进程、重试隔离、发布指针切换事务在提交前强制回滚、重复回执、撤回、跨版本迁移失败回滚及摘要漂移。下载事件过早入库的问题见[失败记录](results/download-red.txt)和[修复复测](results/download.txt)。[恢复回归](results/recovery-2.txt)另验证发件连续四次无法读取制品后转 UNKNOWN，错误核实和提前解冻被拒绝，复核后仅原队列项继续。[并发服务复测](results/full/pg-service-1.txt)已覆盖失租回写及更正签收竞争。另已修复 [UNKNOWN 发件允许撤回](results/full/unknown-withdrawal-green.txt)导致人工核实入口丢失的问题。未对生产主机断电。

```bash
make build
bin/recon check --scope TEST01 --business-date 2026-12-18 --input tests/fixtures/offset
make test-sql test-standalone test-fault
make acceptance CASE=A10
make acceptance-report
```

### 七个中断位置的复核

按开发计划第 8.4 节列出已测条件。日志中包含不同版本的隔离复测，所列结果只适用于对应测试。`make test-ingest test-fault test-db` 包含下列主要场景。用例只在一次性目录、测试进程与测试库中制造故障，现场处理见[故障手册](../runbooks/failures.md)。

|中断位置|核对方法及结果|复核入口和实测记录|
|---|---|---|
|原件落盘后、登记前|直接保留已归档未登记的文件，移除源测试目录，连续扫描两次。仅一条恢复登记，旧原件的摘要在更正后保持不变。|`TestIngestDatabase` [归档恢复](results/full/intake-orphan.txt)|
|排序、差异分段|两处分别中断子进程，检查中断目录不可发布。两次重试内容摘要均与原版相同。实库重试只有一份候选，废弃差异行进入候选的数量为零。|`TestInterrupt`、`TestWorkflow` [中断与 A12](results/full/takeover-race.txt)|
|旧 Worker 恢复|暂停持租进程，等待 90 秒自然过期。新进程接管发布后唤醒旧进程。续约、分段及封存均被拒绝，只留一份报告及一行发件记录，恢复前后报告摘要一致。|`TestWorkerPause` [暂停与接管](results/full/worker-pause-race.txt)|
|封存后、审批提交前|在事务提交中紧急停库。恢复后仍能下载修订 1，两个候选在库，修订 2 的审批、审计、幂等记录、报告与发件均未提交。|`TestPublicationCrash` [第一次停库](results/full/publish-crash-merge.txt)|
|审批已提交、客户端未收到响应|API 在写回状态行前退出，再次紧急停库。恢复后同键重放取得同一报告，审批、审计和发件各一条。|`TestPublicationCrash` [第二次停库](results/full/publish-crash-merge.txt)|
|下载或签收中断|首字节后杀死下载进程时拒绝不实签收。签收已提交但状态行未发出时再停库，恢复后同键重放无重复签收。|`TestDownloadProcess` [下载中断](results/full/download-receipt.txt)、`TestPublicationCrash` [第三次停库](results/full/publish-crash-merge.txt)|
|更正和旧签收并发|两个审批人和原领取人同时请求。只能一个审批成功。原签收先成功则保留一份，冻结在先则拒绝并保持零份，旧版下载返回 404。串行与多连接的响应都在日志，按其中的连接标记识别。|`TestWorkflow` [三项响应](results/full/intake-orphan.txt)、[另一次并发执行](results/full/takeover-race.txt)|

另以[实际字节和 inode 界限](results/full/src-rc-a21.txt)确认容量保护。针对 lab.28、lab.29 应用介质，按实际故障测试驱动提取九个测试开关，对照[编译输入和符号](results/full/lab28-build-separation2.txt)与[后续构建中的程序和 WAR](results/full/lab29-technical-boundary.txt)。Go 应用依赖中没有引入项目测试包。这些检查没有切断生产主机电源。

### 候选代码的双轮故障复测

在与 lab.29 构建源码清单一致的工作区执行[两轮隔离测试](results/full/src3-rc-double-summary.txt)。每轮重新初始化各测试数据库，下列四条命令每轮各执行一次。两轮各 12 个通过标记，包含父用例与子用例，没有跳过。故障触发与恢复断言见上表和[操作手册](../runbooks/failures.md)。

```bash
go test -mod=vendor -count=1 -race -v -run '^TestIngestDatabase$' ./internal/ingest
go test -mod=vendor -count=1 -race -v -run '^Test(CompiledInvariantExit|Interrupt|DiskQuota)$' ./tests/fault
bash ops/test-db.sh upgrade
make test-publish-crash test-download test-space test-worker-pause
```

每轮在审批提交内、审批提交后和签收提交后分别立即停库，每次恢复均核对报告、审计、发件和回执。排序文件损坏时命令返回 4，同一原件重试返回 0。另在临时库用表名冲突和未确定的历史账号范围两次中断迁移，保留前七个迁移及原审计。排除冲突后迁移两次，就绪通过，篡改已执行摘要时就绪与迁移均拒绝。

六次多连接竞争均为签收先成功，保留一份原签收。再用[两个全新的 PostgreSQL 16 单用户库](results/full/src3-rc-serial-decisions2.txt)各执行一次 `TestWorkflow`，按固定顺序先更正后签收，审批、竞争审批、旧签收的状态码均依次为 200、409、409。两种顺序都只有一份当前报告，旧下载链接返回 404。第二组是串行顺序验证。

## 工具链与部署证据

[两个独立 PostgreSQL 实例间的重建测试](results/full/rollback-source.txt)验证 46 张表、24 个序列、访问权限、会话撤销、外键、审计链、两份报告和两条签收。同样行数下修改处理意见被拒绝。拿 lab.9 和 lab.26 的历史迁移与 lab.28 逐文件比对，前向的 12、22 项前缀一致，两份旧包均不符合 23 项迁移的直接应用回退条件。此项未使用独立物理盘。

自动验收与交付源码的逐项对应见[接收清单](../runbooks/receive.md#核对自动验收所用源码)。在一个[临时工程副本](results/full/accept-source-real.txt)运行 A10 期间增加一个不会影响编译的文件，底层命令返回 0，验收仍判 FAIL。撤销该改动并重跑后获得 PASS，两份记录均保留。该故障注入未写入交接矩阵。

- 见[环境盘点](host-inventory.md)及[运行边界](operations-boundary.md)。PostgreSQL 16.15 同时验证串行和独立监听服务，集群数据库为 16.16。正式应用通过 pgx 访问数据库。
- 通过 [make verify](results/full/verify-1.txt)、[竞态检查](results/race-final.txt)和[故障回归](results/fault-final.txt)。首批记录覆盖 001–012 迁移、角色约束、Go 测试与 vet、门户构建、ShellCheck、compact 37 项和 standard 41 项资源渲染、告警及备份。追加 [013 迁移及旧账号归属测试](results/full/revoke-mode-green.txt)和[零角色增员、独立授权及撤销](results/full/auth-boundary.txt)。
- 使用 JDK 17、Maven 3.9.11 和锁定的依赖构建 WAR。已在 [Nginx → Tomcat 10.1 → Go → PostgreSQL](results/full/browser-green1.txt) 和 [K3s 离线安装](results/full/cold2-e2e5.txt)上各自验证真实浏览器操作。
- [离线重建](results/full/lab8-airgap.txt)使用全新目录、空 Go 缓存及 238 件 Maven 工件，recon、recon-load 和 ops.war 字节相同。整包镜像、压缩文件和固定输入各按发布摘要校验。实测构建号、先后次序和失败原因见[隔离验证](lab-validation.md)。
- 工程组件包供源码验证，首装使用完整的 recon-ops 发行包及[安装手册](../runbooks/install.md)。目标方仍需独立核准软件来源、包摘要、配置与物理设备。

[审批与回执中断实测](results/full/publish-crash3.txt)使用同步提交和完整页写入的 PostgreSQL 16 实例。提交过程中立即停库后，R1 保持当前且可下载，R2 保持待复核。审批、签收提交后各中止一个 HTTP 子进程，再分别停库重启。按原键重放不产生第二份批准、发件、签收或审计。该测试使用本地临时数据目录，物理断电和存储缓存持久性另验。

最新迁移 023 在 PostgreSQL 16 空库生成[数据库字典](data-dictionary.md)，含 46 张表、6 个视图和 408 个字段。[历史库重复迁移](results/full/lab28-history.txt)覆盖 150 万项差异身份、早期下载中断、历史告警、签收和跨修订处置。[门户全链路回归](results/full/control-stack2.txt)核查 12 次登录、12 次提交、双修订及双签收。[分币种复核](results/full/control-merge.txt)覆盖等差额篡改、封存后追加币种和旧版候选。控制总额查询不创建下载或回执。早期实验室介质按各自的版本记录。

## 性能与后续

rc.4 的[逐批数据](../tests/bench/k3s-1.0.0-rc.4-20261228T151916Z.ndjson)和[验收复核](results/full/rc4-k3s-review.txt)绑定本版发行清单。三轮峰值各 300 万行，最慢 Worker 142.052 秒，齐件至候选 244.904 秒，最低吞吐 21118.96 行/秒。五批合计 1500 万行、453 万条差异，全部守恒。400 万行过载先因临盘配额受限退出，恢复配额后使用原输入完成。详见[各批时长、内存、临盘及数据库测量](../tests/bench/README.md#100-rc4-实测)。

上一版[逐批数据](../tests/bench/k3s-1.0.0-rc.3-20261228T124226Z.ndjson)及[验收复核](results/full/rc3-k3s-review.txt)对应 rc.3 发行清单。三轮各 300 万行、150 万组全差异。Worker 最慢 139.985 秒，齐件至可查最慢 241.876 秒，最低吞吐每秒 21430.89 行。五批合计 1500 万行，全部通过守恒核查。详见[分项时间、资源及过载保护](../tests/bench/README.md#100-rc3-实测)。

rc.2 的性能见[历史版五批实测](../tests/bench/k3s-1.0.0-rc.2-20261228T101621Z.ndjson)与[复核记录](results/full/rc2-k3s-review.txt)。三轮峰值每轮 300 万行，最慢 Worker 142.356 秒，齐件至可查最慢 245.344 秒，最低吞吐 21073.99 行/秒。五批守恒通过。[计时差异及解释](../tests/bench/README.md#100-rc2-实测)与早期测量按环境和版本保留。

在开发机执行三轮峰值[纯核算](../tests/perf/six-parts.ndjson)，每轮 A、B 合计 300 万行共 12 片、150 万处差异。最慢 9.322 秒。直接触发扫描的[单用户数据库全差异链](../tests/bench/full-stage.ndjson)最慢 78.227 秒。两者均不含实际定时等待。

第三组[独立服务压测](../tests/bench/service-20261227T105720Z.ndjson)使用定时扫描与 HTTPS 入口。五批合计 1500 万行，落库 453 万条差异。三轮峰值均通过，最慢一轮齐件至候选 174.860 秒，含扫描校验 114.299 秒、排队 0.212 秒、Worker 60.299 秒和轮询余量。该轮 Worker 内存高水位 70.8 MiB、临盘采样 306.8 MiB、WAL 3.34 GiB，门户 P95 为 25.83 毫秒。二倍档低配额拒绝后同一输入正常处理。无 OOM，全机连续换页采样最长 1.438 秒。每轮的资源、WAL、查询计划和保护结果见[测量记录](../tests/bench/README.md)。不同环境的计时分别保留。后续按[变更演练](changes.md)和[交接手册](../runbooks/handover.md)关闭剩余项目。

[断网 K3s 实测](lab-validation.md)五批全部生成候选并通过控制表核验，但三轮峰值预算均失败。最慢齐件至可查 2361.785 秒，最慢 Worker 2246.789 秒。该环境使用无硬件加速的 QEMU。工程试验中的时限失败按实际结果保留。矩阵 A20 要求在获批目标机执行，仍为 BLOCKED。

[lab.20 本机隔离 K3s](../tests/bench/k3s-1.0.0-lab.20-20261227T181716Z.ndjson)使用定时扫描和 4 核、8 GiB 上限。1500 万行共五批，三轮峰值最慢 187.142 秒，Worker 最慢 72.253 秒，最小实测速率 41521 行/秒。备份状态和 28 项反例见[测量说明](../tests/bench/README.md)及[复核记录](results/full/lab20-k3s-review.txt)。正式运行仍须在目标环境按相同口径和真实磁盘复测。

### 本地对账的输入与复算

执行 `make acceptance CASE=A09`、`make acceptance CASE=A10` 和 `make acceptance CASE=A11`。`local-2` 记录中，Go 测试在调用引擎前对实际使用的清单与分片逐个取 SHA-256，验收程序将其落入 `inputs.json`。`make acceptance-report` 会再从合成样例文件复算并校验。

- A09 验证顺序与反序两轮。由 A 生成 B 后，分片与清单摘要应随行序变化。用范围、业务日、规则、按币种和证券的控制表及汇总重算内容摘要，两轮都要相符。
- A10 结合 `tests/golden/offset.json` 和两侧原行校验差异明细、物理行号、正负金额、参数、程序摘要和三个退出码。
- A11 使用 `tests/fixtures/multicurrency/`，按五段业务键检查单边和差异数，用整数分别累加每个币种的金额和每只证券的数量。出现跨币种合计即拒绝。

历史记录中的平铺摘要仅表示当时归档的公共样例。早期 A09 和 A11 没有记录临时文件摘要。保留这些记录，汇总时仅对新格式给出分项实测。文件摘要和业务复算可检出不一致，独立签收另行执行。
