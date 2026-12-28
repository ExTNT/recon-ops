# 离线接收核对单

仅在授权接收机用普通账号操作。交付目录单独存放，保持只读。另备空工作目录和至少 6 GiB 可用磁盘。用受信任渠道取得发行版本、回退版本、SHA256SUMS 自身的 SHA-256 及负责人的交接记录。任何不一致均保留介质并停止安装。包内自带的摘要无法证明发送者身份。

## 收到单个传输包时

若收到 `recon-transfer-1.0.0-rc.3-linux-amd64.tar`，先从独立渠道确认整个 tar 文件的 SHA-256。`sha256sum -c recon-transfer-1.0.0-rc.3-linux-amd64.tar.sha256` 可检查传输损坏。再以普通用户在空目录展开，进入 `recon-transfer-1.0.0-rc.3-linux-amd64/`。保留外层 `RECEIPT.md`，不要把它移入内层交付目录。外层和内层清单的摘要用途不同。

本次发行变量 `version` 为 `1.0.0-rc.3`，兼容性试验旧版 `prior` 为 `1.0.0-rc.2`。下面从 `recon-delivery-1.0.0-rc.3-linux-amd64/` 开始，`expected` 取独立核准的内层 `SHA256SUMS` 文件摘要。直接收到完整交付目录的接收方也从此处开始。另给传输归档和展开的交付目录留出空间，两者合计约 4 GiB。

## 第一步　核对完整性

下面从交付目录执行。先将变量设置为接收方核准的值。`work` 指本机空工作目录的绝对路径。检查清单自身通过后才读取其中的路径。

```bash
set -euo pipefail
media="$PWD"
: "${version:?发行版本}" "${prior:?回退版本}" "${expected:?独立取得的 SHA256SUMS 摘要}" "${work:?空工作目录}"
[[ "$expected" =~ ^[0-9a-f]{64}$ && "$work" == /* && -d "$work" ]]
printf '%s  SHA256SUMS\n' "$expected" | sha256sum -c -
sha256sum --strict -c SHA256SUMS
cat delivery.json
```

`delivery.json` 列出发行版与回退版的内部清单摘要、构建源码清单、Git 提交、迁移数量、Maven 文件数以及本次移交时的验收计数。外层压缩包摘要在 SHA256SUMS 中。请分别核对这两类摘要。`acceptance-results.md` 可直接离线阅读。

### 核对自动验收所用源码

在 `delivery.json` 的 `source_checks` 中逐项查看 A01–A16 和 A21。只有最新记录通过、具有分项实测、源码摘要与交付版 `SOURCE.sha256` 的文件摘要一致时才标 `CURRENT_SOURCE`。自动验收在运行前和决定通过前分别从源码树生成这份清单。包含测试代码、Makefile 和 vendor 依赖。交接说明、后补的实测记录不计入构建输入。

