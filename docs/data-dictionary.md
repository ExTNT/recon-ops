# PostgreSQL 数据字典

在 PostgreSQL 16 的空库执行 23 次迁移后读取系统目录。共 46 张表、6 个视图、408 个字段。

按范围授权，业务日按范围时区解释。时间戳保存绝对时刻。视图空值由来源和连接方式决定。编号字段的序列不承诺连续。

逐笔数据及清单字段见[成交口径](../contracts/trades-v1.md)，状态流转见[状态说明](state-transitions.md)。授权与密钥保护见[权限矩阵](rbac.md)。

执行 `make dictionary` 更新，`make check-dictionary` 检查差异。两个命令仅使用新建的隔离数据库。

## 实例与规则

### `schema_migration`

迁移执行账。版本连续且摘要须与程序完全一致。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`version`|`integer`|是|—|从 1 开始连续递增的迁移编号|
|`checksum`|`text`|是|—|对应 SQL 文件的 SHA-256 摘要|
|`installed_at`|`timestamp with time zone`|否|`now()`|数据库迁移提交所在事务的时间|

- 约束 `PRIMARY KEY (version)`

### `system_gate`

单一实例写入门禁。启动标识变化后要重新核验。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`singleton`|`boolean`|是|`true`|限制门禁表只存一条记录的真值键|
|`instance_id`|`text`|是|—|与主机卷标及数据库一致的实例号|
|`boot_id`|`text`|是|—|放行时记录的 Linux 启动标识|
|`frozen`|`boolean`|是|`true`|是否冻结相应范围的写入或发布|
|`reason`|`text`|是|`'INITIAL'::text`|操作依据或处置说明|
|`version`|`bigint`|是|`1`|并发控制或审批绑定的对象版本|

- 约束 `UNIQUE (instance_id)`
- 约束 `PRIMARY KEY (singleton)`
- 约束 `CHECK (singleton)`

### `scope`

独立核对范围、运行模式及当前已批准规则。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`text`|是|—|跨数据库、路径和权限统一使用的业务范围标识|
|`mode`|`text`|是|—|运行范围模式|
|`enabled`|`boolean`|是|`false`|是否启用|
|`rule_id`|`bigint`|否|—|已批准规则编号|
|`version`|`bigint`|是|`1`|并发控制或审批绑定的对象版本|

- 约束 `CHECK (id ~ '^[A-Za-z0-9_-]{3,64}$'::text)`
- 约束 `FOREIGN KEY (id, rule_id) REFERENCES rule_version(scope_id, id)`
- 约束 `CHECK (mode = ANY (ARRAY['TEST'::text, 'PRODUCTION'::text, 'SHADOW'::text]))`
- 约束 `PRIMARY KEY (id)`

### `source`

范围允许的两侧数据来源。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`scope_id`|`text`|是|—|核对范围标识|
|`source`|`text`|是|—|来源 A 或 B|

- 约束 `PRIMARY KEY (scope_id, source)`
- 约束 `FOREIGN KEY (scope_id) REFERENCES scope(id)`
- 约束 `CHECK (source = ANY (ARRAY['A'::text, 'B'::text]))`

### `config_version`

规则或授权的变更申请。两种变更互斥。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('config_version_id_seq'::regclass)`|本表或来源表的记录标识|
|`scope_id`|`text`|是|—|核对范围标识|
|`config`|`jsonb`|否|—|含时区、日历、时限、映射、负责人及保留期的规则|
|`grant_change`|`jsonb`|否|—|拟变更的账号、角色和启用标记|
|`reason`|`text`|是|—|操作依据或处置说明|
|`actor`|`text`|是|—|执行账号或系统任务|
|`version`|`bigint`|是|—|并发控制或审批绑定的对象版本|
|`state`|`text`|是|`'PENDING'::text`|当前处理状态，流转条件见状态迁移说明|
|`created_at`|`timestamp with time zone`|是|`now()`|记录创建时刻|

- 约束 `CHECK ((config IS NULL) <> (grant_change IS NULL))`
- 约束 `PRIMARY KEY (id)`
- 约束 `FOREIGN KEY (scope_id) REFERENCES scope(id)`
- 约束 `CHECK (state = ANY (ARRAY['PENDING'::text, 'APPROVED'::text, 'REJECTED'::text]))`
- 附加索引 `CREATE INDEX list_decisions ON public.config_version USING btree (scope_id, id)`

### `rule_version`

复核通过后的不可变业务规则快照。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|—|本表或来源表的记录标识|
|`scope_id`|`text`|是|—|核对范围标识|
|`config`|`jsonb`|是|—|含时区、日历、时限、映射、负责人及保留期的规则|
|`created_at`|`timestamp with time zone`|是|`now()`|记录创建时刻|

- 约束 `FOREIGN KEY (id) REFERENCES config_version(id)`
- 约束 `PRIMARY KEY (id)`
- 约束 `FOREIGN KEY (scope_id) REFERENCES scope(id)`
- 约束 `UNIQUE (scope_id, id)`
- 触发器 `append_only`

### `calendar_day`

按规则版本的开市、休市或特殊到件时刻。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`rule_id`|`bigint`|是|—|已批准规则编号|
|`business_date`|`date`|是|—|按范围时区确定的业务日|
|`kind`|`text`|是|—|OPEN、CLOSED 或特殊到件时刻|

- 约束 `PRIMARY KEY (rule_id, business_date)`
- 约束 `FOREIGN KEY (rule_id) REFERENCES rule_version(id)`
- 触发器 `append_only`

## 接入与归档

### `expected_delivery`

按业务日和来源预建的应到项目，保留退役记录。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('expected_delivery_id_seq'::regclass)`|本表或来源表的记录标识|
|`scope_id`|`text`|是|—|核对范围标识|
|`business_date`|`date`|是|—|按范围时区确定的业务日|
|`source`|`text`|是|—|来源 A 或 B|
|`file_type`|`text`|是|`'trades'::text`|核对文件类型|
|`rule_id`|`bigint`|是|—|已批准规则编号|
|`arrival`|`timestamp with time zone`|是|—|约定的到件截止时刻|
|`deadline`|`timestamp with time zone`|是|—|交付截止时刻|
|`state`|`text`|是|`'EXPECTED'::text`|当前处理状态，流转条件见状态迁移说明|
|`created_at`|`timestamp with time zone`|是|`now()`|记录创建时刻|
|`retired`|`boolean`|是|`false`|日历变化后已退出应到统计|

- 约束 `CHECK (file_type = 'trades'::text)`
- 约束 `PRIMARY KEY (id)`
- 约束 `UNIQUE (scope_id, business_date, source, file_type)`
- 约束 `FOREIGN KEY (scope_id, rule_id) REFERENCES rule_version(scope_id, id)`
- 约束 `FOREIGN KEY (scope_id, source) REFERENCES source(scope_id, source)`
- 约束 `CHECK (state = ANY (ARRAY['EXPECTED'::text, 'RECEIVED'::text, 'VALIDATED'::text, 'QUARANTINED'::text]))`
- 附加索引 `CREATE INDEX active_expected ON public.expected_delivery USING btree (scope_id, business_date, source) WHERE (NOT retired)`
- 附加索引 `CREATE INDEX expected_due ON public.expected_delivery USING btree (scope_id, arrival) WHERE (state <> 'VALIDATED'::text)`

### `upload`

