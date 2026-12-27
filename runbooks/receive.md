# 离线接收核对单

仅在授权接收机用普通账号操作。交付目录单独存放，保持只读。另备空工作目录和至少 6 GiB 可用磁盘。用受信任渠道取得发行版本、回退版本、SHA256SUMS 自身的 SHA-256 及负责人的交接记录。任何不一致均保留介质并停止安装。包内自带的摘要无法证明发送者身份。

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

## 第二步　核对各包版本

使用安装有 Git 和 Python 3.11 或更高版本的核验机，目录保持离线。克隆的是本地完整历史。禁止将接收机的客户数据或凭据放入此目录。

```bash
git clone --no-local --template= "$media/recon-ops.bundle" "$work/recon-ops"
cd "$work/recon-ops"
make verify-delivery VERSION="$version" ROLLBACK_VERSION="$prior" \
    DELIVERY_DIR="$media" DELIVERY_TMP="$work"
```

复核会在临时目录解开两个发行包、一个工程包和离线 Maven 库。逐一检查清单、五个应用镜像、SBOM、数据库迁移、Go 程序、WAR、依赖锁定、源码与 Git、验收索引和可见汇总。临时副本在正常退出时清理。此步骤不会执行包内的安装脚本，不会连接运行中的集群。

## 第三步　分清用途

|文件|用途|
|---|---|
|recon-ops-发行版本-linux-amd64.tar.gz|正式待验介质，内含安装脚本、镜像、K3s、离线依赖和运维手册。按主管部门授权选用执行环境|
|recon-ops-回退版本-linux-amd64.tar.gz|迁移序列一致的旧应用介质。确认现场版本、审批和兼容演练后才能回退。首次上线无旧系统时回到经确认的原核对流程|
|recon-components-发行版本-linux-amd64.tar.gz|工程包，含已提交源码、Go 程序、WAR 和完整工程记录。包含发行构建后补充的实测记录|
|recon-maven-发行版本.tar.gz|离线构建所需的锁定 Maven 文件。Go 依赖在源码 vendor 内|
|recon-evidence-发行版本-摘要前缀.tar.gz|脱敏验收索引。可核查历史、当前状态和摘要，原始附件由执行方保管|

在工作目录解包，保留两个不同版本的各自目录。安装前先查看最新源码中的 `docs/acceptance.md`、`docs/known-limitations.md`、`docs/changes.md` 和 `runbooks/install.md`。发行介质内的手册是当时的构建快照。以最新移交记录核对后续测量结果。版本回退与数据库灾备分别遵循 `runbooks/rollback.md` 和 `runbooks/recovery.md`。未经现场验证和独立签收，保持正式领取与发件关闭。
