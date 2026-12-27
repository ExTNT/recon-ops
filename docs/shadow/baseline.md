# P27、P28 独立影子核对

每个正式范围对应独立的 SHADOW 范围、用户、收件和输出目录。不能授予领取角色，不能写正式 outbox。先在冻结实例初始化 SHADOW，完成配置和日历双人批准。仅开启影子运行，首次正式范围启用前另行授权。真实五天证据必须来自获准的独立核对方。没有旧系统时可由授权人员独立核对每笔。不能使用待测引擎生成自身的预期结果。

## 证据目录

在源码和待测输出之外设置绝对路径 RECON_SHADOW_DIR。RECON_SHADOW_INSTANCE 为主机实例号，RECON_SHADOW_TARGET 为对应正式范围 ID。每个正式范围目录用其 ID 命名。提供两把受认可且不同的公钥 `/etc/recon/shadow-source.pub`、`/etc/recon/shadow-review.pub`。来源签 `baseline.json` 生成 baseline.sig，独立复核人签 `ledger.csv` 生成 ledger.sig。签名使用 openssl dgst -sha256 的 detached 格式，密钥不得放入部署包。

|文件|必填内容|
|---|---|
|baseline.json|instance、scope_id、production_scope、rule_id 整数、config 完整核准配置、release、engine_sha256、start 首个核对起算日、approved 布尔值和 independent_origin。后者选 legacy-system 或 authorized-manual。|
|ledger.csv|使用同目录的空白表头，逐有效日一行，UTF-8，日期 ISO。source_a、source_b 填两侧清单摘要。differences、controls、summary、report、explanation 依次对应独立差异文件、控制表、摘要、被测报告清单、说明文件的 SHA-256 十六进制。|
|reference/业务日期/|由独立来源提供 differences.csv、control-totals.csv、summary.json，按输出合同原始字节和同一顺序交付。另存 explanation.md，记录每项差异、解释依据及复核结论。不能链接被测报告。|

elapsed_ms 从最后一侧齐件至候选可见，包含等待，不能短于服务端登记至候选的已观测时间。unexplained 只能在逐笔解释完成后填 0。operator 和 reviewer 用不同人员编号。日期范围必须覆盖完整审批日历，包括休市日和特殊时段。

先运行 `ops/shadow.sh prepare` 核对冻结的配置、范围身份、日历和禁投递约束。首个有效日独立签署一行后运行 `make shadow-check`。连续五个有效日签署完整清单后运行 `make shadow-verify`。归档自动化结果、外部底稿和签署证据，值班人员独立核实批准来源、生产映射一致性、原始齐件时间及报告可追溯性。核算修复、规则或可执行文件变化后重新确定起算日，保留旧台账并重新累计。程序不会代签 A24。