门户提交的单份文件登记，同版本同名内容不可替换。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('upload_id_seq'::regclass)`|本表或来源表的记录标识|
|`scope_id`|`text`|是|—|核对范围标识|
|`business_date`|`date`|是|—|按范围时区确定的业务日|
|`source`|`text`|是|—|来源 A 或 B|
|`source_version`|`integer`|是|—|供方文件修订号|
|`name`|`text`|是|—|文件名，不含目录|
|`actor`|`text`|是|—|执行账号或系统任务|
|`digest`|`text`|是|—|对应内容的 SHA-256 摘要|
|`created_at`|`timestamp with time zone`|否|`now()`|记录创建时刻|

- 约束 `PRIMARY KEY (id)`
- 约束 `UNIQUE (scope_id, business_date, source, source_version, name)`
- 约束 `FOREIGN KEY (scope_id, source) REFERENCES source(scope_id, source)`

### `ingest_cursor`

发现文件变化的缓存。最终依据为已封存的原件及登记。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`scope_id`|`text`|是|—|核对范围标识|
|`business_date`|`date`|是|—|按范围时区确定的业务日|
|`source`|`text`|是|—|来源 A 或 B|
|`source_version`|`integer`|是|—|供方文件修订号|
|`channel`|`text`|是|—|本地投递目录或门户上传目录|
|`stamp`|`text`|是|—|输入目录文件身份摘要，用于避免重复发现|
|`names`|`jsonb`|是|—|发现时的文件名集合|
|`archive_key`|`text`|是|—|原件归档卷内的相对定位键|
|`updated_at`|`timestamp with time zone`|是|`clock_timestamp()`|最后一次变动时刻|

- 约束 `FOREIGN KEY (archive_key) REFERENCES input_manifest(archive_key)`
- 约束 `CHECK (channel = ANY (ARRAY['inbox'::text, 'uploads'::text]))`
- 约束 `CHECK (jsonb_typeof(names) = 'array'::text)`
- 约束 `PRIMARY KEY (scope_id, business_date, source, source_version, channel)`
- 约束 `FOREIGN KEY (scope_id, source) REFERENCES source(scope_id, source)`
- 约束 `CHECK (source_version > 0)`
- 约束 `CHECK (stamp ~ '^[0-9a-f]{64}$'::text)`
- 触发器 `finish_observation`

### `input_manifest`

清单接收、归档、验证结果及安全错误定位。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('input_manifest_id_seq'::regclass)`|本表或来源表的记录标识|
|`scope_id`|`text`|是|—|核对范围标识|
|`business_date`|`date`|是|—|按范围时区确定的业务日|
|`source`|`text`|是|—|来源 A 或 B|
|`source_version`|`integer`|是|—|供方文件修订号|
|`digest`|`text`|是|—|对应内容的 SHA-256 摘要|
|`archive_key`|`text`|是|—|原件归档卷内的相对定位键|
|`manifest`|`jsonb`|否|—|接收的清单结构|
|`actor`|`text`|是|—|执行账号或系统任务|
|`state`|`text`|是|—|当前处理状态，流转条件见状态迁移说明|
|`error_code`|`text`|否|—|业务或依赖错误码|
|`part_no`|`integer`|否|—|清单内从 1 开始的分片号|
|`line`|`bigint`|否|—|出错的逻辑行号|
|`created_at`|`timestamp with time zone`|是|`now()`|记录创建时刻|

- 约束 `UNIQUE (archive_key)`
- 约束 `PRIMARY KEY (id)`
- 约束 `UNIQUE (scope_id, business_date, source, source_version, archive_key)`
- 约束 `FOREIGN KEY (scope_id, source) REFERENCES source(scope_id, source)`
- 约束 `CHECK (source_version > 0)`
- 约束 `CHECK (state = ANY (ARRAY['RECEIVED'::text, 'VALIDATED'::text, 'QUARANTINED'::text]))`
- 附加索引 `CREATE UNIQUE INDEX input_accepted ON public.input_manifest USING btree (scope_id, business_date, source, source_version) WHERE (state = 'VALIDATED'::text)`
- 附加索引 `CREATE INDEX list_input ON public.input_manifest USING btree (scope_id, id DESC)`

### `input_file`

校验后的不可变原始分片。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`manifest_id`|`bigint`|是|—|所引用的输入清单编号|
|`part_no`|`integer`|是|—|清单内从 1 开始的分片号|
|`name`|`text`|是|—|文件名，不含目录|
|`digest`|`text`|是|—|对应内容的 SHA-256 摘要|
|`bytes`|`bigint`|否|—|原始字节数|
|`records`|`bigint`|否|—|数据笔数，不含表头|

- 约束 `CHECK (bytes > 0)`
- 约束 `FOREIGN KEY (manifest_id) REFERENCES input_manifest(id)`
- 约束 `CHECK (part_no > 0)`
- 约束 `PRIMARY KEY (manifest_id, part_no)`
- 约束 `CHECK (records >= 0)`
- 附加索引 `CREATE INDEX list_manifest_parts ON public.input_file USING btree (manifest_id, name)`
- 触发器 `append_only`

### `input_snapshot`

本次计算选中的两侧清单与规则，补跑时可复用。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('input_snapshot_id_seq'::regclass)`|本表或来源表的记录标识|
|`scope_id`|`text`|是|—|核对范围标识|
|`business_date`|`date`|是|—|按范围时区确定的业务日|
|`rule_id`|`bigint`|是|—|已批准规则编号|
|`a`|`bigint`|是|—|选定的 A 侧输入清单编号|
|`b`|`bigint`|是|—|选定的 B 侧输入清单编号|
|`created_at`|`timestamp with time zone`|是|`now()`|记录创建时刻|

- 约束 `FOREIGN KEY (a) REFERENCES input_manifest(id)`
- 约束 `FOREIGN KEY (b) REFERENCES input_manifest(id)`
- 约束 `CHECK (a <> b)`
- 约束 `PRIMARY KEY (id)`
- 约束 `UNIQUE (scope_id, business_date, a, b, rule_id)`
- 约束 `UNIQUE (scope_id, business_date, id)`
- 约束 `FOREIGN KEY (scope_id, rule_id) REFERENCES rule_version(scope_id, id)`
- 触发器 `append_only`
- 触发器 `snapshot_identity`

### `snapshot_file`

快照实际包含的分片关联。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`snapshot_id`|`bigint`|是|—|输入快照编号|
|`source`|`text`|是|—|来源 A 或 B|
|`part_no`|`integer`|是|—|清单内从 1 开始的分片号|
|`manifest_id`|`bigint`|是|—|所引用的输入清单编号|

- 约束 `FOREIGN KEY (manifest_id, part_no) REFERENCES input_file(manifest_id, part_no)`
- 约束 `PRIMARY KEY (snapshot_id, source, part_no)`
- 约束 `FOREIGN KEY (snapshot_id) REFERENCES input_snapshot(id)`
- 约束 `CHECK (source = ANY (ARRAY['A'::text, 'B'::text]))`
- 触发器 `append_only`
- 触发器 `snapshot_part`

## 调度与核算

### `scan_cursor`

范围级成功扫描水位和巡检时间。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`scope_id`|`text`|是|—|核对范围标识|
|`watermark`|`date`|否|—|已处理的业务日水位|
|`scan_at`|`timestamp with time zone`|否|—|最近一次成功扫描时刻|

- 约束 `PRIMARY KEY (scope_id)`
- 约束 `FOREIGN KEY (scope_id) REFERENCES scope(id)`

### `pending_input`

按来源、业务日、版本和通道保存待登记进度。接收和校验以正式收件记录为准。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('pending_input_id_seq'::regclass)`|本表或来源表的记录标识|
|`scope_id`|`text`|是|—|核对范围标识|
|`business_date`|`date`|是|—|按范围时区确定的业务日|
|`source`|`text`|是|—|来源 A 或 B|
|`source_version`|`integer`|是|—|供方文件修订号|
|`channel`|`text`|是|—|本地投递目录或门户上传目录|
|`state`|`text`|是|—|待交清单、待扫描、待齐分片或待补前版|
|`observed_parts`|`integer`|是|—|上传已登记或扫描看到的就绪分片数|
|`manifest_present`|`boolean`|是|—|已看到完成清单，尚不保证有效|
|`part_count`|`integer`|否|—|完成清单声明的分片总数，尚未解析时为空|
|`missing_parts`|`integer[]`|是|`'{}'::integer[]`|扫描发现的缺失分片编号，按序排列|
|`observed_at`|`timestamp with time zone`|是|`clock_timestamp()`|数据库取样时刻|

- 约束 `CHECK (channel = ANY (ARRAY['inbox'::text, 'uploads'::text]))`
- 约束 `CHECK (manifest_present = (state <> 'WAITING_MANIFEST'::text))`
- 约束 `CHECK (part_count IS NULL AND (state = ANY (ARRAY['WAITING_MANIFEST'::text, 'PENDING_SCAN'::text])) AND cardinality(missing_parts) = 0 OR part_count IS NOT NULL AND (state = ANY (ARRAY['WAITING_PARTS'::text, 'WAITING_PREDECESSOR'::text])) AND (observed_parts + cardinality(missing_parts)) = part_count AND valid_missing_parts(missing_parts, part_count) AND (state = 'WAITING_PARTS'::text) = (cardinality(missing_parts) > 0))`
- 约束 `CHECK (observed_parts >= 0)`
- 约束 `CHECK (part_count >= 1 AND part_count <= 1000)`
- 约束 `PRIMARY KEY (id)`
- 约束 `UNIQUE (scope_id, business_date, source, source_version, channel)`
- 约束 `FOREIGN KEY (scope_id, source) REFERENCES source(scope_id, source)`
- 约束 `CHECK (source_version > 0)`
- 约束 `CHECK (state = ANY (ARRAY['WAITING_MANIFEST'::text, 'PENDING_SCAN'::text, 'WAITING_PARTS'::text, 'WAITING_PREDECESSOR'::text]))`
- 附加索引 `CREATE INDEX pending_input_scope ON public.pending_input USING btree (scope_id, id DESC)`

