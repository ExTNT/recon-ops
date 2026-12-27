"""Generate the data dictionary from PostgreSQL 16 after running actual migrations."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import os
import re

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / 'docs/data-dictionary.md'


def catalog(pgdata):
    base = pgdata.resolve()
    if (base != pgdata or base.parent.parent != Path('/tmp') or not re.fullmatch(r'recon-pg[.][A-Za-z0-9]{8}', base.parent.name)
            or base.parent.stat().st_uid != os.getuid() or base.parent.stat().st_mode & 0o077
            or base.name != 'data' or (base/'postmaster.pid').exists() or (base/'PG_VERSION').read_text().strip() != '16'):
        raise SystemExit('isolated PostgreSQL 16 directory required')
    # Only the fresh private cluster created by ops/test-db.sh is used.
    target = base.parent/'schema.jsonl'
    if target.exists() or target.is_symlink():
        raise SystemExit('existing catalog output')
    inputs = sorted((ROOT/'db/migrations').glob('*.sql'))
    sql = """
CREATE ROLE recon_app;
CREATE ROLE recon_read;
CREATE ROLE recon_backup;
CREATE TABLE schema_migration(version int PRIMARY KEY,checksum text NOT NULL,installed_at timestamptz DEFAULT now());
"""
    sql += '\n'.join(f.read_text() for f in inputs)
    sql += """
