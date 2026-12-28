# 交接与独立复核

向下一班提供受控记录。普通仓库保留脱敏进度与验收索引。真实凭据、客户记录、签名私钥、解密密钥、完整日志和回执使用独立交接渠道。

1. 第二位值班人员从 README 和 [安装手册](install.md) 找到实际运行版本、配置、卷、数据库身份、K3s namespace UID、镜像 ID、证书有效期和最近两套恢复材料。核对 build、版本锁、制品摘要和签名。
2. 单独交接主体、人员、范围与角色清单。用受控方式办理密码轮换、旧会话撤销、证书替换和密钥取用验证。脱敏报告不得存储登录令牌、Cookie 或交易原文。
3. 依据 [告警](alerts.md)、[备份](backup.md)、[恢复](recovery.md) 核对当前积压、最近失败、未结对象、未知回执、回扫水位、共同恢复点、异盘介质和实际恢复耗时。独立完成一次 [故障处置](failures.md) 与交接演练。
4. 对照 [变更](change.md) 和 [回退](rollback.md) 复核 V01–V07。列出两个完整业务批次的核对结果、未关闭的 A 项、遗留风险、责任人及复测日期。未取得现场证明时如实标明。
5. `make handover-local` 仅查 27 份交付文件。独立执行后在受控 JSON 填写 operator、reviewer、completed_at、instance、release、backup_point、boot_review、recovery_test、failure_test、batch_one、batch_two、issues_register 及下述三个摘要。人员、批次分别不同，证据项填检索编号。独立复核人在站外签署生成同路径追加 .sig 的签名文件。核准公钥保存在 /etc/recon/handover-review.pub。设置 RECON_HANDOVER_RECORD 指向记录后运行 `make handover-check` 验证签名、版本和字段。最终签收由授权人员完成。

## 受控记录校验

在已安装版本的根目录，使用现场运维权限核对所选的共同恢复点，复核人独立比对恢复介质、发行来源和文档版本。执行下列命令不会生成签名或开通业务。

```bash
cd /srv/recon/current
make handover-info RECON_HANDOVER_POINT="${point:?已核准的共同恢复点名称}"
```

在签名前，将 `release_sha256`、`inventory_sha256` 和 `point_sha256` 按命令输出逐项写入 JSON。它们分别是已安装发行目录的 CHECKSUMS 摘要、当前目录 27 份交接文件清单的摘要和所列恢复点 CHECKSUMS 的摘要。使用小写 64 位十六进制。文档摘要取已安装目录的版本。另行核对交接时追加的工程实测和验收索引。换用同名介质、变更交接文件、重新选择恢复点或修改签后记录均须重新复核。

- 从已安装的 `/srv/recon/current` 执行。记录及同路径追加 `.sig` 的文件用绝对路径指定，禁止软链接。独立复核人签署原始 UTF-8 JSON 字节，使用 OpenSSL 的 SHA-256 分离签名格式。签署后不重新排版。现场须先核对公钥归属、复核人的实际身份和授权。
- operator 和 reviewer 使用人员编号，3 至 64 位英数字、下划线或短横线，首位英数字，两者不得仅大小写不同。completed_at 采用带时区的 ISO 8601 时间，不能晚于受控主机当前时刻。instance 和 release 分别取自现场实例与已安装的版本文件。
- backup_point 记录已复核的共同恢复点名称。该点的数据库标记和文件清单生成时间都必须早于或等于 completed_at。程序另核查最新共同点、所列备份版本、时间、清单、备份链和集群状态。boot_review、recovery_test、failure_test 和 issues_register 填非空的受控证据索引。人工复核人应能独立调阅各项材料。
- batch_one、batch_two 使用不同的数据库批次 ID，均为正整数。以安装版本运行、实际发布并已完成签收的两个正式批次为准。已签收的历史更正版可以留作证据，已撤回的版本不能用于交接。脚本逐接收方比对发件、送达与回执，未完成或在交接记录时间之后才签收的批次不能通过。
- `make handover-local` 仅核对交付文档清单。`make handover-check` 不替代独立操作、批准窗口、异盘介质证明或正式上线授权。

## 逐项验收的人工签收

`make acceptance CASE=A17` 等人工检查写入受阻记录和清单。保留原记录。正式复核在与发行包相符、可写的工程组件副本中办理，适用 A17–A20 和 A22–A26。站点单独保管原始凭据和业务数据，验收归档只放获准核查的证据。全程使用普通用户、Python 3.11 以上、OpenSSL 和本地文件系统。下例中的发行包已经过独立来源核准。

```bash
umask 077
export VERSION=1.0.0-rc.2 CASE=A18
export RELEASE_DIR="$PWD/dist/recon-ops-$VERSION-linux-amd64"
export RECON_REVIEW_DIR="$HOME/review-$CASE-$(date -u +%Y%m%dT%H%M%SZ)"
make acceptance-form
```

1. 表单目录须为工程和台账以外尚不存在的绝对路径，父目录受控。入口校验发行内容与工程源码，新建 0700 目录和 0600 的 `result.json`。此时状态为 NOT_RUN，不进入台账。保留预填的版本、编号、断言、任务和两份清单摘要。
2. 按[验收矩阵](../tests/acceptance/index.yaml)实际执行。填写带时区的 started_at 和正整数毫秒 elapsed_ms。observed 使用非空对象，包含受控主机标识、实际数值、现场结论及必要的材料索引。若有输入清单，input_sha256 填其 64 位小写十六进制 SHA-256。operator 与 reviewer 分别填操作员与独立复核人编号，规则同上。由复核人决定 PASS、FAIL 或 BLOCKED。后两项须填写 blocker，通过时 blocker 保留 null。
3. 附件以非空普通文件放在表单同目录，evidence 中每项填 `{"file":"文件名","sha256":"小写十六进制摘要"}`。使用 `sha256sum` 逐个核对。不能有额外文件、目录或链接。清单和自动生成的 technical.json 单独不能签收。复核人核准附件、授权边界和结论后，在受控签署端对最终 UTF-8 原文做 OpenSSL SHA-256 分离签名，返回 `review.sig`。签名和表单本身均不列入 evidence。私钥始终留在签署端。
4. 验收机通过独立渠道核准签收人和公钥，默认使用 `/etc/recon/acceptance-review.pub`。也可通过 `RECON_ACCEPTANCE_REVIEW_KEY` 指定受控的绝对路径，公钥在表单和台账以外。确认仍使用上述环境变量后执行以下命令。