### `day_control`

业务日的并发控制行、目标修订、当前版指针及差异计数。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`scope_id`|`text`|是|—|核对范围标识|
|`business_date`|`date`|是|—|按范围时区确定的业务日|
|`target_revision`|`integer`|是|`0`|允许执行及发布的目标修订|
|`current_report_id`|`bigint`|否|—|当前有效报告，未发布或已撤回时为空|
|`frozen`|`boolean`|是|`false`|是否冻结相应范围的写入或发布|
|`reason`|`text`|否|—|操作依据或处置说明|
|`version`|`bigint`|是|`1`|并发控制或审批绑定的对象版本|
|`published_cases`|`bigint`|是|`0`|所有已发布修订中出现过的不同差异身份数|
|`closed_cases`|`bigint`|是|`0`|当前修订下已确认关闭的差异数|

- 约束 `CHECK (closed_cases >= 0 AND closed_cases <= published_cases)`
- 约束 `PRIMARY KEY (scope_id, business_date)`
- 约束 `FOREIGN KEY (scope_id, business_date, current_report_id) REFERENCES report(scope_id, business_date, id)`
- 约束 `FOREIGN KEY (scope_id) REFERENCES scope(id)`

### `batch`

绑定输入快照的处理批次。业务日内修订号唯一。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('batch_id_seq'::regclass)`|本表或来源表的记录标识|
|`scope_id`|`text`|是|—|核对范围标识|
|`business_date`|`date`|是|—|按范围时区确定的业务日|
|`revision`|`integer`|是|—|本业务日的修订号|
|`snapshot_id`|`bigint`|是|—|输入快照编号|
|`state`|`text`|是|`'QUEUED'::text`|当前处理状态，流转条件见状态迁移说明|
|`fence_token`|`bigint`|是|`0`|批次递增的写入令牌，必须与当前尝试一致|
|`deadline`|`timestamp with time zone`|是|—|交付截止时刻|
|`available_at`|`timestamp with time zone`|否|`now()`|进入可领取状态的最早时刻|
|`created_at`|`timestamp with time zone`|否|`now()`|记录创建时刻|
|`actor`|`text`|是|—|执行账号或系统任务|
|`reason`|`text`|是|—|操作依据或处置说明|
|`error_code`|`text`|否|—|业务或依赖错误码|
|`version`|`bigint`|是|`1`|并发控制或审批绑定的对象版本|

- 约束 `PRIMARY KEY (id)`
- 约束 `CHECK (revision > 0)`
- 约束 `FOREIGN KEY (scope_id, business_date) REFERENCES day_control(scope_id, business_date)`
- 约束 `UNIQUE (scope_id, business_date, id)`
- 约束 `UNIQUE (scope_id, business_date, revision)`
- 约束 `FOREIGN KEY (scope_id, business_date, snapshot_id) REFERENCES input_snapshot(scope_id, business_date, id)`
- 约束 `CHECK (state = ANY (ARRAY['QUEUED'::text, 'RUNNING'::text, 'FAILED'::text, 'REVIEW_PENDING'::text, 'PUBLISHED'::text, 'REJECTED'::text, 'SUPERSEDED'::text, 'CANCELLED'::text]))`
- 附加索引 `CREATE INDEX forecast_work ON public.batch USING btree (id) WHERE (state = ANY (ARRAY['QUEUED'::text, 'RUNNING'::text]))`
- 附加索引 `CREATE INDEX list_batch ON public.batch USING btree (scope_id, id DESC)`
- 附加索引 `CREATE INDEX per_day_revision ON public.batch USING btree (scope_id, business_date, revision DESC) INCLUDE (id)`
- 附加索引 `CREATE INDEX queue ON public.batch USING btree (available_at, deadline, id) WHERE (state = 'QUEUED'::text)`

### `batch_forecast`

按批次保存最近一次排队和完工预测。仅当前构建及未过期的相同批次版本可展示，不参与领取和发布决策。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`batch_id`|`bigint`|是|—|所属批次|
|`batch_version`|`bigint`|是|—|估计时观察到的批次行版本|
|`observed_at`|`timestamp with time zone`|是|—|数据库取样时刻|
|`build`|`text`|是|—|执行程序的构建版本|
|`input_rows`|`bigint`|是|—|该快照双方全部分片记录数|
|`sample_count`|`integer`|是|—|采用的同构建近期成功尝试数|
|`history_rows`|`bigint`|是|—|吞吐量样本输入总行数|
|`history_us`|`bigint`|是|—|吞吐量样本处理总微秒数|
|`floor_us`|`bigint`|是|—|样本最短处理微秒数，给零成交和极小批次保留封存时间|
|`projected_at`|`timestamp with time zone`|否|—|预计完成核算的时刻。无样本或超过估计窗口时为空|
|`beyond_window`|`boolean`|是|—|预计完成时间超过 720 小时观察窗口|
|`status`|`text`|是|—|暂无基准、预计按时、预计超时、窗口外或已逾期|

- 约束 `FOREIGN KEY (batch_id) REFERENCES batch(id)`
- 约束 `CHECK (batch_version > 0)`
- 约束 `CHECK (sample_count = 0 AND history_rows = 0 AND history_us = 0 AND floor_us = 0 AND (status = ANY (ARRAY['NO_HISTORY'::text, 'OVERDUE'::text])) AND NOT beyond_window AND projected_at IS NULL OR sample_count > 0 AND history_rows > 0 AND history_us >= floor_us AND floor_us > 0 AND status <> 'NO_HISTORY'::text AND beyond_window = (projected_at IS NULL))`
- 约束 `CHECK (projected_at IS NULL OR projected_at > observed_at AND projected_at <= (observed_at + '720:00:00'::interval))`
- 约束 `CHECK (status <> 'OUT_OF_WINDOW'::text OR beyond_window)`
- 约束 `CHECK (status <> 'ON_TIME'::text OR NOT beyond_window)`
- 约束 `CHECK (floor_us >= 0)`
- 约束 `CHECK (history_rows >= 0)`
- 约束 `CHECK (history_us >= 0)`
- 约束 `CHECK (input_rows >= 0)`
- 约束 `PRIMARY KEY (batch_id)`
- 约束 `CHECK (sample_count >= 0 AND sample_count <= 20)`
- 约束 `CHECK (status = ANY (ARRAY['NO_HISTORY'::text, 'ON_TIME'::text, 'AT_RISK'::text, 'OUT_OF_WINDOW'::text, 'OVERDUE'::text]))`
- 附加索引 `CREATE INDEX recent_forecast ON public.batch_forecast USING btree (observed_at) WHERE (status = ANY (ARRAY['AT_RISK'::text, 'OVERDUE'::text]))`

### `attempt`

一次执行及其租约。旧令牌失效后不能更新进度或封存。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('attempt_id_seq'::regclass)`|本表或来源表的记录标识|
|`batch_id`|`bigint`|是|—|所属批次|
|`attempt_no`|`integer`|是|—|同批次内的尝试序号|
|`fence_token`|`bigint`|是|—|批次递增的写入令牌，必须与当前尝试一致|
|`state`|`text`|是|—|当前处理状态，流转条件见状态迁移说明|
|`created_at`|`timestamp with time zone`|是|`now()`|记录创建时刻|
|`heartbeat_at`|`timestamp with time zone`|否|`now()`|最近成功续约时刻|
|`lease_until`|`timestamp with time zone`|是|—|租约到期时刻|
|`progress`|`bigint`|否|`0`|本次已登记的差异条数|
|`build`|`text`|是|—|执行程序的构建版本|
|`error_code`|`text`|否|—|业务或依赖错误码|
|`finished_at`|`timestamp with time zone`|否|—|执行结束时刻|
|`new_cases`|`bigint`|是|`0`|本尝试首次引入的身份数，只有发布后才累计|