`OTHER_SOURCE` 表示摘要不同，早期的局部源码摘要也会落在此类。缺少实测、缺少摘要或尚未完成的项目标 `UNMEASURED`。`FAILED` 表示最新执行失败。先[复算工程测试覆盖](#复算本次工程测试覆盖)，仅补测受影响的项目并保留旧运行号。源码核对只说明自动测试使用的构建输入，无法证明发行包已安装。

### 核对实测使用的介质

`delivery.json` 的 `release_checks` 只比对各项**最新**技术记录与交接介质。A18、A20、A22、A23 看发行包内 `CHECKSUMS` 的摘要。A19、A25 还要求实测旧包的清单摘要与所附回退包一致。A18 只认可在目标版本上从空机安装、访问完整浏览器流程的记录。

|标记|解释|
|---|---|
|CURRENT|该技术检查使用当前发行介质|
|CURRENT_AND_ROLLBACK|该技术检查使用本次交付的两个版本|
|OTHER_MEDIA|已有技术实测，但其发行包或回退包与此次交接不符|
|UNMEASURED|没有相应的已完成技术测量|
|FAILED|最新技术检查失败|

核对时从 `report.json` 中按场景取运行号，再联查脱敏索引 `history.json` 中同一场景和运行号的 `tested_release_sha256`、`tested_prior_sha256`。介质相符只能确认测试对象。现场状态仍以 `acceptance-results.md` 及独立签收材料为准。若要重做现场演练，先保留旧记录。

## 第二步　核对各包版本

使用安装有 Bash、GNU Make、Git、sha256sum 和 Python 3.11 或更高版本的核验机，目录保持离线。克隆的是本地完整历史。禁止将接收机的客户数据或凭据放入此目录。

```bash
git clone --no-local --template= "$media/recon-ops.bundle" "$work/recon-ops"
cd "$work/recon-ops"
make verify-delivery VERSION="$version" ROLLBACK_VERSION="$prior" \
    DELIVERY_DIR="$media" DELIVERY_TMP="$work"
```

复核会在临时目录解开两个发行包、一个工程包和离线 Maven 库。逐一检查清单、五个应用镜像、SBOM、数据库迁移、Go 程序、WAR、依赖锁定、源码与 Git、验收索引和可见汇总。临时副本在正常退出时清理。此步骤不会执行包内的安装脚本，不会连接运行中的集群。

### 复算本次工程测试覆盖

在上一步完整性与版本核验通过后，留在克隆的源码根目录。以下命令按运行号复算工程测试的完成标记。它不会启动测试、连接业务库、改写验收记录或签发上线许可。

```bash
python3 -B tests/verification/completion.py --media "$media"
```

核对结果按 17 项自动验收和 9 项隔离技术实测分别判断。6 项涉及实装的检查要求对应的发行介质，双向切换还要求一致的回退介质。A17、A24、A26 的文件摘要由执行方从受控记录摘录，接收时比对源码、Go 程序和 WAR，结合 `docs/acceptance.md` 查看逐项核对记录。免做的现场工作仍为 `BLOCKED`。

`1.0.0-rc.3` 的 [17 项自动测试](../docs/results/full/rc3-source-cases.txt)全部使用当版源码。接收时应看到 17 项 `CURRENT_SOURCE`。旧版 `rc.1` 有 14 项数据库实测复用了构建输入差异仅涉及客机测试的记录，本版没有使用这一例外。

`source_checks` 保留原有的逐字节判断。复核早期记录时，`OTHER_SOURCE` 仅在以下条件全部满足时可作为数据库测试的已完成记录复用。

1. 按最新运行号检出原始通过记录及实测字段，完整 Git 历史可以重算该次 SOURCE.sha256，当前源码与发行清单一致。
2. 执行的是索引中的 PostgreSQL 测试，构建输入的全部差异都在已复核的六个客机测试文件内。改动路径逐一列在 `docs/results/tested-发行版本.json` 的 `excluded_guest_changes` 中。
3. 无关的改动仅涉及客机人员及会话核对。业务代码、数据库迁移、构建文件、依赖、输入和数据库测试代码必须完全一致。客机、性能、单机核算等场景不使用此例外。

退出 0 表示工程测试完成，3 表示仍有待核项，2 表示无法核实。若有异常，保留介质并按编号检查对应的运行记录。现场结论以授权材料为准。

## 第三步　分清用途

|文件|用途|
|---|---|
|recon-ops-发行版本-linux-amd64.tar.gz|正式待验介质，内含安装脚本、镜像、K3s、离线依赖和运维手册。按主管部门授权选用执行环境|
|recon-ops-回退版本-linux-amd64.tar.gz|迁移序列一致的旧应用介质。确认现场版本、审批和兼容演练后才能回退。首次上线无旧系统时回到经确认的原核对流程|
|recon-components-发行版本-linux-amd64.tar.gz|工程包，含已提交源码、Go 程序、WAR 和完整工程记录。包含发行构建后补充的实测记录|
|recon-maven-发行版本.tar.gz|离线构建所需的锁定 Maven 文件。Go 依赖在源码 vendor 内|
|recon-evidence-发行版本-摘要前缀.tar.gz|脱敏验收索引。可核查历史、当前状态和摘要，原始附件由执行方保管|

在工作目录解包，保留两个不同版本的各自目录。安装前先查看最新源码中的 `docs/acceptance.md`、`docs/known-limitations.md`、`docs/changes.md` 和 `runbooks/install.md`。发行介质内的手册是当时的构建快照。以最新移交记录核对后续测量结果。版本回退与数据库灾备分别遵循 `runbooks/rollback.md` 和 `runbooks/recovery.md`。未经现场验证和独立签收，保持正式领取与发件关闭。
