# 交接与独立复核

向下一班提供受控记录。普通仓库保留脱敏进度与验收索引。真实凭据、客户记录、签名私钥、解密密钥、完整日志和回执使用独立交接渠道。

1. 第二位值班人员从 README 和 [安装手册](install.md) 找到实际运行版本、配置、卷、数据库身份、K3s namespace UID、镜像 ID、证书有效期和最近两套恢复材料。核对 build、版本锁、制品摘要和签名。
2. 单独交接主体、人员、范围与角色清单。用受控方式办理密码轮换、旧会话撤销、证书替换和密钥取用验证。脱敏报告不得存储登录令牌、Cookie 或交易原文。
3. 依据 [告警](alerts.md)、[备份](backup.md)、[恢复](recovery.md) 核对当前积压、最近失败、未结对象、未知回执、回扫水位、共同恢复点、异盘介质和实际恢复耗时。独立完成一次 [故障处置](failures.md) 与交接演练。
4. 对照 [变更](change.md) 和 [回退](rollback.md) 复核 V01–V07。列出两个完整业务批次的核对结果、未关闭的 A 项、遗留风险、责任人及复测日期。未取得现场证明时如实标明。
5. `make handover-local` 仅查交付文档。独立执行后在受控 JSON 填写 operator、reviewer、completed_at、instance、release、backup_point、boot_review、recovery_test、failure_test、batch_one、batch_two、issues_register。人员、批次分别不同，证据项填检索编号。独立复核人在站外签署生成同路径追加 .sig 的签名文件。核准公钥保存在 /etc/recon/handover-review.pub。设置 RECON_HANDOVER_RECORD 指向记录后运行 `make handover-check` 验证签名、版本和字段。最终签收由授权人员完成。