- 约束 `UNIQUE (batch_id, attempt_no)`
- 约束 `UNIQUE (batch_id, fence_token)`
- 约束 `FOREIGN KEY (batch_id) REFERENCES batch(id)`
- 约束 `UNIQUE (batch_id, id)`
- 约束 `CHECK (new_cases >= 0 AND new_cases <= progress)`
- 约束 `PRIMARY KEY (id)`
- 约束 `CHECK (state = ANY (ARRAY['RUNNING'::text, 'FAILED'::text, 'LEASE_LOST'::text, 'CANCELLED'::text, 'SUCCEEDED'::text]))`
- 附加索引 `CREATE UNIQUE INDEX active_attempt ON public.attempt USING btree (batch_id) WHERE (state = 'RUNNING'::text)`
- 附加索引 `CREATE INDEX expired ON public.attempt USING btree (lease_until) WHERE (state = 'RUNNING'::text)`
- 附加索引 `CREATE INDEX recent_service ON public.attempt USING btree (build, finished_at DESC, id DESC) WHERE ((state = 'SUCCEEDED'::text) AND (finished_at > created_at))`

### `replay_preview`

原快照重试或更正修订的预览，绑定当时的控制版本。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('replay_preview_id_seq'::regclass)`|本表或来源表的记录标识|
|`scope_id`|`text`|是|—|核对范围标识|
|`business_date`|`date`|是|—|按范围时区确定的业务日|
|`mode`|`text`|是|—|补跑方式，原快照重试或输入更正|
|`snapshot_id`|`bigint`|是|—|输入快照编号|
|`version`|`bigint`|是|—|并发控制或审批绑定的对象版本|
|`actor`|`text`|是|—|执行账号或系统任务|
|`expected_current_report_id`|`bigint`|是|—|操作所绑定的当前报告，0 表示无|
|`created_at`|`timestamp with time zone`|否|`now()`|记录创建时刻|

- 约束 `CHECK (mode = ANY (ARRAY['CORRECTION'::text, 'RETRY'::text]))`
- 约束 `PRIMARY KEY (id)`
- 约束 `FOREIGN KEY (scope_id, business_date, snapshot_id) REFERENCES input_snapshot(scope_id, business_date, id)`

### `replay_request`

关联预览并由独立复核人决定的补跑申请。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('replay_request_id_seq'::regclass)`|本表或来源表的记录标识|
|`scope_id`|`text`|是|—|核对范围标识|
|`business_date`|`date`|是|—|按范围时区确定的业务日|
|`preview_id`|`bigint`|是|—|补跑预览编号|
|`actor`|`text`|是|—|执行账号或系统任务|
|`reason`|`text`|是|—|操作依据或处置说明|
|`version`|`bigint`|是|—|并发控制或审批绑定的对象版本|
|`state`|`text`|是|`'PENDING'::text`|当前处理状态，流转条件见状态迁移说明|
|`created_at`|`timestamp with time zone`|否|`now()`|记录创建时刻|

- 约束 `PRIMARY KEY (id)`
- 约束 `FOREIGN KEY (preview_id) REFERENCES replay_preview(id)`
- 约束 `UNIQUE (preview_id)`
- 附加索引 `CREATE INDEX request_history ON public.replay_request USING btree (scope_id, id)`

### `stage_diff`

按执行尝试隔离的逐笔差异，未发布时不可进入差异工作台。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`attempt_id`|`bigint`|是|—|执行尝试编号|
|`key`|`text`|是|—|标准化成交键|
|`kind`|`text`|是|—|差异类型，D 为双边不同，L 和 R 为单边|
|`reasons`|`text[]`|是|—|逐字段的规范化差异原因集合|
|`a`|`jsonb`|否|—|A 侧逐笔数据，缺边为空|
|`b`|`jsonb`|否|—|B 侧逐笔数据，缺边为空|

- 约束 `FOREIGN KEY (attempt_id) REFERENCES attempt(id)`
- 约束 `CHECK ((kind = 'R'::text) = (a IS NULL) AND (kind = 'L'::text) = (b IS NULL))`
- 约束 `CHECK (kind = ANY (ARRAY['D'::text, 'L'::text, 'R'::text]))`
- 约束 `PRIMARY KEY (attempt_id, key)`
- 触发器 `append_only`

### `control_total`

每次封存逐币种对照双方清单，金额与差额均为最小单位。封存后禁止追加，按证券的数量控制见报告明细。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`attempt_id`|`bigint`|是|—|执行尝试编号|
|`unit`|`text`|是|—|控制总额的币种|
|`amount_a`|`numeric(38,0)`|是|—|A 侧按币种最小单位的总额|
|`amount_b`|`numeric(38,0)`|是|—|B 侧按币种最小单位的总额|
|`delta`|`numeric(38,0)`|是|—|A 侧总额减 B 侧总额|

- 约束 `FOREIGN KEY (attempt_id) REFERENCES attempt(id)`
- 约束 `CHECK ((amount_a - amount_b) = delta)`
- 约束 `PRIMARY KEY (attempt_id, unit)`
- 触发器 `append_only`
- 触发器 `restrict_control_insert`

### `candidate`

已封存、守恒且有摘要的候选制品。审核不复制逐笔明细。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('candidate_id_seq'::regclass)`|本表或来源表的记录标识|
|`batch_id`|`bigint`|是|—|所属批次|
|`attempt_id`|`bigint`|是|—|执行尝试编号|
|`artifact`|`text`|是|—|私有报告卷内的相对定位键|
|`digest`|`text`|是|—|候选清单及制品校验使用的封存摘要|
|`content_digest`|`text`|是|—|不受封存时间影响的报告内容摘要|
|`summary`|`jsonb`|是|—|笔数、分类、金额、结果及守恒标记|
|`version`|`bigint`|是|—|并发控制或审批绑定的对象版本|
|`expected_current_report_id`|`bigint`|是|—|操作所绑定的当前报告，0 表示无|
|`created_at`|`timestamp with time zone`|否|`now()`|记录创建时刻|

- 约束 `UNIQUE (artifact)`
- 约束 `UNIQUE (attempt_id)`
- 约束 `FOREIGN KEY (batch_id, attempt_id) REFERENCES attempt(batch_id, id)`
- 约束 `UNIQUE (batch_id, id)`
- 约束 `PRIMARY KEY (id)`
- 约束 `CHECK ((summary ->> 'conserved'::text) = 'true'::text)`
- 约束 `CHECK (summary ? 'conserved'::text AND jsonb_typeof(summary -> 'conserved'::text) = 'boolean'::text)`
- 附加索引 `CREATE INDEX lookup_candidate ON public.candidate USING btree (batch_id)`
- 触发器 `append_only`
- 触发器 `require_candidate_totals`

## 报告与差异

### `report`

经批准产生的报告版本。正式读取还须匹配当日当前版指针。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('report_id_seq'::regclass)`|本表或来源表的记录标识|
|`scope_id`|`text`|是|—|核对范围标识|
|`business_date`|`date`|是|—|按范围时区确定的业务日|
|`batch_id`|`bigint`|是|—|所属批次|
|`candidate_id`|`bigint`|是|—|封存候选编号|
|`state`|`text`|是|`'CURRENT'::text`|当前处理状态，流转条件见状态迁移说明|
|`version`|`bigint`|是|`1`|并发控制或审批绑定的对象版本|
|`created_at`|`timestamp with time zone`|否|`now()`|记录创建时刻|

- 约束 `FOREIGN KEY (batch_id, candidate_id) REFERENCES candidate(batch_id, id)`
- 约束 `UNIQUE (batch_id)`
- 约束 `UNIQUE (candidate_id)`
- 约束 `PRIMARY KEY (id)`
- 约束 `FOREIGN KEY (scope_id, business_date, batch_id) REFERENCES batch(scope_id, business_date, id)`
- 约束 `UNIQUE (scope_id, business_date, id)`
- 约束 `CHECK (state = ANY (ARRAY['CURRENT'::text, 'WITHDRAWN'::text, 'SUPERSEDED'::text]))`
- 附加索引 `CREATE INDEX list_report ON public.report USING btree (scope_id, id DESC)`
- 附加索引 `CREATE INDEX lookup_report ON public.report USING btree (scope_id, business_date, id)`
- 附加索引 `CREATE UNIQUE INDEX official ON public.report USING btree (scope_id, business_date) WHERE (state = 'CURRENT'::text)`

### `report_event`

发布、被替代、撤回等历史事件。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('report_event_id_seq'::regclass)`|本表或来源表的记录标识|
|`report_id`|`bigint`|是|—|对应报告版本的编号|
|`action`|`text`|是|—|记录的业务动作或决定|
|`actor`|`text`|是|—|执行账号或系统任务|
|`reason`|`text`|是|—|操作依据或处置说明|
|`created_at`|`timestamp with time zone`|否|`now()`|记录创建时刻|

- 约束 `PRIMARY KEY (id)`
- 约束 `FOREIGN KEY (report_id) REFERENCES report(id)`
- 触发器 `append_only`

### `withdrawal`

当前报告撤回申请，按版本复核。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('withdrawal_id_seq'::regclass)`|本表或来源表的记录标识|
|`scope_id`|`text`|是|—|核对范围标识|
|`business_date`|`date`|是|—|按范围时区确定的业务日|
|`report_id`|`bigint`|是|—|对应报告版本的编号|
|`actor`|`text`|是|—|执行账号或系统任务|
|`reason`|`text`|是|—|操作依据或处置说明|
|`version`|`bigint`|是|—|并发控制或审批绑定的对象版本|
|`state`|`text`|是|`'PENDING'::text`|当前处理状态，流转条件见状态迁移说明|
|`created_at`|`timestamp with time zone`|否|`now()`|记录创建时刻|