```bash
make acceptance-import
make acceptance-report
```

接收程序只归档已经签署的原文。校验签名、角色分离、时间、附件和介质后，以新 UTC 运行号原子写入台账。同一原文重复导入会被拒绝。接收失败时保留现场原件并定位问题，签名后改动任何内容均需重新复核。汇总按实测开始时间选择记录，历史保留。导出时，最新人工通过记录必须同时匹配本次发行清单和源码清单。签收不能代替正式切换审批。

## 导出和复核验收索引

在受控验收目录操作。先从独立渠道核验发行包、源码和验收公钥的来源。`make acceptance-report` 重读原始记录并按带时区的执行时间取每个场景的最新结果。历史失败仍保留。正式人工通过要求有效的独立复核签名和额外附件。运行目录和结果、附件不能是软链接。报告重新生成时，以完整文件替换各自的旧汇总。

```bash
v=1.0.0-rc.2
pkg="$PWD/dist/recon-ops-$v-linux-amd64"
make acceptance-report
make evidence-package VERSION="$v" RELEASE_DIR="$pkg"
```

记下命令输出的 SHA-256 和文件名。`dist/recon-evidence-版本-摘要前缀.tar.gz` 只包含如下五份文件。只有内容改变时才产生新文件名。

|文件|核对内容|
|---|---|
|manifest.json|本次交接的发行版本、CHECKSUMS 和 SOURCE.sha256 的 SHA-256、包内其余四个文件的摘要|
|registry.json|26 个场景的要求、命令和证据类型，原始索引中的初始状态留作模板|
|history.json|每次验收的运行号、场景、UTC 时刻、状态、结果文件摘要。按实际可得字段另列提交号、源码摘要、实测制品摘要和技术实测状态|
|report.json|按场景的最新状态、计数、检查范围及可公开的数值|
|results.md|对应的脱敏 Markdown 汇总|

复核端使用同一版本的源码或组件包，以及已核验的发行目录。将收到的索引放在只读介质，先用 `sha256sum` 将文件与经独立渠道取得的摘要比对，再执行以下命令。`EVIDENCE_PACKAGE` 指向该索引文件。

```bash
make verify-evidence VERSION="$v" RELEASE_DIR="$pkg" EVIDENCE_PACKAGE="$EVIDENCE_PACKAGE"
```

复核命令在内存中读取固定文件，核查发行清单、摘要、场景及历史和最新状态的一致性。历史记录中的 `tested_release_sha256` 指当次技术验证使用的包，允许与当前交接版本不同。不能据此将旧版实测计为新版通过。受控原件、签名、执行日志、人工填写的说明和身份资料不进入此包。需要调阅时回到执行侧按运行号复核 `result.json` 及附件。跨机接收方不能仅靠索引验证签字人身份，也不能用索引授权切换。

## 装配交付目录

构建人与接收人分别保管核对记录。先完成发行、兼容回退和恢复演练，对比实际版本摘要。执行 `make acceptance-report`，按上文导出脱敏索引，将最新报告、复测结果和源码提交到本地 Git 分支。核对当前分支及历史中没有凭据、个人资料、客户记录、真实投递地址和未获授权的数据。交接版本、回退版本及两者的归档均留在 dist。普通构建账号准备 Git、Python 3.11+ 和至少 6 GiB 空闲本地磁盘。

```bash
set -euo pipefail
: "${v:?已构建版本}" "${prior:?迁移一致且完成隔离回退演练的版本}" "${EVIDENCE_PACKAGE:?导出的索引绝对路径}"
pkg="$PWD/dist/recon-ops-$v-linux-amd64"
make source-package verify-components maven-cache VERSION="$v" RELEASE_DIR="$pkg"
make delivery-package VERSION="$v" ROLLBACK_VERSION="$prior" \
    EVIDENCE_PACKAGE="$EVIDENCE_PACKAGE" DELIVERY_TMP="$PWD/dist"
```

生成目录 `dist/recon-delivery-版本-linux-amd64/`，对同名目录拒绝覆盖。生成器只选定两个发行归档、工程包和摘要、离线 Maven 包、一个脱敏索引、最新接收说明与汇总。仅将当前分支及可达历史装入 Git 包。生成时在独立目录重新解包，检查清单、文件类型、版本、迁移内容、工程源文件及可执行位与 Git、脱敏索引与最新汇总。通过后生成 delivery.json 与 SHA256SUMS 并整体移入目标路径。源码和归档需与构建时一致，记录更新后须重新生成工程包。相同迁移只证明 SQL 文件一致，应用兼容性仍需 V01、V02 演练证据。保留失败记录，禁止挪用其他版本的结论。

通过独立渠道发送版本、回退版本及 SHA256SUMS 的摘要。接收方执行[离线接收核对单](receive.md)。只交接核对过的独立目录。内部构建目录、私钥、原始验收记录、备份、数据库和临时工作区不随该目录交接。
