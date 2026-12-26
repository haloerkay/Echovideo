# 第 15 轮 · 历史资产导入与授权回读

2026-12-26 · 从 `03402e8` 继续。保留 Vue、Java 网站、22 个业务桥及现有 HTTP 接口。默认策略仍为 `echovideo-python-v9`，真实发布关闭。本轮只做工程验证，不调用外部模型，不运行评测。

## 用户能看到的变化

| 操作 | 现在的行为 | 约束与验证 |
| --- | --- | --- |
| 打开已发布的 Java 全片笔记 | 根据原作业号回读正文、表格、时间段和音画引用。以任一旧幂等键重试时返回原作业号 | 当前身份、视频版本、撤权代次与片长都必须匹配。归档作业无法重试、入队或签发新的处理许可。[笔记测试](../echoagent-python/tests/test_java_notes_v15.py) |
| 在同一会话粘贴旧报告路径 | 用原运行 ID 和产物 ID 选中对应的报告。可查看反馈主题或搜索原快照，支持早于最近 50 轮的明确链接 | 仅解析站内相对路径，不发网络请求。跨会话、多个链接、冲突条件或回执不符时停止。归档 Java 会话依旧只读，不能通过新对话绕开会话隔离。[报告定位测试](../echoagent-python/tests/test_report_links_v15.py) |
| 打开历史反馈与互动草稿 | 重新核对原文、上下文、回复、分区计数、原请求和出处。带依据的预览必须能找到同一运行的视频证据和实际反馈话题 | 只读。已发布记录保留用户编辑结果。缺失的原始 JSON 不从 HTML 推断。旧格式无依据的预览不补造证据。[资产测试](../echoagent-python/tests/test_java_assets_v15.py) |
| 翻页、搜索聊天记录、查看使用过的记忆 | 过期记录在分页前排除。失效记忆对应的助手消息在消息页隐藏，在搜索匹配前排除。新生成的历史副本记录依赖，在交付前再次验证 | 用户原问题保留。运行记忆接口隐藏失效依赖组的正文。既有运行快照、幂等回放及 SSE 保持原访问契约，未执行历史原文物理清除。[分页与复制测试](../echoagent-python/tests/test_message_history_v15.py) |

## 导入边界

[第 13 轮](PHASE7-TRACE-MIGRATION-R13.md)的 36 份 Flyway 与 58 张表未改变。[导入器](../echoagent-python/src/echoagent/java_migration.py)把下列 4 表从排除改为有条件提取，合计 **21 张迁移、9 张重建、28 张排除**。分类仅表示参与投影，原始表、未决工作、授权凭据均不整体复制。排除表 `agent_feedback_work` 的已完成话题可用于校验草稿来源。

- `agent_video_notes_job`、`agent_video_notes_binding`、`agent_video_notes_document` 由 [java_notes.py](../echoagent-python/src/echoagent/java_notes.py) 绑定原租户、作者、资产和生成策略。按原 Java 记录字段顺序计算正文摘要，独立复算来源计划、检查质量回执、对象 SHA-256、长度和完整覆盖。私有对象单件最多 1 MiB，验证后将结构化正文写入目标 SQL 独立命名空间。原请求键仅保存摘要。同一资产有多个历史生成策略且未指定作业时，不猜选一个。
- 当前笔记范围限同租户、`public` 授权域、64 位小写十六进制来源版本、时长不超过一小时，且每个分段均有转写和采样证据。`READY` 必须匹配当前发布代次，失败、过期、撤权或失效记录只留状态。在途、`PARTIAL`、未结预留、丢失原件或未能逐条对账的孤立记录均拒绝。
- `agent_memory_run` 由 [java_memory.py](../echoagent-python/src/echoagent/java_memory.py) 提取运行对应的记忆序号、授权代次、擦除代次和引用版本。只保留可核验的引用元数据，不复制 `pending_json`。已删条目保留墓碑，未支持的压缩投影依赖 `compaction_refs` 阻止导入。[引用与拒迁测试](../echoagent-python/tests/test_java_memory_v15.py)
- [多来源核验](../echoagent-python/src/echoagent/memory_support.py) 支持 `ALL_REQUIRED_V2` 中同账号同会话的 1–6 条不同用户原消息。限 USER 或 TOPIC 的偏好、目标、档案，来源同为明确声明或同为自动抽取。每项必须核对消息 ID、原句、内容摘要、主题和最短有效期。失去任一来源时，读取、召回、向量处理和整理都要停止使用该条目。SESSION、受视频限制的多来源、混合来源和已退役条目仍拒迁。[记忆生命周期测试](../echoagent-python/tests/test_memory_sources_v15.py)
- [消息可见性](../echoagent-python/src/echoagent/message_visibility.py) 只在同一账号的短事务中复用核验结果。旧历史副本缺少精确引用时，保守检查最多 50 个前序轮次，无法证明即隐藏。授权桥在事务外调用，返回后再核对本地版本和删除状态。