- 约束 `PRIMARY KEY (id)`
- 约束 `FOREIGN KEY (report_id) REFERENCES report(id)`
- 附加索引 `CREATE UNIQUE INDEX pending_withdrawal ON public.withdrawal USING btree (report_id) WHERE (state = 'PENDING'::text)`

### `approval`

复核人对指定对象版本及摘要作出的独立决定。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('approval_id_seq'::regclass)`|本表或来源表的记录标识|
|`scope_id`|`text`|是|—|核对范围标识|
|`object_type`|`text`|是|—|被复核的业务对象类型|
|`object_id`|`bigint`|是|—|被复核的对象编号|
|`action`|`text`|是|—|记录的业务动作或决定|
|`digest`|`text`|是|—|对应内容的 SHA-256 摘要|
|`version`|`bigint`|是|—|并发控制或审批绑定的对象版本|
|`reviewer`|`text`|是|—|独立审核人标识|
|`reason`|`text`|是|—|操作依据或处置说明|
|`created_at`|`timestamp with time zone`|否|`now()`|记录创建时刻|

- 约束 `UNIQUE (object_type, object_id, action, digest, version, reviewer)`
- 约束 `PRIMARY KEY (id)`
- 约束 `FOREIGN KEY (scope_id) REFERENCES scope(id)`
- 触发器 `append_only`

### `recon_case`

按范围、业务日、成交键、类型及原因集合复用的差异身份。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('recon_case_id_seq'::regclass)`|本表或来源表的记录标识|
|`scope_id`|`text`|是|—|核对范围标识|
|`business_date`|`date`|是|—|按范围时区确定的业务日|
|`key`|`text`|是|—|标准化成交键|
|`kind`|`text`|是|—|差异类型，D 为双边不同，L 和 R 为单边|
|`reasons`|`text[]`|是|—|逐字段的规范化差异原因集合|
|`state`|`text`|是|`'OPEN'::text`|当前处理状态，流转条件见状态迁移说明|
|`assignee`|`text`|否|—|差异责任人账号|
|`submitter`|`text`|否|—|提交处置结果的账号|
|`version`|`bigint`|是|`1`|并发控制或审批绑定的对象版本|
|`due`|`timestamp with time zone`|是|—|差异处理到期时刻|
|`created_at`|`timestamp with time zone`|否|`now()`|记录创建时刻|
|`handled_revision`|`integer`|是|`0`|最近明确处置的修订号|

- 约束 `PRIMARY KEY (id)`
- 约束 `UNIQUE (scope_id, business_date, key, kind, reasons)`
- 约束 `CHECK (state = ANY (ARRAY['OPEN'::text, 'ASSIGNED'::text, 'SUBMITTED'::text, 'CLOSED'::text, 'REOPENED'::text, 'DISAPPEARED'::text]))`
- 附加索引 `CREATE INDEX case_manual_state ON public.recon_case USING btree (scope_id, state, id DESC) WHERE (state = ANY (ARRAY['ASSIGNED'::text, 'SUBMITTED'::text, 'CLOSED'::text, 'REOPENED'::text]))`
- 附加索引 `CREATE INDEX case_owner ON public.recon_case USING btree (scope_id, assignee, state, due, id)`
- 附加索引 `CREATE INDEX case_reason ON public.recon_case USING gin (reasons)`
- 附加索引 `CREATE INDEX list_case ON public.recon_case USING btree (scope_id, id DESC)`
- 触发器 `match_transition`

### `case_occurrence`

同一差异在各次执行中的出现记录。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`case_id`|`bigint`|是|—|差异身份编号|
|`attempt_id`|`bigint`|是|—|执行尝试编号|
|`key`|`text`|是|—|标准化成交键|

- 约束 `FOREIGN KEY (attempt_id, key) REFERENCES stage_diff(attempt_id, key)`
- 约束 `FOREIGN KEY (case_id) REFERENCES recon_case(id)`
- 约束 `PRIMARY KEY (case_id, attempt_id)`
- 附加索引 `CREATE INDEX by_attempt ON public.case_occurrence USING btree (attempt_id, case_id)`
- 触发器 `append_only`

### `case_event`

处置动作与证据说明。018 起追加操作前后状态、责任人和提交人，绑定操作时有效报告和修订号。旧事件的新增字段留空。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('case_event_id_seq'::regclass)`|本表或来源表的记录标识|
|`case_id`|`bigint`|是|—|差异身份编号|
|`actor`|`text`|是|—|执行账号或系统任务|
|`action`|`text`|是|—|记录的业务动作或决定|
|`reason`|`text`|是|—|操作依据或处置说明|
|`version`|`bigint`|是|—|并发控制或审批绑定的对象版本|
|`created_at`|`timestamp with time zone`|否|`now()`|记录创建时刻|
|`report_id`|`bigint`|否|—|对应报告版本的编号|
|`revision`|`integer`|否|—|本业务日的修订号|
|`row_version`|`bigint`|否|—|差异身份行自身的乐观锁版本|
|`previous_state`|`text`|否|—|操作前工作台的有效状态，含自动消失或重开|
|`result_state`|`text`|否|—|本次操作完成后的差异状态|
|`previous_assignee`|`text`|否|—|操作前的责任人账号|
|`assignee`|`text`|否|—|差异责任人账号|
|`previous_submitter`|`text`|否|—|操作前最近一次提交处置的账号|
|`submitter`|`text`|否|—|提交处置结果的账号|

- 约束 `TRIGGER DEFERRABLE INITIALLY DEFERRED`
- 约束 `FOREIGN KEY (case_id) REFERENCES recon_case(id)`
- 约束 `PRIMARY KEY (id)`
- 约束 `FOREIGN KEY (report_id) REFERENCES report(id)`
- 附加索引 `CREATE INDEX case_history ON public.case_event USING btree (case_id, id)`
- 附加索引 `CREATE UNIQUE INDEX case_transition ON public.case_event USING btree (case_id, row_version) WHERE (row_version IS NOT NULL)`
- 触发器 `append_only`
- 触发器 `applied_transition`
- 触发器 `capture_transition`

### `case_work` 视图

基于有效报告历史的差异视图，计算消失待复核和重新出现。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|视来源|—|本表或来源表的记录标识|
|`scope_id`|`text`|视来源|—|核对范围标识|
|`business_date`|`date`|视来源|—|按范围时区确定的业务日|
|`key`|`text`|视来源|—|标准化成交键|
|`kind`|`text`|视来源|—|差异类型，D 为双边不同，L 和 R 为单边|
|`reasons`|`text[]`|视来源|—|逐字段的规范化差异原因集合|
|`assignee`|`text`|视来源|—|差异责任人账号|
|`submitter`|`text`|视来源|—|提交处置结果的账号|
|`created_at`|`timestamp with time zone`|视来源|—|记录创建时刻|
|`due`|`timestamp with time zone`|视来源|—|差异处理到期时刻|
|`version`|`bigint`|视来源|—|差异行与业务日控制行的组合版本，提交时需原样回传|
|`row_version`|`bigint`|视来源|—|差异身份行自身的乐观锁版本|
|`revision`|`integer`|视来源|—|本业务日的修订号|
|`report_id`|`bigint`|视来源|—|对应报告版本的编号|
|`a`|`jsonb`|视来源|—|A 侧逐笔数据，缺边为空|
|`b`|`jsonb`|视来源|—|B 侧逐笔数据，缺边为空|
|`state`|`text`|视来源|—|当前处理状态，流转条件见状态迁移说明|
|`current_revision`|`integer`|视来源|—|当前有效报告的修订号|

### `checked_attempt_cases` 视图

从差异出现记录和历次发布重算新增身份数，供迁移和恢复校验。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`attempt_id`|`bigint`|视来源|—|执行尝试编号|
|`new_cases`|`bigint`|视来源|—|本尝试首次引入的身份数，只有发布后才累计|

### `checked_day_cases` 视图

独立聚合已经发布的身份及当前已结数量，供计数复核。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`scope_id`|`text`|视来源|—|核对范围标识|
|`business_date`|`date`|视来源|—|按范围时区确定的业务日|
|`published_cases`|`bigint`|视来源|—|所有已发布修订中出现过的不同差异身份数|
|`closed_cases`|`bigint`|视来源|—|当前修订下已确认关闭的差异数|

## 领取与签收

### `outbox`

发布事务建立的待发事件，按身份去重，未知状态需逐项核查。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('outbox_id_seq'::regclass)`|本表或来源表的记录标识|
|`report_id`|`bigint`|是|—|对应报告版本的编号|
|`recipient`|`text`|是|—|被分配的领取账号|
|`event_type`|`text`|是|`'REPORT'::text`|待投递的事件类型|
|`state`|`text`|是|`'PENDING'::text`|当前处理状态，流转条件见状态迁移说明|
|`tries`|`integer`|是|`0`|已尝试处理的次数|
|`next_at`|`timestamp with time zone`|否|`now()`|下一次可处理时间|
|`created_at`|`timestamp with time zone`|否|`now()`|记录创建时刻|

