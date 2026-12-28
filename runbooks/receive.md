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

### 核对自动验收所用源码

在 `delivery.json` 的 `source_checks` 中逐项查看 A01–A16 和 A21。只有最新记录通过、具有分项实测、源码摘要与交付版 `SOURCE.sha256` 的文件摘要一致时才标 `CURRENT_SOURCE`。自动验收在运行前和决定通过前分别从源码树生成这份清单。包含测试代码、Makefile 和 vendor 依赖。交接说明、后补的实测记录不计入构建输入。

`OTHER_SOURCE` 表示摘要不同，早期的局部源码摘要也会落在此类。缺少实测、缺少摘要或尚未完成的项目标 `UNMEASURED`。`FAILED` 表示最新执行失败。在相同的源码副本复测相应项目，保留旧运行号。源码核对只说明自动测试使用的构建输入，无法证明发行包已安装。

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

在上一步完整性与版本核验都通过后，留在克隆的源码根目录。以下命令只读脱敏索引，按运行号重新统计本次约定的工程测试。它分别检查 17 项自动验收、9 项隔离技术实测，以及其中 6 项涉及的发行和回退介质。A17、A24、A26 取自隔离服务或合成影子工作流。

```bash
python3 -B - "$media" <<'PY'
import json, sys
from pathlib import Path
from ops import acceptance as a, evidence_bundle as eb

base = Path(sys.argv[1]).resolve()
d = json.loads((base / "delivery.json").read_bytes())
trust = {k: d[k] for k in ("version", "source_sha256", "release_sha256")}
history, report = eb.read_verified(base / d["evidence"], a.cases(), trust,
                                   published=base / "acceptance-results.md")
auto = eb.source_checks(history, report, d["source_sha256"])
media = eb.release_checks(history, report, d["release_sha256"], d["rollback_sha256"])
tech = {x["id"]: x["technical"] for x in report["cases"] if x["id"] in a.MANUAL}
if (auto != d["source_checks"] or media != d["release_checks"] or
        (len(auto), len(tech), len(media)) != (17, 9, 6)):
    sys.exit("工程范围或索引不符")
bad = {k for k, v in auto.items() if v != "CURRENT_SOURCE"}
bad.update(k for k, v in tech.items() if v != "PASS")
for k, v in media.items():
    if v != ("CURRENT_AND_ROLLBACK" if k in eb.PAIR_CASES else "CURRENT"):
        bad.add(k)
print("验收原始状态", report["counts"])
if bad:
    sys.exit("工程测试或介质需要复查 " + " ".join(sorted(bad)))
print("工程测试已核对", len(auto) + len(tech), "项，含介质核对", len(media), "项")
PY
```

若命令列出编号，按相应运行号核对原始证据、源码与介质，再决定是否复测。A17、A24、A26 在公开索引中只有技术判定与结果摘要。还须在源码中的 `docs/acceptance.md` 核对这三项使用的程序、WAR、影子核对脚本和交接文件。免做的现场项目仍保留 `BLOCKED`。命令不签发上线许可，也不改写验收记录。

## 第三步　分清用途

|文件|用途|
|---|---|
|recon-ops-发行版本-linux-amd64.tar.gz|正式待验介质，内含安装脚本、镜像、K3s、离线依赖和运维手册。按主管部门授权选用执行环境|
|recon-ops-回退版本-linux-amd64.tar.gz|迁移序列一致的旧应用介质。确认现场版本、审批和兼容演练后才能回退。首次上线无旧系统时回到经确认的原核对流程|
|recon-components-发行版本-linux-amd64.tar.gz|工程包，含已提交源码、Go 程序、WAR 和完整工程记录。包含发行构建后补充的实测记录|
|recon-maven-发行版本.tar.gz|离线构建所需的锁定 Maven 文件。Go 依赖在源码 vendor 内|
|recon-evidence-发行版本-摘要前缀.tar.gz|脱敏验收索引。可核查历史、当前状态和摘要，原始附件由执行方保管|

在工作目录解包，保留两个不同版本的各自目录。安装前先查看最新源码中的 `docs/acceptance.md`、`docs/known-limitations.md`、`docs/changes.md` 和 `runbooks/install.md`。发行介质内的手册是当时的构建快照。以最新移交记录核对后续测量结果。版本回退与数据库灾备分别遵循 `runbooks/rollback.md` 和 `runbooks/recovery.md`。未经现场验证和独立签收，保持正式领取与发件关闭。
