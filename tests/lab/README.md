# 断网客机复测

适用于工程源码包。普通用户从工程根目录运行。每次新建一台一次性 Fedora 44 客机，所有业务仅限 TEST01。没有生产凭据或正式接收人。测试用变更记录明确写入 test_only=true，不能用于现场批准、影子核对或交接签字。

## 准备

- Linux x86_64，宿主空闲内存至少 10 GiB、可创建稀疏文件的临盘可用至少 25 GiB。默认 compact 演练使用 QEMU 纯软件仿真、4 个虚拟 CPU 和 8448 MiB 内存，耗时受硬件影响。standard 使用 8 个虚拟 CPU、16384 MiB 内存，临盘至少 41 GiB，客机内存文件在同一私有目录内，宿主还须保留足够内存运行 QEMU 和 Chromium。实际物理主机的性能和独立介质恢复能力另测。
- 离线准备 Fedora-Cloud-Base-Generic-44-1.7.x86_64.qcow2，583729152 字节。按发行方签名清单核实来源。程序还会对原盘和复制件核对 SHA-256 `28680fe5b371a5a82ebf43a31926e086a168e59949d03969c5093e7071f90b7f`。将已核准摘要的部署包解压到指定目录，保持程序可执行权限。
- 需要 Bash、GNU Make、Python 3.12+、Playwright 及 Chromium、OpenSSH 客户端、OpenSSL、age、NSS certutil、curl、tar、cp、blkid、e2fsprogs、iproute、genisoimage、qemu-img、qemu-system-x86_64 含用户态网络、chronyd、util-linux 和 sudo。Chromium 可通过 E2E_CHROMIUM 指定绝对路径。测试根证书只加到临时浏览器配置。
- 普通用户须有建立独立网络命名空间的权限。先检查 network.sh，入口使用 sudo -n unshare --net，提权部分只启用新空间的 lo 和低端口，随即降权。时钟进程单独取得所选非 root 时钟组，使用只读参考 PHC 和 chronyd -x，不调整宿主系统时钟。需要可信的 /dev/ptpN 时钟，时钟未同步时测试中止。宿主本身无需 K3s，无需 dnf 安装客机依赖。

```bash
export RECON_LAB_BASE=/media/input/Fedora-Cloud-Base-Generic-44-1.7.x86_64.qcow2
export RECON_LAB_RELEASE=/media/input/recon-ops-1.0.0-rc.1-linux-amd64
export RECON_LAB_SCRATCH="$HOME"
export RECON_LAB_CHRONYD=/usr/sbin/chronyd
export RECON_LAB_PHC=/dev/ptp0
make test-lab-media VERSION=1.0.0-rc.1
umask 077
set -o pipefail
make test-lab-reboot VERSION=1.0.0-rc.1 2>&1 | tee "$(mktemp "$HOME/recon-lab-result.XXXXXXXX")"
```

若只验 A18，可将最后一个目标改为 `test-lab`。在制盘与启动命令后都增加 `PROFILE=standard` 可验证标准配置。脚本不支持连接现有主机。镜像、证书、测试凭据、磁盘均在源码树外的私有临时目录内生成。运行结束后回收。强制终止宿主或进程时若目录遗留，先检查该次 QEMU 已退出，再按现场敏感材料销毁流程处理。不要提交目录内容。受控保存每次终端记录，包括失败。复测应使用新的运行号。

## 验证范围

1. `test-lab-media` 核查发行清单，检查独立网络只存在回环接口、无外部路由。新建只读光盘、系统盘写时复制层、带独立 UUID 的七个 ext4 稀疏文件、一次性 SSH 主机密钥及客户端密钥、门户证书和恢复公钥。该入口不启动客机。
2. `test-lab` 继续在空盘启动云镜像。核实 SSH 主机密钥、实例、QEMU、SELinux、时钟及安装路径，挂载客机文件系统。运行发行包的安装入口、初始账号、备份及 TEST 启用。经命名空间内的 SSH 本机转发访问 Nginx，执行发行包中八角色浏览器测试和双修订签收。复查运行版本、门户到数据库的隔离、外部仓库日志、敏感数据和重复安装前后账目、证书、PVC、Secret 及 CronJob 标识。standard 还在客机内验证 promtool、amtool 和 Prometheus 的实时采集。仅在本次新建的客机中将 API 副本数从 1 降至 0，确认 Alertmanager 收到 ApiDown 后恢复至 1，等待告警消退并核对队列和原报告。
3. `test-lab-reboot` 在以上断言通过后，先经两个隔离账号批准合成测试日历。确认一个批次已写入部分差异，按实例、PID 文件描述符、用户和容器归属限定同一客机中的 Worker。中断进程，放入另一批，再重启客机。验证启动代号发生变化、服务只读检查、恢复前数据仍被旧启动代号保护。经测试授权恢复，按 HTTPS 候选核实 30000 条金额差和另一批 1200 条完全相符。检查接管只生效一次、旧尝试无候选、历史回执没有重复、恢复重入不改闸门。按外部单调时钟记录含 SSH 请求的重启总时长，超过 900 秒判失败。
4. 通过原盘恢复后，`test-lab-reboot` 继续核验 A21。确认客机实例、测试标记、工作卷 UUID、挂载点、容量及队列，再在该临时卷上用随进程关闭的匿名文件把可用空间降至 13% 左右。真实 Worker 低于 15% 水位时应中止计算、保留原件、发出 RESOURCE_LIMIT 告警并退避。释放保留空间，检查没有干预数据库的情况下自动再试、1200 笔守恒、原报告摘要和两份回执不变。此段单独计时，不计入重启预算。