- 约束 `PRIMARY KEY (id)`
- 约束 `FOREIGN KEY (report_id) REFERENCES report(id)`
- 约束 `UNIQUE (report_id, recipient, event_type)`
- 约束 `CHECK (state = ANY (ARRAY['PENDING'::text, 'SENT'::text, 'FROZEN'::text, 'UNKNOWN'::text]))`
- 附加索引 `CREATE INDEX wait_send ON public.outbox USING btree (state, next_at, id)`

### `delivery`

指定领取人与实际报告版本的分配及有效期限。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('delivery_id_seq'::regclass)`|本表或来源表的记录标识|
|`report_id`|`bigint`|是|—|对应报告版本的编号|
|`recipient`|`text`|是|—|被分配的领取账号|
|`state`|`text`|是|`'AVAILABLE'::text`|当前处理状态，流转条件见状态迁移说明|
|`deadline`|`timestamp with time zone`|是|—|本次分配的签收截止时刻|
|`created_at`|`timestamp with time zone`|否|`now()`|记录创建时刻|

- 约束 `PRIMARY KEY (id)`
- 约束 `FOREIGN KEY (report_id) REFERENCES report(id)`
- 约束 `UNIQUE (report_id, recipient)`
- 约束 `CHECK (state = ANY (ARRAY['AVAILABLE'::text, 'ACKED'::text, 'FROZEN'::text, 'OVERDUE'::text]))`
- 附加索引 `CREATE INDEX delivery_recipient ON public.delivery USING btree (recipient, id DESC)`
- 附加索引 `CREATE INDEX overdue_delivery ON public.delivery USING btree (deadline) WHERE (state = ANY (ARRAY['AVAILABLE'::text, 'OVERDUE'::text]))`

### `receipt`

不可变签收凭证。每个分配最多一笔。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('receipt_id_seq'::regclass)`|本表或来源表的记录标识|
|`delivery_id`|`bigint`|是|—|报告分配编号|
|`created_at`|`timestamp with time zone`|否|`now()`|记录创建时刻|

- 约束 `FOREIGN KEY (delivery_id) REFERENCES delivery(id)`
- 约束 `UNIQUE (delivery_id)`
- 约束 `PRIMARY KEY (id)`
- 触发器 `append_only`

### `download_attempt`

每次下载以开始事件为标识。只允许一次终态和一次有效确认或人工复核。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`start_event_id`|`bigint`|是|—|下载开始事件编号，旧版未配平时指该分配的第一条相关历史事件|
|`delivery_id`|`bigint`|是|—|报告分配编号|
|`request_id`|`text`|否|—|请求跟踪号|
|`boot_id`|`text`|否|—|下载开始时的主机启动代号|
|`opened_at`|`timestamp with time zone`|是|`clock_timestamp()`|本次传输登记时刻，旧记录为最早相关时间|
|`outcome`|`text`|是|`'IN_PROGRESS'::text`|传输中、完成、结果未知或旧版待核查|
|`terminal_event_id`|`bigint`|否|—|本次下载完成或中断的事件编号|
|`confirmation_id`|`bigint`|否|—|确认同一报告和领取人的后续签收事件编号|
|`review_event_id`|`bigint`|否|—|独立复核后的下载核查事件编号|

- 约束 `CHECK (outcome = 'LEGACY'::text AND request_id IS NULL AND boot_id IS NULL OR outcome <> 'LEGACY'::text AND request_id IS NOT NULL AND boot_id IS NOT NULL AND length(request_id) >= 1 AND length(request_id) <= 128 AND length(boot_id) > 0)`
- 约束 `CHECK ((outcome = ANY (ARRAY['COMPLETE'::text, 'UNKNOWN'::text])) = (terminal_event_id IS NOT NULL))`
- 约束 `CHECK (confirmation_id IS NULL OR outcome = 'UNKNOWN'::text)`
- 约束 `CHECK (review_event_id IS NULL OR outcome <> 'COMPLETE'::text)`
- 约束 `CHECK (num_nonnulls(confirmation_id, review_event_id) <= 1)`
- 约束 `FOREIGN KEY (confirmation_id) REFERENCES delivery_event(id)`
- 约束 `FOREIGN KEY (delivery_id) REFERENCES delivery(id)`
- 约束 `CHECK (outcome = ANY (ARRAY['IN_PROGRESS'::text, 'COMPLETE'::text, 'UNKNOWN'::text, 'LEGACY'::text]))`
- 约束 `PRIMARY KEY (start_event_id)`
- 约束 `FOREIGN KEY (review_event_id) REFERENCES delivery_event(id)`
- 约束 `UNIQUE (review_event_id)`
- 约束 `FOREIGN KEY (start_event_id) REFERENCES delivery_event(id)`
- 约束 `FOREIGN KEY (terminal_event_id) REFERENCES delivery_event(id)`
- 约束 `UNIQUE (terminal_event_id)`
- 附加索引 `CREATE INDEX pending_download_by_delivery ON public.download_attempt USING btree (delivery_id, opened_at) WHERE ((outcome <> 'COMPLETE'::text) AND (confirmation_id IS NULL) AND (review_event_id IS NULL))`
- 触发器 `download_transition`

### `pending_download` 视图

阻止替代、撤回与重新放行的下载。包含传输中、结果未知和旧版未配平记录。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`start_event_id`|`bigint`|视来源|—|下载开始事件编号，旧版未配平时指该分配的第一条相关历史事件|
|`delivery_id`|`bigint`|视来源|—|报告分配编号|
|`report_id`|`bigint`|视来源|—|对应报告版本的编号|
|`scope_id`|`text`|视来源|—|核对范围标识|
|`business_date`|`date`|视来源|—|按范围时区确定的业务日|
|`recipient`|`text`|视来源|—|被分配的领取账号|
|`outcome`|`text`|视来源|—|传输中、完成、结果未知或旧版待核查|
|`opened_at`|`timestamp with time zone`|视来源|—|本次传输登记时刻，旧记录为最早相关时间|

### `delivery_event`

