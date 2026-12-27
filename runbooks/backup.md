# 备份与共同恢复点

数据库物理备份使用 pgBackRest，仓库为独立加密卷 `/mnt/recon-backup/pg`，stanza 为 recon。每个 UTC ISO 周的首轮做全备，每个其余 UTC 日期首轮做差异备份。基线保留五份全备、十四份差异备份。PostgreSQL 连续执行 archive-push，archive_timeout 配为 300 秒。归档链或媒体异常时数据库盘 WAL 可能长期增长。立即巡检剩余容量，必要时按变更手册冻结输出。禁止删除 WAL 或强制标记归档成功。

1. 先执行 `ops/check-volumes.sh "$ID"`，核对设备、UUID、备份实例和实际物理关系。按变更窗口执行 `ops/backup.sh --apply "$ID"`，系统安装后由 `recon-backup.timer` 每五分钟调度。备份锁防止重叠。定时单元用共享锁等待独占变更，最多等待两个调度周期（600 秒）。等待时间计入恢复点年龄，15 分钟门限不变。超时后检查变更日志、系统定时单元与最近共同点，变更结束后立即补备并重新核实。拿到锁后才解析 current、加载脚本并重验实例和安装版本。手动备份遇锁直接退出。变更超过等待时间、升级前已用旧单元开始运行或换版后，核查最新恢复点，必要时以当前版补做。切换后须先取得已安装版本的共同点。若一次运行超过 RPO，继续记录实际空窗与原因。
2. 脚本在短事务中按[统一文件引用查询](../deploy/backup/references.sql)登记全部归档、候选、已提交上传和门户冲突证据，再创建具名恢复点，切换 WAL，运行 pgBackRest check 并读回目标段。通过 rsync 的 link-dest 在备份卷内复用不变文件，复制归档、报告和只读版本。uploads 按同一数据库时间点的引用清单单独复制，保留已登记但尚未归档的分片和清单。未登记的硬链接、传输临时文件和后到上传均不计入。核验源清单、报告摘要及分片，保存版本、卷、配置、K3s SQLite 在线备份和 pgBackRest 当前链。配置快照不含明文私钥。集群 SQLite 源以只读方式在线备份，只有新副本切换为 DELETE 日志模式。封存后采用只读 immutable 连接检查，禁止打开写连接或遗留未合并的 WAL。
3. K3s 原 server token、[Secrets 加密配置](https://docs.k3s.io/security/secrets-encryption)、数据库凭据和 TLS 私钥另存为 `recovery.tar.age`。只有站点认可的离机解密身份才可还原。备份卷的整体静态加密、物理隔离、离机密钥和定期只读副本需现场验证。私钥不能存入镜像、日志、版本目录或普通备份。核对 `/etc/recon/recovery.age` 公钥指纹，并验证实际解密权限。
4. 检查 `ops/check-backup.sh "$ID"`，记录 `/mnt/recon-backup/latest` 指向的点、`point.json`、`CHECKSUMS`、`refs` 及实际年龄。15 分钟为上限。命名点的数据库时间决定恢复能力，禁止以复制完成时间刷新该时间。失败时不要手改 latest。检查 `.partial`、`pg_stat_archiver`、K3s 事件和定时器日志。只把完整可读的最近共同点计入 RPO。清单可由主机管理员更改，独立防篡改需要额外能力。
5. 对备份卷安排容量巡检。文件恢复点不会由脚本自动删除。需要清理时先查数据库链、证据冻结和对应文件快照，保留已成功演练的版本。不能修改硬链接指向的文件。每月至少一次隔离还原，分别记录起点、最后有效数据、可读时间、业务恢复和核对耗时。恢复点检查本身不能证明异盘恢复通过。

备份基于 [pgBackRest 使用说明](https://pgbackrest.org/user-guide.html) 和 [PostgreSQL 16 连续归档](https://www.postgresql.org/docs/16/continuous-archiving.html)。集群恢复需保留原始配对 token，见 [K3s 备份与恢复](https://docs.k3s.io/datastore/backup-restore)。

## 待归档与异常输入

- 恢复点根目录的 `refs` 对齐 WAL，`uploads.list` 限定选择性复制的上传文件。只有最终清单 `manifest.json` 完整登记并经扫描器核验后才可进入后续计算。备份已收分片不会触发提交。
- `quarantine` 引用仍指向 archive 卷。对无法解析的清单，核对登记时的清单摘要和归档目录名。对可解析但摘要、计数或内容错误的原件，按实际清单摘要及分片摘要的原顺序重算目录名。篡改、缺件或新增未登记分片均阻断封存。不得为了通过校验修复原件、覆盖目录或清空隔离记录。
- 本地 inbox 的未登记来件仍由来源负责留存和重交。禁止私自清理已登记上传。部署前单列 uploads 卷增长和备份保留开销。旧版本恢复点只能按该版范围解释，不能推断已经覆盖后续新增的核验对象。
- 在独立开发环境运行 `make test-file-point`。该命令使用新建 PG16 测试库和真实上传、隔离、冲突与候选文件，通过 rsync 复制后核验。仅校验恢复点的文件范围，完整异盘演练见[恢复手册](recovery.md)。