**升级已有导入库时**，先停写、排空、备份业务库与对象并核对账号映射。使用同一源快照和新的空白规范化目标库，按[交接手册](../HANDOFF.md)执行 `inspect`、`migrate`、`verify`。旧导入已经封存，不能靠再次 `migrate` 补写新字段。保留旧目标直到新库核对通过。存在新写入时先对账，禁止直接覆盖或回切。

## 复跑

本轮相关工程回归覆盖 1,594 个不同用例。接口、反馈与运行时一组 652 项通过。历史、记忆与存储一组 942 项，初跑 940 项通过。两条新增测试曾假定重新开启记忆可以恢复旧授权。依照 Java `MemoryLedger.historyAllowed` 修正预期，保留旧内容不可见的约束，并增加当前记忆仍可在管理页读取的断言。受影响的两个文件 60 项重跑全部通过。另跑以下两个带真实环境的测试文件，5 项通过，其中 3 项与常规组重叠。Ruff 检查及 316 个文件格式检查、49/49 路由和冻结契约核对通过。

在 `echoagent-python` 目录用已有锁定依赖的 Python 3.11 环境运行。普通专项测试使用隔离 SQLite 和内存夹具。

```powershell
$env:PYTHONPATH = 'src'
$tests = @(Get-ChildItem -Path tests -Filter 'test_*_v15.py' | ForEach-Object { $_.FullName })
python -m pytest -q @tests
ruff check src tests scripts
ruff format --check src tests scripts
python scripts/inspect_routes.py
python scripts/freeze_contracts.py --check
```

Windows 真实集成复用已构建的原版 JAR、本机 JDK 17 与 MySQL 8.0，不连接现有站点数据库。先将 `JAVA_HOME`、`MYSQL_HOME` 指向本机安装目录。在独立终端执行，测试会创建临时源库和目标库。

```powershell
$env:PYTHONPATH = 'src'
$env:ECHO_TEST_JAVA_AGENT_JAR = (Resolve-Path '../EchoVideo/agent/target/operations-agent-0.7.0-SNAPSHOT.jar').Path
$env:ECHO_TEST_JAVA_HOME = $env:JAVA_HOME
$env:ECHO_TEST_STORAGE_MYSQL_HOME = $env:MYSQL_HOME
python -m pytest -q tests/test_java_migration_site_v13.py tests/test_java_notes_site_v15.py
```

两类集成的证据分别记录，不能合并成一份真实业务样本。

1. [原版 JAR 迁移脚本](../echoagent-python/scripts/java_migration_check.py)在隔离 MySQL 8.0.45 上跑通 `demo,persistent` 会话写入、只读导入、逐项验证、重复导入和 HTTP 回读。2 个会话、3 个运行、59 帧、6 条消息、3 条运行级记忆边界。该样本未消费个人记忆，非空引用、撤销和墓碑联动使用专项构造数据验证。
2. [笔记集成](../echoagent-python/tests/test_java_notes_site_v15.py)使用原版 JAR 内置的 Java 类型和 Jackson 校验并序列化合成笔记，使用真实 Flyway 表和构造的发布行。1 份正文、1 个作业、2 个请求键，原作者回读一致，其他账号返回 403，原对象未变。未调用视觉、转写或生成服务。

下一步优先找有授权的脱敏历史副本，验证真实多来源记忆、结构化反馈、已编辑草稿和不同来源策略的笔记。需要独立制定不可变运行快照与事件的历史遮盖规则，并处理依赖压缩投影的记忆。投产前仍需目标规模停写窗口、恢复与增量对账演练。