分配、下载开始、下载结果、逾期、签收及冻结历史。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('delivery_event_id_seq'::regclass)`|本表或来源表的记录标识|
|`delivery_id`|`bigint`|是|—|报告分配编号|
|`action`|`text`|是|—|记录的业务动作或决定|
|`actor`|`text`|是|—|执行账号或系统任务|
|`created_at`|`timestamp with time zone`|否|`now()`|记录创建时刻|

- 约束 `FOREIGN KEY (delivery_id) REFERENCES delivery(id)`
- 约束 `PRIMARY KEY (id)`
- 约束 `TRIGGER DEFERRABLE INITIALLY DEFERRED`
- 附加索引 `CREATE INDEX historical_claims ON public.delivery_event USING btree (delivery_id, action, created_at)`
- 触发器 `append_only`
- 触发器 `download_pair`

## 权限与审计

### `principal`

内部账号及人员标识。撤权不清除账号的环境归属。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`username`|`text`|是|—|内部账号|
|`person`|`text`|是|—|用于审批职责分离的人员唯一标识|
|`hash`|`text`|是|—|加盐口令摘要，仅供认证模块读取|
|`enabled`|`boolean`|是|`true`|是否启用|
|`failures`|`integer`|否|`0`|当前锁定周期累计登录失败次数|
|`locked_until`|`timestamp with time zone`|否|—|连续失败后的临时锁定截止时刻|
|`provision_mode`|`text`|是|—|开户或迁移后固定的运行模式|

- 约束 `PRIMARY KEY (username)`
- 约束 `CHECK (provision_mode = ANY (ARRAY['TEST'::text, 'SHADOW'::text, 'PRODUCTION'::text]))`

### `role_grant`

按主体和范围即时核验的角色授权。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`username`|`text`|是|—|内部账号|
|`scope_id`|`text`|是|—|核对范围标识|
|`role`|`text`|是|—|该范围授予的角色|

- 约束 `PRIMARY KEY (username, scope_id, role)`
- 约束 `CHECK (role = ANY (ARRAY['ADMIN'::text, 'OPS'::text, 'HANDLER'::text, 'REVIEWER'::text, 'RECIPIENT'::text, 'AUDITOR'::text, 'SOURCE_A'::text, 'SOURCE_B'::text]))`
- 约束 `FOREIGN KEY (scope_id) REFERENCES scope(id)`
- 约束 `FOREIGN KEY (username) REFERENCES principal(username)`
- 触发器 `isolate_scope`

### `session`

短期登录会话，仅保存令牌摘要。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`token_hash`|`text`|是|—|高熵会话令牌的 SHA-256 摘要|
|`username`|`text`|是|—|内部账号|
|`expires_at`|`timestamp with time zone`|是|—|会话过期时刻|
|`revoked`|`boolean`|是|`false`|会话已被撤销|

- 约束 `PRIMARY KEY (token_hash)`
- 约束 `FOREIGN KEY (username) REFERENCES principal(username)`
- 附加索引 `CREATE INDEX session_expiry ON public.session USING btree (expires_at)`

### `api_idempotency`

已提交的业务请求摘要、返回状态及首次结果。排除登录。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`actor`|`text`|是|—|执行账号或系统任务|
|`scope_id`|`text`|是|—|核对范围标识|
|`operation`|`text`|是|—|请求方法及应用路径|
|`key`|`text`|是|—|业务请求的 Idempotency-Key|
|`digest`|`text`|是|—|规范化请求体、查询参数及文件内容的绑定摘要|
|`request_id`|`text`|是|—|请求跟踪号|
|`response`|`jsonb`|是|—|已提交操作的首次 JSON 响应|
|`status`|`integer`|是|—|首次响应的 HTTP 状态码|
|`created_at`|`timestamp with time zone`|否|`now()`|记录创建时刻|

- 约束 `UNIQUE (actor, request_id)`
- 约束 `PRIMARY KEY (actor, scope_id, operation, key)`

### `evidence_hold`

追加记录业务范围的调查保全及逐项解除，包含申请人、独立复核人和签名所覆盖的变更单摘要。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`change_id`|`text`|是|—|独立签署的变更编号|
|`scope_id`|`text`|是|—|核对范围标识|
|`instance_id`|`text`|是|—|与主机卷标及数据库一致的实例号|
|`releases`|`text`|否|—|被本次解除的原保全编号，发起保全时为空|
|`operator_id`|`text`|是|—|变更发起人员标识|
|`reviewer`|`text`|是|—|独立审核人标识|
|`approval_sha256`|`text`|是|—|签署的变更记录字节摘要|
|`created_at`|`timestamp with time zone`|是|`clock_timestamp()`|记录创建时刻|

- 约束 `CHECK (approval_sha256 ~ '^[0-9a-f]{64}$'::text)`
- 约束 `CHECK (change_id ~ '^[A-Za-z0-9_-]{3,64}$'::text)`
- 约束 `CHECK (lower(reviewer) <> lower(operator_id))`
- 约束 `CHECK (releases IS NULL OR releases <> change_id)`
- 约束 `CHECK (operator_id ~ '^[A-Za-z0-9][A-Za-z0-9_-]{2,63}$'::text)`
- 约束 `PRIMARY KEY (change_id)`
- 约束 `UNIQUE (releases)`
- 约束 `CHECK (reviewer ~ '^[A-Za-z0-9][A-Za-z0-9_-]{2,63}$'::text)`
- 约束 `UNIQUE (scope_id, change_id)`
- 约束 `FOREIGN KEY (scope_id) REFERENCES scope(id)`
- 约束 `FOREIGN KEY (scope_id, releases) REFERENCES evidence_hold(scope_id, change_id)`
- 触发器 `append_only`

### `active_evidence_hold` 视图

尚未解除的保全。存在任一记录时停止回收该范围过期的临时证据。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`change_id`|`text`|视来源|—|独立签署的变更编号|
|`scope_id`|`text`|视来源|—|核对范围标识|
|`created_at`|`timestamp with time zone`|视来源|—|记录创建时刻|

### `audit_event`

身份、授权、业务及运维动作的脱敏审计记录。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('audit_event_id_seq'::regclass)`|本表或来源表的记录标识|
|`scope_id`|`text`|否|—|核对范围标识|
|`actor`|`text`|是|—|执行账号或系统任务|
|`request_id`|`text`|是|—|请求跟踪号|
|`action`|`text`|是|—|记录的业务动作或决定|
|`detail`|`jsonb`|是|—|脱敏的审计详情|
|`created_at`|`timestamp with time zone`|是|`now()`|记录创建时刻|

- 约束 `PRIMARY KEY (id)`
- 附加索引 `CREATE INDEX audit_lookup ON public.audit_event USING btree (request_id)`
- 附加索引 `CREATE INDEX audit_scope ON public.audit_event USING btree (scope_id, id DESC)`
- 触发器 `append_only`

### `alert`