隔离环境的底层虚拟盘共用宿主物理存储。A23 仍需独立物理设备和经复核的共同恢复点。正式变更、授权、值班交接要求见 [验收报告](../../docs/acceptance.md)。

## 三台客机间的替代恢复

新版发行包包含 `ops/rebuild.sh` 时，可按上节相同准备运行 `make test-lab-rebuild VERSION=1.0.0-rc.1`。compact 至少留出 60 GiB 临盘，standard 至少 76 GiB。测试会顺序启动三台新客机，同一时间至多一台运行。只用于隔离合成数据。运行结束回收磁盘和测试密钥。实际处置、独立签署和加密介质要求见[恢复手册](../../runbooks/recovery.md)。

1. 原机按完整 A18 流程完成八角色浏览器测试、双版报告、两次签收和重复安装，执行具名备份。记录账目摘要、交付清单摘要、备份时间和数据库标识。关机退出后才允许下一台启动。
2. 隔离机只能只读挂入原备份，使用独立空工作盘。外部演练程序单独产生 TEST 标记的签名，私钥留在临时目录。通过只读验证后，仅将清单匹配的文件和 PG16 二进制逻辑数据复制到传输盘。对比原机和恢复点的业务账。停库、卸载、关闭隔离机。
3. 替代机更名为 recon-new，使用新建的七个卷和新的证书、数据库及集群身份。只读挂入传输盘，未提供账号初始化文件。实测空库门禁、独立签署材料绑定、换绑后的冻结状态、新全备、无有效旧会话、历史账目及签收一致。另以 TEST 单完成启用，原账号经新证书登录，双人审批测试日历，再补跑两批。通过 HTTPS 核查新候选和两份原回执。
4. 原机退出时共同点年龄超过 900 秒，或从原机退出到替代机完成复测并退出超过四小时，演练失败。输出为 WITNESS 的记录只包含编号、时间和摘要。时限仅对该组合成业务及当前仿真环境有效。合成审批和共享同一宿主物理盘的三个客机均不能替代现场 V05、V07 和 A23 证据。

## 两个版本的应用回退

两包的架构、卷定义和数据库迁移文件名、字节内容均须相同，版本号须不同。使用有新增迁移的版本时，先按[变更手册](../../runbooks/change.md)核查前向迁移，再选与新结构兼容的已归档应用包验证回退。复测包须先核对来源和独立摘要。

```bash
export RECON_LAB_PREVIOUS=/media/input/recon-ops-1.0.0-lab.12-linux-amd64
export RECON_LAB_RELEASE=/media/input/recon-ops-1.0.0-rc.1-linux-amd64
make test-lab-upgrade VERSION=1.0.0-rc.1
```

沿用上节制盘和时钟参数。在隔离客机上挂两张只读光盘。先从旧版安装、执行完整浏览器流程和重复安装。再用新版升级并启用，由运维测试账号经 HTTPS 提交更正补跑申请，另一个复核账号核实为待批。执行应用回退、恢复旧版调度，随后重新升级并演练一次停发和排空。每次变更前检查最新共同点并创建单独的 TEST 变更记录，每次换版后必须先看到冻结和定时任务挂起。逐次复核迁移、数据库、账号、输入、当前报告、审批、两条回执、PVC、Secret、挂载和凭据都没有意外变化。待批请求在回退、再次升级及排空后，由复核账号独立读取，和接收账号读到的回执一起比较摘要。测试不会批准该申请。测试用版本和合成变更记录不能代表上一个正式生产包、现场变更授权或 V07。

## 保存和复核客机实测

除制盘命令外，入口把每次运行单独写到 `evidence/lab-*/measurement.json`。命令末行列出本次文件。记录包含执行动作、开始时间、耗时、退出码、客机配置、测试脚本和发行清单摘要、完整控制台流的 SHA-256，以及经过字段筛选的观测值。原控制台需由操作者自行受控封存。测量文件不收录完整控制台、账号口令和业务报文。机内流程结束之后还须校验各个阶段的先后、计数、摘要和时间关系。依赖缺失或操作失败保留本次记录，下次启动产生新文件。

|运行入口|可附给需独立复核的项目|
|---|---|
|test-lab|A18|
|test-lab-reboot|A18、A22。其临盘试验补充 A21 的独立数据库自动化结果|
|test-lab-upgrade|A18、A19、A25|
|test-lab-rebuild|A18、A23|

保留相应发行目录。下面的命令由操作者传入本次生成的文件。若包在默认路径之外，同时设置 `RECON_LAB_RELEASE`，双包演练还要指定 `RECON_LAB_PREVIOUS`。

```bash
test -s "$RECON_LAB_RECORD"
make acceptance CASE=A22 RECON_LAB_RECORD="$RECON_LAB_RECORD"
make acceptance-report
```

附入结果前重新核对相应包的清单、测量文件和场景，申请审批时核对原始流摘要。普通文件可以被持有者改写，须在可信环境另存摘要。隔离测试成功时，`technical.status` 可为 PASS，但该项现场核对仍为 BLOCKED，不能替代独立签字。`tests/fixtures/lab/reboot.txt` 为 lab.12 的筛选后实测行，仅用于测试解析与异常拒绝。
