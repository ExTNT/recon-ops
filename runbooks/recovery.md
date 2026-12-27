# 故障恢复程序

## V04 原盘重启

记录重启发起时间、宿主可用、首次可读、业务放行、补算完成时间。kernel_started 由 uptime 推算，代表内核启动时间。主机可用时间以本地控制台或受控运维连接首次完成身份校验且可以执行命令的时间为准，另记探测周期。目标从重启开始 15 分钟内恢复。不要为验证本手册重启生产主机。K3s 服务启动前核对所有挂载。引导标识改变后，Go 按持久化运行开关拒绝旧标识下的受保护写入。systemd 的 `recon-recover.service` 只执行检查。

1. 先查 `journalctl -b -u k3s -u recon-recover -u recon-watchdog`。核实卷标、UUID、实例标识、备份介质、NTP 与主机启动代号。若门禁失败，先修正实际挂载，禁止在同名空目录初始化。
2. 执行 `ops/recover-boot.sh --check`，确认实例 ID、命名空间、迁移版本与校验和、正式指针、原件、候选、签收和 UNKNOWN 队列。再查 Portal、有效和过期租约、调度水位、上次宕机时间缺口及当前工作负载副本数。必要时按变更程序先冻结再处理。
3. 排除第二输出者并逐项确认未知投递。核对 `/etc/recon/output-owner`、最近一次正式授权和变更窗口，按 `resume` 批准执行 `ops/recover-boot.sh --resume "$ID" "$CHANGE"`。仅限已经获准运行的原机原版本。若重启前已有人工冻结、首次安装未激活或变更中断，恢复命令将停下。复核冻结原因和实际部署状态后按启用或变更手册处理，不得改库强行解锁。已激活的原机先核对 Worker、发件器、CronJob、镜像和入口，再登记新启动代号。核实新代号入库、过期租约由新尝试接管、两分钟周期恢复补扫。重新执行同一恢复命令不得新建已存在的业务批次或重发已确认回执。

## V05 异盘恢复

目标在硬件就绪后四小时内恢复，损失不超过 15 分钟。需独立备份设备、可用密钥、WAL、受控替代硬件和发布材料。任何一项缺失，A23 保持受阻。

1. 物理隔离原写入者与接收路径。记录离线时刻、变更号、旧实例、最新已交付报告和可能尚未入库的签收。替代主机不得已有 K3s 或应用。准备 PostgreSQL 16、同版 pgBackRest、age、SQLite、Python、OpenSSL、rsync、setpriv 和专用的无登录 UID 999。主组必须与该账号同名。先用 `getent passwd 999` 和 `getent group 999` 核对占用。若 UID 空闲且没有同名用户或组，可执行 `useradd --system --uid 999 --user-group --no-create-home --shell /usr/sbin/nologin recon-restore`。若 UID 已供其他服务使用，改在干净的隔离环境恢复。恢复脚本按该主组启动并清空附加组，无须复用 GID 999。保持数据和临时区加密。恢复时自动在本次工作卷创建私有 tmp、spool 和恢复配置，供 pgBackRest 还原及 PostgreSQL 取 WAL。系统的 /var/spool/pgbackrest 仍属发行版数据库服务账号，不要改属主或放宽权限。系统内独立维护 `/etc/recon/environment` 为 isolated，以及按 [变更手册](change.md) 批准的 restore 记录。
2. 把备份介质以只读方式挂在 `/mnt/recon-backup`，核实原实例、物理设备及备份卷 UUID。新建专用空卷 `/srv/recon-drill`，卷内 `.recon-instance` 写全新实例编号。核对 age 私钥为 root 所有、0600，单独保管。验证备份目录版本、离线包摘要与恢复链。选择备份最近完整的 `recon_YYYYMMDDTHHMMSSZ` 点，不能选择 .partial。
3. 使用经审核的发行包执行 `ops/restore-isolated.sh --restore "$OLD" "$NEW" "$POINT" "$AGE_IDENTITY" "$CHANGE"`。变更记录的 backup 须与 POINT 完全一致，from_version、to_version 及工具包版本须匹配该点的安装版本。等价入口为 `RECON_DRILL_APPLY=restore RECON_DRILL_CHANGE="$CHANGE" RECON_ISOLATED_INSTANCE="$NEW" RECON_RESTORE_SOURCE="$OLD" RECON_RESTORE_POINT="$POINT" RECON_RESTORE_KEY="$AGE_IDENTITY" make drill-restore`。密钥参数仅为受控文件路径。程序只写全新恢复根目录，核对文件、凭据和应用数据库恢复点。PG 仅启用私有 Unix 套接字，在指定恢复点暂停，执行只读一致性检查后停库。还原的原身份保留供核实，演练目录编号为新编号。本版从 age 解密流直接检验 K3s 令牌和加密配置、应用及迁移连接与数据库凭据的对应关系、TLS 密钥对。不要把明文归档落盘。旧版若已有明文 `recovery.tar`，按密钥保管要求单独处置。重复演练使用全新编号。
4. 记录脚本输出的业务账摘要、对象计数与恢复耗时。核对还原数据库输出的 `restored.refs` 与恢复点 `refs` 除末尾 WAL 标记以外逐字节一致，逐项验证原件、隔离原件、报告、待归档上传和同版冲突。单独清点恢复点后收到的临时分片和未登记上传，按来源凭据核查，按原流程重新提交。检查暂停在所选名称的 WAL 回放、PostgreSQL 系统标识与备份记录一致、迁移校验和相同、TCP 未开启且事务只读。核对[完整关联](../deploy/backup/relationships.sql)覆盖候选总数与明细、差异身份、批准、领取和签收。可按[同一份账目查询](../deploy/backup/book.sql)与故障前留存的同点业务账复核，核查恢复日志后确认测试库已停。由另一人核对数据时间点、实际归档、报告摘要、差异、角色、登录、审批、领取与签收。记录备份时间后每一笔可能已交付的业务对象和实际接收方说明。任何库与文件缺口、未知回执或异常批准须先调查，禁止自动继续投递。
5. 集群状态与业务库分开处理。仅在隔离设备恢复旧 K3s 时，根据已验证的同版安装材料，保持 K3s 停止，使用新目录中的 SQLite 副本与同一 server token，核实 Secrets 加密材料、证书和节点身份。启动前隔离接收路径和卷，防止旧 CronJob、发件器及 Pod 抢先写入。换节点优先用经核验清单重建平台、静态 PV 和亲和关系，再由管理员受控恢复账号与令牌。旧业务库仍识别原实例，现场须另审新旧实例绑定、凭据轮换和启动代号，禁止把原点直接覆盖在运行库上。
6. 脚本终止在只读检查。生产恢复需单独变更审批、DBA 决定恢复点之后的增量处置、重绑定实例、启用唯一写入者、恢复调度和投递。按 V07 核实后记录两批完整业务和实际 RPO、RTO。本地还原检查未覆盖人工晋升和整机恢复时间。