按业务对象去重的业务告警。确认与解除分开。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('alert_id_seq'::regclass)`|本表或来源表的记录标识|
|`scope_id`|`text`|是|—|核对范围标识|
|`business_date`|`date`|是|—|按范围时区确定的业务日|
|`code`|`text`|是|—|告警原因码|
|`object_key`|`text`|是|—|告警对应的业务对象键|
|`state`|`text`|是|`'OPEN'::text`|当前处理状态，流转条件见状态迁移说明|
|`version`|`bigint`|是|`1`|并发控制或审批绑定的对象版本|
|`actor`|`text`|否|—|执行账号或系统任务|
|`created_at`|`timestamp with time zone`|否|`now()`|记录创建时刻|
|`last_seen`|`timestamp with time zone`|否|`now()`|最近一次检测到异常的时刻|
|`closed_at`|`timestamp with time zone`|否|—|告警解除时刻|
|`acknowledged_at`|`timestamp with time zone`|否|—|运维认领时间，早期未记录的时间保留为空|
|`recovered_at`|`timestamp with time zone`|否|—|故障恢复核实时间|
|`resolved_by`|`text`|否|—|确认恢复的独立复核人，自动恢复时为空|
|`last_reminded_at`|`timestamp with time zone`|否|—|最近一次对仍未关闭事项的提醒时间|
|`reminder_count`|`integer`|是|`0`|本次告警累计提醒次数|

- 约束 `PRIMARY KEY (id)`
- 约束 `CHECK (reminder_count >= 0)`
- 约束 `FOREIGN KEY (scope_id) REFERENCES scope(id)`
- 约束 `CHECK ((state = ANY (ARRAY['OPEN'::text, 'ACKNOWLEDGED'::text, 'CLOSED'::text])) AND (state = 'CLOSED'::text) = (closed_at IS NOT NULL) AND (state <> 'ACKNOWLEDGED'::text OR actor IS NOT NULL) AND (reminder_count = 0) = (last_reminded_at IS NULL))`
- 约束 `TRIGGER DEFERRABLE INITIALLY DEFERRED`
- 约束 `TRIGGER DEFERRABLE INITIALLY DEFERRED`
- 附加索引 `CREATE INDEX alert_due ON public.alert USING btree (COALESCE(last_reminded_at, created_at), id) WHERE (closed_at IS NULL)`
- 附加索引 `CREATE INDEX list_alert ON public.alert USING btree (scope_id, id DESC)`
- 附加索引 `CREATE UNIQUE INDEX ongoing ON public.alert USING btree (scope_id, business_date, code, object_key) WHERE (closed_at IS NULL)`
- 触发器 `check_alert`
- 触发器 `record_alert`
- 触发器 `verify_automatic_recovery`
- 触发器 `verify_forecast_alert`

### `alert_event`

业务告警按对象保存首次发现、认领、每次提醒、恢复和关闭事件。仅由数据库触发器追加。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|是|`nextval('alert_event_id_seq'::regclass)`|本表或来源表的记录标识|
|`alert_id`|`bigint`|是|—|关联的告警编号|
|`event_type`|`text`|是|—|首次记录、认领、提醒、恢复或关闭|
|`occurred_at`|`timestamp with time zone`|否|—|告警事件发生时间，旧告警没有记录时留空|
|`actor`|`text`|否|—|执行账号或系统任务|
|`legacy`|`boolean`|是|`false`|是否从早期告警的可核验字段导入|
|`reminder_no`|`integer`|是|`0`|本条提醒的顺序编号，非提醒事件为 0|

- 约束 `UNIQUE (alert_id, event_type, reminder_no)`
- 约束 `FOREIGN KEY (alert_id) REFERENCES alert(id)`
- 约束 `CHECK (event_type = 'REMINDER'::text AND reminder_no > 0 OR event_type <> 'REMINDER'::text AND reminder_no = 0)`
- 约束 `CHECK (legacy OR occurred_at IS NOT NULL)`
- 约束 `CHECK (event_type = ANY (ARRAY['OPEN'::text, 'ACKNOWLEDGED'::text, 'REMINDER'::text, 'RECOVERED'::text, 'CLOSED'::text]))`
- 约束 `PRIMARY KEY (id)`
- 附加索引 `CREATE INDEX alert_timeline ON public.alert_event USING btree (alert_id, id)`
- 触发器 `append_only`

### `alert_queue` 视图

业务告警状态与可复核条件。冻结、缺件或结果未知等需要专门核验时不可人工关闭。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`id`|`bigint`|视来源|—|本表或来源表的记录标识|
|`scope_id`|`text`|视来源|—|核对范围标识|
|`business_date`|`date`|视来源|—|按范围时区确定的业务日|
|`code`|`text`|视来源|—|告警原因码|
|`object_key`|`text`|视来源|—|告警对应的业务对象键|
|`state`|`text`|视来源|—|当前处理状态，流转条件见状态迁移说明|
|`version`|`bigint`|视来源|—|并发控制或审批绑定的对象版本|
|`actor`|`text`|视来源|—|执行账号或系统任务|
|`created_at`|`timestamp with time zone`|视来源|—|记录创建时刻|
|`last_seen`|`timestamp with time zone`|视来源|—|最近一次检测到异常的时刻|
|`closed_at`|`timestamp with time zone`|视来源|—|告警解除时刻|
|`acknowledged_at`|`timestamp with time zone`|视来源|—|运维认领时间，早期未记录的时间保留为空|
|`recovered_at`|`timestamp with time zone`|视来源|—|故障恢复核实时间|
|`resolved_by`|`text`|视来源|—|确认恢复的独立复核人，自动恢复时为空|
|`last_reminded_at`|`timestamp with time zone`|视来源|—|最近一次对仍未关闭事项的提醒时间|
|`reminder_count`|`integer`|视来源|—|本次告警累计提醒次数|
|`reviewable`|`boolean`|视来源|—|满足业务复核条件，仍须校验操作者和版本|

### `recovery_point`

系统成功记录的备份点摘要索引，恢复还需核实实际介质。

|字段|数据库类型|必填|默认值|含义|
|---|---|---|---|---|
|`point_key`|`text`|是|—|备份介质上的恢复点编号|
|`created_at`|`timestamp with time zone`|是|`now()`|文件封存和同步完成后的登记时刻|
|`instance_id`|`text`|否|—|生成备份的原实例标识，重建后不冒充新实例|
|`release_version`|`text`|否|—|生成备份的发行版本，须与当前程序一致才计入首页|
|`marker_at`|`timestamp with time zone`|否|—|数据库创建 WAL 恢复标记的时间，旧记录未取证时为空|

- 约束 `PRIMARY KEY (point_key)`
- 约束 `CHECK (num_nonnulls(instance_id, release_version, marker_at) = 0 OR num_nonnulls(instance_id, release_version, marker_at) = 3 AND instance_id ~ '^[A-Za-z0-9_-]{3,64}$'::text AND release_version ~ '^[0-9]+[.][0-9]+[.][0-9]+(-[a-zA-Z0-9.-]+)?$'::text AND isfinite(marker_at) AND marker_at <= created_at AND marker_at >= '1970-01-01 08:00:01+08'::timestamp with time zone)`
- 附加索引 `CREATE INDEX recovery_point_dashboard ON public.recovery_point USING btree (instance_id, release_version, created_at DESC, point_key DESC) WHERE (marker_at IS NOT NULL)`

## 迁移文件

|脚本|SHA-256|
|---|---|
|[001_policy.sql](../db/migrations/001_policy.sql)|`253afd6f8cf16c3782765c73bb3533ed6943c16e1f32186cfd1caa211c4b4d5f`|
|[002_inputs.sql](../db/migrations/002_inputs.sql)|`fb40f9090bc4a6dfb741b845c392010e670ce4935c935a7cdbad1dc876af2d58`|
|[003_queue.sql](../db/migrations/003_queue.sql)|`418bbde4b9c44076d233e972fdf41c95665846b72cfe4475d7ddf2d72fef07a2`|
|[004_report.sql](../db/migrations/004_report.sql)|`d8ebc02df212396cfd85692ad2091ec71dfe73ccc43196796e60252fa3aebd93`|
|[005_cases.sql](../db/migrations/005_cases.sql)|`d7dc7d2d0f23c541cd7f99f6536dcb7c49f617b29cf19cc0cdad5088aba6f52c`|
|[006_delivery.sql](../db/migrations/006_delivery.sql)|`ce6a572f7634cc297b518a1e2a65c0a71d2cf7ea20741f83c0361ac9e7f6ab9a`|
|[007_security.sql](../db/migrations/007_security.sql)|`b1dae9812f7e9003a34ffae3a8ffa4c1503c3b0b03249933fa4e08c7d922ee97`|
|[008_case_visibility.sql](../db/migrations/008_case_visibility.sql)|`58bcae6c1b85865322f318d4819e2437d01cc9be6b675c37457bb278572a0d25`|
|[009_ingest_cursor.sql](../db/migrations/009_ingest_cursor.sql)|`364ebf48f9e6c24c7b4f982e560495d1c438b306f329bcf32d1d99300d638d6b`|
|[010_monitor.sql](../db/migrations/010_monitor.sql)|`7a212773e97afd829b941a1960cf3bd5dc4dbac93973d1433109d2a7dca05544`|
|[011_consistency.sql](../db/migrations/011_consistency.sql)|`a06cfa467985cc3d2bed906cbd0761c867a71a610a35e3c39c42f83cac01b9fb`|
|[012_role_boundaries.sql](../db/migrations/012_role_boundaries.sql)|`16ace2f16d136a2e0989a2774f2117ad7a3a79b1c482d830393cb442902eb850`|
|[013_principal_mode.sql](../db/migrations/013_principal_mode.sql)|`68e21f56c19490aeae98aa591318b29b941a1ce581f3ad3c999a620ea395a66f`|
|[014_case_counts.sql](../db/migrations/014_case_counts.sql)|`39cde85a5fea93e2e62cf8d1c89da4005fa6edc093a206e32f4ebf1622465468`|
|[015_evidence_hold.sql](../db/migrations/015_evidence_hold.sql)|`f58b8354ee0947a1d9bf7cdc31a73a09827ebf26bd88adf29bfe119848dba311`|
|[016_recovery_marker.sql](../db/migrations/016_recovery_marker.sql)|`03aa6ae5c8dc7d6fad73e998bf973f91debdeb9c37e01d7fa29456a9ddfa04b1`|
|[017_downloads.sql](../db/migrations/017_downloads.sql)|`ffdc001846fc8b5e0bd0fb0e07022e340cb1eaf71475c8f77160e133fa12548f`|
|[018_case_transitions.sql](../db/migrations/018_case_transitions.sql)|`feb9b76752c76dd195ebb1c706fa98f669a4935f901e559afdf7d07396a96c5b`|
|[019_alert_events.sql](../db/migrations/019_alert_events.sql)|`54424554fb50ad3754baeb45b475b4dddafa6596945f6344cf12c7f56bad774e`|
|[020_batch_forecast.sql](../db/migrations/020_batch_forecast.sql)|`04578e055a2595771a25e8887f78d22fe932ff202b2c24c2d35a2100e7ac3cc9`|
|[021_pending_inputs.sql](../db/migrations/021_pending_inputs.sql)|`10ce1f4aa4db7c8b27dc8a9d0f276024e022d29c97057d751fe69241f11e156c`|
|[022_sealed_controls.sql](../db/migrations/022_sealed_controls.sql)|`885d78a136d3dcd708aee81823919579828a95452923e6c2d7a16ef0aad488bd`|
|[023_takeover_recovery.sql](../db/migrations/023_takeover_recovery.sql)|`749cbbc1b54ec4a0d83c84c53b1fc51860fad3ed149fa66c9aa62cc76e9bacd4`|