COPY (
 SELECT json_build_object(
  'name',c.relname,'view',c.relkind='v',
  'columns',(
    SELECT json_agg(json_build_object('name',a.attname,'type',format_type(a.atttypid,a.atttypmod),
           'required',a.attnotnull,'default',pg_get_expr(d.adbin,d.adrelid)) ORDER BY a.attnum)
      FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
     WHERE a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
  ),
  'constraints',(
    SELECT json_agg(pg_get_constraintdef(k.oid,true) ORDER BY k.conname COLLATE "C")
      FROM pg_constraint k WHERE k.conrelid=c.oid
  ),
  'indexes',(
    SELECT json_agg(pg_get_indexdef(i.indexrelid) ORDER BY i.indexrelid::regclass::text COLLATE "C")
      FROM pg_index i WHERE i.indrelid=c.oid AND NOT EXISTS
         (SELECT FROM pg_constraint k WHERE k.conrelid=c.oid AND k.conindid=i.indexrelid)
  ),
  'triggers',(
    SELECT json_agg(t.tgname ORDER BY t.tgname COLLATE "C") FROM pg_trigger t
     WHERE t.tgrelid=c.oid AND NOT t.tgisinternal
  )
 )::text
 FROM pg_class c WHERE c.relnamespace='public'::regnamespace AND c.relkind IN ('r','v')
 ORDER BY c.relname COLLATE "C"
) TO '""" + str(target) + """' WITH (FORMAT csv, DELIMITER E'\\x01', QUOTE E'\\x02');
"""
    proc = subprocess.run(['postgres','--single','-j','-D',str(base),'-c','logging_collector=off','postgres'],
                          text=True, input=sql.replace('\n\n','\n')+'\n', capture_output=True, timeout=60)
    if proc.returncode or any(s in proc.stderr for s in ('ERROR:', 'FATAL:', 'PANIC:')) or not target.is_file():
        diagnostics = [line for line in proc.stderr.splitlines() if
                       any(mark in line for mark in ('ERROR:', 'FATAL:', 'PANIC:', 'DETAIL:', 'HINT:'))]
        raise SystemExit('dictionary migration failed '+('\n'.join(diagnostics) or proc.stderr[-900:])[:3000])
    records = [json.loads(x) for x in target.read_text().splitlines()]
    return {t['name']: t for t in records}, inputs


# Relation and field explanations are reviewed alongside migrations. PostgreSQL
# supplies the physical types, nullability, defaults, constraints and indexes.
GROUPS = {
    '实例与规则': {
        'schema_migration': '迁移执行账。版本连续且摘要须与程序完全一致。',
        'system_gate': '单一实例写入门禁。启动标识变化后要重新核验。',
        'scope': '独立核对范围、运行模式及当前已批准规则。',
        'source': '范围允许的两侧数据来源。',
        'config_version': '规则或授权的变更申请。两种变更互斥。',
        'rule_version': '复核通过后的不可变业务规则快照。',
        'calendar_day': '按规则版本的开市、休市或特殊到件时刻。',
    },
    '接入与归档': {
        'expected_delivery': '按业务日和来源预建的应到项目，保留退役记录。',
        'upload': '门户提交的单份文件登记，同版本同名内容不可替换。',
        'ingest_cursor': '发现文件变化的缓存。最终依据为已封存的原件及登记。',
        'input_manifest': '清单接收、归档、验证结果及安全错误定位。',
        'input_file': '校验后的不可变原始分片。',
        'input_snapshot': '本次计算选中的两侧清单与规则，补跑时可复用。',
        'snapshot_file': '快照实际包含的分片关联。',
    },
    '调度与核算': {
        'scan_cursor': '范围级成功扫描水位和巡检时间。',
        'pending_input': '按来源、业务日、版本和通道保存待登记进度。接收和校验以正式收件记录为准。',
        'day_control': '业务日的并发控制行、目标修订、当前版指针及差异计数。',
        'batch': '绑定输入快照的处理批次。业务日内修订号唯一。',
        'batch_forecast': '按批次保存最近一次排队和完工预测。仅当前构建及未过期的相同批次版本可展示，不参与领取和发布决策。',
        'attempt': '一次执行及其租约。旧令牌失效后不能更新进度或封存。',
        'replay_preview': '原快照重试或更正修订的预览，绑定当时的控制版本。',
        'replay_request': '关联预览并由独立复核人决定的补跑申请。',
        'stage_diff': '按执行尝试隔离的逐笔差异，未发布时不可进入差异工作台。',
        'control_total': '每次封存逐币种对照双方清单，金额与差额均为最小单位。封存后禁止追加，按证券的数量控制见报告明细。',
        'candidate': '已封存、守恒且有摘要的候选制品。审核不复制逐笔明细。',
    },
    '报告与差异': {
        'report': '经批准产生的报告版本。正式读取还须匹配当日当前版指针。',
        'report_event': '发布、被替代、撤回等历史事件。',
        'withdrawal': '当前报告撤回申请，按版本复核。',
        'approval': '复核人对指定对象版本及摘要作出的独立决定。',
        'recon_case': '按范围、业务日、成交键、类型及原因集合复用的差异身份。',
        'case_occurrence': '同一差异在各次执行中的出现记录。',
        'case_event': '处置动作与证据说明。018 起追加操作前后状态、责任人和提交人，绑定操作时有效报告和修订号。旧事件的新增字段留空。',
        'case_work': '基于有效报告历史的差异视图，计算消失待复核和重新出现。',
        'checked_attempt_cases': '从差异出现记录和历次发布重算新增身份数，供迁移和恢复校验。',
        'checked_day_cases': '独立聚合已经发布的身份及当前已结数量，供计数复核。',
    },
    '领取与签收': {
        'outbox': '发布事务建立的待发事件，按身份去重，未知状态需逐项核查。',
        'delivery': '指定领取人与实际报告版本的分配及有效期限。',
        'receipt': '不可变签收凭证。每个分配最多一笔。',
        'download_attempt': '每次下载以开始事件为标识。只允许一次终态和一次有效确认或人工复核。',
        'pending_download': '阻止替代、撤回与重新放行的下载。包含传输中、结果未知和旧版未配平记录。',
        'delivery_event': '分配、下载开始、下载结果、逾期、签收及冻结历史。',
    },
    '权限与审计': {
        'principal': '内部账号及人员标识。撤权不清除账号的环境归属。',
        'role_grant': '按主体和范围即时核验的角色授权。',
        'session': '短期登录会话，仅保存令牌摘要。',
        'api_idempotency': '已提交的业务请求摘要、返回状态及首次结果。排除登录。',
        'evidence_hold': '追加记录业务范围的调查保全及逐项解除，包含申请人、独立复核人和签名所覆盖的变更单摘要。',
        'active_evidence_hold': '尚未解除的保全。存在任一记录时停止回收该范围过期的临时证据。',
        'audit_event': '身份、授权、业务及运维动作的脱敏审计记录。',
        'alert': '按业务对象去重的业务告警。确认与解除分开。',
        'alert_event': '业务告警按对象保存首次发现、认领、每次提醒、恢复和关闭事件。仅由数据库触发器追加。',
        'alert_queue': '业务告警状态与可复核条件。冻结、缺件或结果未知等需要专门核验时不可人工关闭。',
        'recovery_point': '系统成功记录的备份点摘要索引，恢复还需核实实际介质。',
    },
}
FIELDS = {
    'id':'本表或来源表的记录标识', 'version':'并发控制或审批绑定的对象版本', 'created_at':'记录创建时刻',
    'scope_id':'核对范围标识', 'business_date':'按范围时区确定的业务日', 'source':'来源 A 或 B',
    'mode':'运行范围模式', 'enabled':'是否启用', 'username':'内部账号', 'actor':'执行账号或系统任务',
    'state':'当前处理状态，流转条件见状态迁移说明', 'action':'记录的业务动作或决定', 'reason':'操作依据或处置说明',
    'digest':'对应内容的 SHA-256 摘要', 'deadline':'交付截止时刻', 'revision':'本业务日的修订号',
    'assignee':'差异责任人账号', 'submitter':'提交处置结果的账号', 'due':'差异处理到期时刻',
    'previous_assignee':'操作前的责任人账号', 'previous_submitter':'操作前最近一次提交处置的账号',
    'previous_state':'操作前工作台的有效状态，含自动消失或重开', 'result_state':'本次操作完成后的差异状态',
    'start_event_id':'下载开始事件编号，旧版未配平时指该分配的第一条相关历史事件',
    'terminal_event_id':'本次下载完成或中断的事件编号',
    'confirmation_id':'确认同一报告和领取人的后续签收事件编号',
    'review_event_id':'独立复核后的下载核查事件编号',
    'opened_at':'本次传输登记时刻，旧记录为最早相关时间',
    'outcome':'传输中、完成、结果未知或旧版待核查',
    'attempt_id':'执行尝试编号', 'batch_id':'所属批次', 'report_id':'对应报告版本的编号',
    'delivery_id':'报告分配编号', 'candidate_id':'封存候选编号', 'snapshot_id':'输入快照编号',
    'manifest_id':'所引用的输入清单编号', 'preview_id':'补跑预览编号', 'case_id':'差异身份编号',
    'rule_id':'已批准规则编号', 'config':'含时区、日历、时限、映射、负责人及保留期的规则',
    'source_version':'供方文件修订号', 'part_no':'清单内从 1 开始的分片号', 'file_type':'核对文件类型',
    'name':'文件名，不含目录', 'records':'数据笔数，不含表头', 'bytes':'原始字节数',
    'archive_key':'原件归档卷内的相对定位键', 'artifact':'私有报告卷内的相对定位键',
    'line':'出错的逻辑行号', 'manifest':'接收的清单结构', 'names':'发现时的文件名集合',
    'stamp':'输入目录文件身份摘要，用于避免重复发现', 'channel':'本地投递目录或门户上传目录',
    'updated_at':'最后一次变动时刻', 'arrival':'约定的到件截止时刻', 'retired':'日历变化后已退出应到统计',
    'scan_at':'最近一次成功扫描时刻', 'watermark':'已处理的业务日水位', 'target_revision':'允许执行及发布的目标修订',
    'current_report_id':'当前有效报告，未发布或已撤回时为空', 'expected_current_report_id':'操作所绑定的当前报告，0 表示无',
    'current_revision':'当前有效报告的修订号', 'frozen':'是否冻结相应范围的写入或发布',
    'published_cases':'所有已发布修订中出现过的不同差异身份数', 'closed_cases':'当前修订下已确认关闭的差异数',
    'new_cases':'本尝试首次引入的身份数，只有发布后才累计', 'attempt_no':'同批次内的尝试序号',
    'available_at':'进入可领取状态的最早时刻', 'fence_token':'批次递增的写入令牌，必须与当前尝试一致',
    'batch_version':'估计时观察到的批次行版本', 'observed_at':'数据库取样时刻',
    'input_rows':'该快照双方全部分片记录数', 'sample_count':'采用的同构建近期成功尝试数',
    'history_rows':'吞吐量样本输入总行数', 'history_us':'吞吐量样本处理总微秒数',
    'floor_us':'样本最短处理微秒数，给零成交和极小批次保留封存时间',
    'projected_at':'预计完成核算的时刻。无样本或超过估计窗口时为空',
    'beyond_window':'预计完成时间超过 720 小时观察窗口',
    'heartbeat_at':'最近成功续约时刻', 'lease_until':'租约到期时刻', 'progress':'本次已登记的差异条数',
    'build':'执行程序的构建版本', 'finished_at':'执行结束时刻', 'error_code':'业务或依赖错误码',
    'key':'标准化成交键', 'kind':'差异类型，D 为双边不同，L 和 R 为单边',
    'reasons':'逐字段的规范化差异原因集合', 'a':'A 侧逐笔数据，缺边为空', 'b':'B 侧逐笔数据，缺边为空',
    'amount_a':'A 侧按币种最小单位的总额', 'amount_b':'B 侧按币种最小单位的总额',
    'unit':'控制总额的币种', 'delta':'A 侧总额减 B 侧总额', 'summary':'笔数、分类、金额、结果及守恒标记',
    'content_digest':'不受封存时间影响的报告内容摘要', 'handled_revision':'最近明确处置的修订号',
    'row_version':'差异身份行自身的乐观锁版本', 'object_id':'被复核的对象编号', 'object_type':'被复核的业务对象类型',
    'reviewer':'独立复核账号', 'recipient':'被分配的领取账号', 'event_type':'待投递的事件类型',
    'next_at':'下一次可处理时间', 'tries':'已尝试处理的次数', 'person':'用于审批职责分离的人员唯一标识',
    'provision_mode':'开户或迁移后固定的运行模式', 'hash':'加盐口令摘要，仅供认证模块读取',
    'failures':'当前锁定周期累计登录失败次数', 'locked_until':'连续失败后的临时锁定截止时刻',
    'role':'该范围授予的角色', 'grant_change':'拟变更的账号、角色和启用标记', 'expires_at':'会话过期时刻',
    'revoked':'会话已被撤销', 'token_hash':'高熵会话令牌的 SHA-256 摘要',
    'change_id':'独立签署的变更编号', 'operator_id':'变更发起人员标识', 'reviewer':'独立审核人标识',
    'releases':'被本次解除的原保全编号，发起保全时为空', 'approval_sha256':'签署的变更记录字节摘要',
    'operation':'请求方法及应用路径', 'request_id':'请求跟踪号', 'response':'已提交操作的首次 JSON 响应',
    'status':'首次响应的 HTTP 状态码', 'detail':'脱敏的审计详情', 'code':'告警原因码',
    'acknowledged_at':'运维认领时间，早期未记录的时间保留为空', 'recovered_at':'故障恢复核实时间',
    'resolved_by':'确认恢复的独立复核人，自动恢复时为空', 'alert_id':'关联的告警编号',
    'last_reminded_at':'最近一次对仍未关闭事项的提醒时间', 'reminder_count':'本次告警累计提醒次数',
    'occurred_at':'告警事件发生时间，旧告警没有记录时留空', 'legacy':'是否从早期告警的可核验字段导入',
    'reminder_no':'本条提醒的顺序编号，非提醒事件为 0', 'reviewable':'满足业务复核条件，仍须校验操作者和版本',
    'object_key':'告警对应的业务对象键', 'last_seen':'最近一次检测到异常的时刻', 'closed_at':'告警解除时刻',
    'instance_id':'与主机卷标及数据库一致的实例号', 'boot_id':'放行时记录的 Linux 启动标识',
    'singleton':'限制门禁表只存一条记录的真值键', 'installed_at':'数据库迁移提交所在事务的时间',
    'checksum':'对应 SQL 文件的 SHA-256 摘要', 'point_key':'备份介质上的恢复点编号',
}
SPECIAL = {
    'schema_migration.version':'从 1 开始连续递增的迁移编号',
    'alert_event.event_type':'首次记录、认领、提醒、恢复或关闭',
    'batch_forecast.status':'暂无基准、预计按时、预计超时、窗口外或已逾期',
    'pending_input.state':'待交清单、待扫描、待齐分片或待补前版',
    'pending_input.observed_parts':'上传已登记或扫描看到的就绪分片数',
    'pending_input.manifest_present':'已看到完成清单，尚不保证有效',
    'pending_input.part_count':'完成清单声明的分片总数，尚未解析时为空',
    'pending_input.missing_parts':'扫描发现的缺失分片编号，按序排列',
    'scope.id':'跨数据库、路径和权限统一使用的业务范围标识',
    'input_snapshot.a':'选定的 A 侧输入清单编号', 'input_snapshot.b':'选定的 B 侧输入清单编号',
    'calendar_day.kind':'OPEN、CLOSED 或特殊到件时刻',
    'api_idempotency.key':'业务请求的 Idempotency-Key',
    'api_idempotency.digest':'规范化请求体、查询参数及文件内容的绑定摘要',
    'case_work.version':'差异行与业务日控制行的组合版本，提交时需原样回传',
    'delivery.deadline':'本次分配的签收截止时刻',
    'replay_request.mode':'补跑方式，原快照重试或输入更正',
    'replay_preview.mode':'补跑方式，原快照重试或输入更正',
    'recovery_point.marker_at':'数据库创建 WAL 恢复标记的时间，旧记录未取证时为空',
    'recovery_point.instance_id':'生成备份的原实例标识，重建后不冒充新实例',
    'recovery_point.release_version':'生成备份的发行版本，须与当前程序一致才计入首页',
    'recovery_point.created_at':'文件封存和同步完成后的登记时刻',
    'download_attempt.boot_id':'下载开始时的主机启动代号',
    'candidate.digest':'候选清单及制品校验使用的封存摘要',
}


def render(objects, files):
    expected = {name for group in GROUPS.values() for name in group}
    if set(objects) != expected:
        raise SystemExit('unmapped or missing relations '+str(sorted(expected ^ set(objects))))
    count = sum(len(t["columns"]) for t in objects.values())
    views = sum(t['view'] for t in objects.values())
    out = ['# PostgreSQL 数据字典', '',
           f'在 PostgreSQL 16 的空库执行 {len(files)} 次迁移后读取系统目录。共 {len(objects)-views} 张表、{views} 个视图、{count} 个字段。', '',
           '按范围授权，业务日按范围时区解释。时间戳保存绝对时刻。视图空值由来源和连接方式决定。编号字段的序列不承诺连续。', '',
           '逐笔数据及清单字段见[成交口径](../contracts/trades-v1.md)，状态流转见[状态说明](state-transitions.md)。授权与密钥保护见[权限矩阵](rbac.md)。', '',
           '执行 `make dictionary` 更新，`make check-dictionary` 检查差异。两个命令仅使用新建的隔离数据库。', '']
    for label, group in GROUPS.items():
        out += ['## '+label, '']
        for name, description in group.items():
            obj = objects[name]
            out += ['### `'+name+'`'+(' 视图' if obj['view'] else ''), '', description, '',
                    '|字段|数据库类型|必填|默认值|含义|','|---|---|---|---|---|']
            for col in obj['columns']:
                field = col['name']
                meaning = SPECIAL.get(name+'.'+field) or FIELDS.get(field)
                if not meaning:
                    raise SystemExit('undefined field '+name+'.'+field)
                required = '视来源' if obj['view'] else ('是' if col['required'] else '否')
                default = '`'+col['default']+'`' if col['default'] else '—'
                out.append(f'|`{field}`|`{col["type"]}`|{required}|{default}|{meaning}|')
            out.append('')
            for key, title in (('constraints','约束'),('indexes','附加索引'),('triggers','触发器')):
                if obj[key]:
                    out += [f'- {title} `{entry}`' for entry in obj[key]]
            if out[-1]:
                out.append('')
    out += ['## 迁移文件', '', '|脚本|SHA-256|', '|---|---|']
    for f in files:
        out.append(f'|[{f.name}](../db/migrations/{f.name})|`{hashlib.sha256(f.read_bytes()).hexdigest()}`|')
    return '\n'.join(out)+'\n'


if __name__=='__main__':
    if len(sys.argv)!=3 or sys.argv[1] not in ('dictionary','check-dictionary'):
        raise SystemExit('use make dictionary or make check-dictionary')
    objects, files = catalog(Path(sys.argv[2]))
    result = render(objects, files)
    if sys.argv[1]=='check-dictionary':
        if not TARGET.is_file() or TARGET.read_text()!=result:
            raise SystemExit('database dictionary drift, run make dictionary')
    else:
        TARGET.write_text(result)
    print(result.splitlines()[2])
