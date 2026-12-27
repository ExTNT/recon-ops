# P27、P28 独立影子核对

每个正式范围对应独立的 SHADOW 范围、用户、收件和输出目录。不能授予领取角色，不能写正式 outbox。先在冻结实例初始化 SHADOW，完成配置和日历双人批准。仅开启影子运行，首次正式范围启用前另行授权。真实五天证据必须来自获准的独立核对方。没有旧系统时可由授权人员独立核对每笔。不能使用待测引擎生成自身的预期结果。

## 证据目录

在源码和待测输出之外设置绝对路径 RECON_SHADOW_DIR。RECON_SHADOW_INSTANCE 为主机实例号，RECON_SHADOW_TARGET 为对应正式范围 ID。每个正式范围目录用其 ID 命名。提供两把受认可且不同的公钥 `/etc/recon/shadow-source.pub`、`/etc/recon/shadow-review.pub`。来源签 `baseline.json` 生成 baseline.sig，独立复核人签 `ledger.csv` 生成 ledger.sig。签名使用 openssl dgst -sha256 的 detached 格式，签名私钥不得放入部署包。程序比较两把公钥的规范化编码，并直接解析已验证的原始字节。记录文件使用独立的绝对路径和普通文件，不能使用软链接。

|文件|必填内容|
|---|---|
|baseline.json|instance、scope_id、production_scope、rule_id 整数、config 完整核准配置、release、engine_sha256、start 首个核对起算日、approved 布尔值和 independent_origin。后者选 legacy-system 或 authorized-manual。|
|ledger.csv|使用同目录的空白表头，逐有效日一行，UTF-8，日期 ISO。source_a、source_b 填两侧清单摘要。differences、controls、summary、report、explanation 依次对应独立差异文件、控制表、摘要、被测报告清单、说明文件的 SHA-256 十六进制。|
|reference/业务日期/|由独立来源提供 differences.csv、control-totals.csv、summary.json，按输出合同原始字节和同一顺序交付。另存 explanation.md，记录每项差异、解释依据及复核结论。不能链接被测报告。|

elapsed_ms 从最后一侧齐件至候选可见，包含等待，不能短于服务端登记至候选的已观测时间。unexplained 只能在逐笔解释完成后填 0。operator 和 reviewer 填不同的人员编号，按 3–64 位英数字、下划线或短横线登记，首位英数字。不能仅大小写不同。首行和列数必须与受控表头完全匹配。日期范围必须覆盖完整审批日历，包括休市日和特殊时段。

先运行 `ops/shadow.sh prepare` 核对冻结的配置、范围身份、日历和禁投递约束。首个有效日独立签署一行后运行 `make shadow-check`。连续五个有效日签署完整清单后运行 `make shadow-verify`。归档自动化结果、外部底稿和签署证据，值班人员独立核实批准来源、生产映射一致性、原始齐件时间及报告可追溯性。核算修复、规则或可执行文件变化后重新确定起算日，保留旧台账并重新累计。程序不会代签 A24。


## 放行时的范围比对

正式范围首次启用及重新启用，须先冻结运行开关。影子范围按独立账号和目录先行验证，正式范围可以保留为禁用状态。正式配置批准后，其时区、交易字段映射、到达和交付时刻必须与核验所用规则相同。正式日历保留起算日至第五个有效日之间的完整历史，包含休市及特殊时段，生产起算日可另行指定。执行放行时自动核对全部已启用的正式范围，跳过仍禁用的范围。每个启用范围都必须有对应的独立基准与五日台账。

核验开始时登记实例、启动代号、开关版本及各范围的模式、启用状态、规则号和版本。审批写入与放行使用同一运行开关锁，最终写入前核对登记摘要。若此期间规则、授权或开关改变，会拒绝放行。核对实际配置和变更记录后重新执行受控检查。

## 工程复测

`make test-shadow` 创建临时 PostgreSQL 16 数据库，按计划第 1.2 节两笔成交手工列出的正反偏差核对完整 CSV、摘要及控制表。覆盖两个休市日、一个特殊时刻、双人角色、两侧上传、首日和五日两次校验。审批后核对发件、领取和回执均为零。测试源、复核密钥、台账和目录在结束时销毁。正式入口仍从固定站点目录读取两把独立公钥及真实归档。见[隔离回归](../results/full/shadow-chain-green.txt)。本项不签发 A24，不得复用测试日期或密钥。
