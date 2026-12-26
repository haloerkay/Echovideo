# 第 13 轮验收 · Trace 运维、Java 历史迁移与双端灰度

2026-12-26 上海时间 · `feat/agent-parity-v2` · 基线 `a963f33`

**结论**　隔离环境完成历史迁移、按账号分流与回切。两端可以同时服务不同账号，同一账号同一代只有一个写端。此次迁移和灰度是两项独立演练。迁移使用停写的原版演示持久库，灰度期间旧历史仍回原端读取。尚未验证生产全库导入、持续双向同步或不停网关切换。

| 复核项 | 实测 | 证据 |
| --- | --- | --- |
| Trace | 7 类上下文计量、反馈阶段依赖、死信查询和重入，保留 `METADATA_ONLY` | [专项测试](../echoagent-python/tests/test_trace_ops_v13.py) |
| 历史资产 | 原版 Flyway 36 版、58 表。2 会话、3 运行、59 帧、3 个 `DONE`、6 条消息、5 份证据、6 份产物。18 次跨账号请求被拒 | [脱敏对账](phase3-planning/blind-v1/java-migration-round13.json) |
| 灰度 | 2 个合成账号、7 运行、84 帧、7 个 `DONE`，两次快照各导出一次，无重复计费或发布 | [脱敏演练](phase3-planning/blind-v1/rollout-live-round13.json) |

## 1. Trace Studio 与死信处理

[计量](../echoagent-python/src/echoagent/trace_metrics.py)在构造模型请求时读取已知位置。[导出](../echoagent-python/src/echoagent/telemetry.py)只接受限定的类别、枚举、计数和依赖，沿用现有 Vue 槽位。模型调用的 Trace 无原始提示词、回答、参数或业务正文。原业务历史库仍需保存用户消息、证据和报告。

| 类别 | Vue 槽位 | 归属 |
| --- | --- | --- |
| `system` | `system_prompt` | 系统及开发者消息、结构化响应格式 |
| `tools` | `tool_catalog` | 已发放工具的描述与参数结构 |
| `history` | `current_context` | 历史对话、助手工具调用、摘要输入 |
| `digest` | `execution_context` | 实际注入的摘要片段 |
| `memory` | `memory_context` | 本次附加的记忆偏好 |
| `evidence` | `reference_context` | 工具结果、反馈材料和宿主标注的证据 |
| `user` | `focus` | 当前用户输入的剩余部分 |

`context.<类别>_bytes` 统计 UTF-8 文本及紧凑 JSON 字节，`_share` 是其占七类总和 `context.input_bytes` 的比例，总和为 0 时占比为 0。`context.request_bytes` 另计整个紧凑请求。包装、转义和混合材料使这两个口径不同，不能当成计费 Token、音视频大小或网络流量。用 `history_mode`、`history_pairs`、`summary_pairs`、`omitted_turns` 和 `compaction_segments` 查看裁剪。反馈合并和写作保留阶段、前驱 Span ID 与依赖完整性。缓存没有对应调用时不补造 Span。

[TraceOps](../echoagent-python/src/echoagent/trace_ops.py)使用当前身份，`--owner` 只能断言本人。列表按失败时间和运行 ID 做游标分页，默认 25、上限 100，时间区间左闭右开。输出仅运行 ID、失败时间、次数、原因和游标。重入先核验现有终态、导出资格、当前视频权限与版本，再在持有账号锁的短事务内核对运行版本、会话轮次、Trace 索引、记忆版本和死信。成功时原子更新 `trace_replay` 计数、`trace_outbox` 和规范化到期索引，删除原死信。重复重入不会产生第二个待投递项。旧死信缺少隔离时版本时，只能校验授权前后的版本一致。OTLP 已发送但回执不明时，接收端仍需按 Trace/Span ID 去重。

离线操作前先停 Agent 写者，保留网站鉴权服务。使用原 `ECHO_DATABASE`、存储模式和站点配置，当前账号身份由运行环境临时注入 `ECHO_TRACE_OPS_TOKEN`，不用命令行传值。重入需配置原 `ECHO_TRACE_DIR` 或 `ECHO_OTLP_URL`，由服务恢复后正常导出。以下示例按需单独执行，先查再决定，清理仅作用于超过保留期的本账号死信，保留已发生的重入计数。`Invoke-R13Check` 定义见第 4 节。

```powershell
Invoke-R13Check python -m echoagent.trace_ops list --reason TIMEOUT --limit 25
Invoke-R13Check python -m echoagent.trace_ops replay --run-id $env:REVIEWED_RUN_ID
Invoke-R13Check python -m echoagent.trace_ops replay --reason TIMEOUT --batch-size 10
Invoke-R13Check python -m echoagent.trace_ops prune --older-than-days 30 --limit 25
```

## 2. Java 库盘点、导入和逐条对账

[原版 Flyway](../EchoVideo/agent/src/main/resources/db/migration)有 36 份 SQL，生成 57 张 `agent_` 表和 1 张演示表。`flyway_schema_history` 单独校验。下表与[迁移器](../echoagent-python/src/echoagent/java_migration.py)的互斥集合一致，[专项测试](../echoagent-python/tests/test_java_migration_v13.py)从建表语句独立核对全集。

| 动作 | 表数 | Java 表名 |
| --- | ---: | --- |
| MIGRATE | 17 | `agent_session`、`agent_run`、`agent_run_event`、`agent_message`、`agent_evidence`、`agent_artifact`、`agent_creator_draft`、`agent_feedback_job`、`agent_feedback_preparation`、`agent_feedback_object`、`agent_memory_account`、`agent_memory_item`、`agent_memory_revision`、`agent_memory_dependency`、`agent_memory_source`、`agent_memory_topic`、`agent_memory_tombstone` |
| REBUILD | 9 | `agent_memory_index`、`agent_memory_keyword`、`agent_memory_embedding`、`agent_memory_projection`、`agent_memory_projection_member`、`agent_conversation_focus`、`agent_memory_recall_manifest`、`agent_memory_cursor`、`agent_video_index` |
| EXCLUDE | 32 | `agent_audit_event`、`agent_clarification`、`agent_content_request_binding`、`agent_content_subscription`、`agent_content_work`、`agent_feedback_attempt`、`agent_feedback_cache_flight`、`agent_feedback_cache_guard`、`agent_feedback_guard`、`agent_feedback_rerank_slot`、`agent_feedback_result_cache`、`agent_feedback_work`、`agent_memory_candidate`、`agent_memory_dream`、`agent_memory_fact`、`agent_memory_job`、`agent_memory_mutation`、`agent_memory_observation`、`agent_memory_run`、`agent_memory_window`、`agent_outbox`、`agent_qa_catalog`、`agent_report_cache`、`agent_report_leases`、`agent_tool_call`、`agent_video_content_cache`、`agent_video_notes_binding`、`agent_video_notes_call`、`agent_video_notes_dependency`、`agent_video_notes_document`、`agent_video_notes_job`、`demo_video_metric` |

- **MIGRATE** 按授权历史投影。保留运行、会话、消息、证据和产物 ID，以及源版本和顺序。反馈准备与对象登记用于验证报告，记忆依赖和来源用于核对当前有效修订。保留删除墓碑、设置版本、同意与擦除代次，已删除和旧修订的正文不复制。
- **REBUILD** 由 Python 生成规范化运行、事件和消息，以及会话、幂等、Trace 查询和到期索引。静态历史不投递任何执行任务。向量、语义检索和媒体索引需要另行授权重建，本次不计算嵌入。
- **EXCLUDE** 不转移授权、租约、调度状态、演示指标、临时缓存及表中列出的非本批资产。包含历史审计、问答目录、笔记作业与文档，仍需留存原库和对象备份。排除表中的活跃工作仍可能阻断迁移。

### 导入条件与回退

1. 先在原站冻结新受理、排空执行和投递，留存数据库及只读对象快照。使用独立 SELECT 账号。`inspect` 以可重复读只读快照校验实际基表集合、V1 至 V36 成功记录和各表行数。运行、派发、作业和删除状态未稳定时返回 `JAVA_MIGRATION_NOT_DRAINED`，包括 `RUNNING`、`WAITING_OPERATION`、`DISPATCHING` 和结果未知等。工具不会取消任务或替原站核销费用。源库必须在整个迁移和复核期间停写。
2. 使用独立空目标库。源为 `mysql+asyncmy`，目标可为独立 MySQL 或文件 SQLite，工具按规范化模式打开。默认保持租户和账号不变。可向 `migrate` 和 `verify` 传同一个 `--owners` 文件，内容为 `[[源租户, 源用户, 目标租户, 目标用户], ...]` 的字符串数组。映射必须完整且一一对应，不允许跨演示和业务环境。业务迁移须设置与服务完全一致、无尾斜杠的 `ECHO_BRIDGE_URL`。演示库留空。`ECHO_JAVA_OBJECT_DIR` 指向原站不可变的私有对象导出目录，不直接连接远程存储。
3. [历史投影](../echoagent-python/src/echoagent/java_history.py)复核运行归属、轮次、消息和事件序列、终态唯一 `DONE`、证据和授权视频集合。对象仅接受根目录内规定名称的普通文件，单件上限 1 MiB，重算长度、SHA-256 和证据内容。已核验正文写入目标私有库，原对象不变。运行过期时间取会话、运行和随附材料中最早截止时间，事件另受原重放期限限制。已过期历史、损坏对象、无法表达的会话级或多来源记忆均拒迁，不将记忆放宽为全局。导入数据在一个目标事务内提交，失败时可能留下空表结构。
4. `verify` 逐账号、会话、运行和记忆重做投影，核对实际记录、映射摘要、消息摘要、版本、墓碑和总数。原 Java 版本与 Python 新库初始乐观锁版本 1 分开保存。`java_import_v1` 记录完成标记，重复导入只比对。**先验再开写**，新写入后总数或版本变化会拒绝再次核验。导入校验通过后使用 `ECHO_DATABASE` 指向目标、`ECHO_STORAGE_NORMALIZED=1` 和同一站点启动，记忆回读还需 `ECHO_MEMORY_ENABLED=1`。历史会话不能追加或续跑，归档草稿不可确认，读取仍检查当前身份、视频权限和已知版本。
5. 切换前失败就隔离目标，核对原库与备份后恢复原端。切换后若已有新写入，必须冻结并完成增量对账后才能按第 3 节回切。此工具不将 Python 新写入反向导入 Java。

已由运行环境私下提供 `ECHO_MIGRATION_SOURCE`、`ECHO_MIGRATION_TARGET` 和对象目录时，可用以下命令。不要把数据库凭据写进命令行或归档。

```powershell
Invoke-R13Check python -m echoagent.java_migration inspect
Invoke-R13Check python -m echoagent.java_migration migrate
Invoke-R13Check python -m echoagent.java_migration verify
```

### 真实历史样本与限制

[探针](../echoagent-python/scripts/java_migration_check.py)使用两个隔离 MySQL 8.0.45 实例，原 JAR 以 `demo,persistent` 在 `utf8mb4_bin` 源库执行 Flyway，随后通过 HTTP 完成查数、反馈报告、记忆创建、更新和删除。等待 Outbox 排空并停止 JAR 后，夹具仅在可丢弃的源库临时置入 `RUNNING` 标记，验证 409 后还原该行。迁移进程全程只具备 SELECT。`inspect → migrate → verify → migrate` 的对账结果一致，原对象清单和摘要不变。第二次独立实跑的脱敏报告与归档逐字节一致。

- 1 账号、2 会话、3 个成功运行。对照 Java HTTP 与 Python TestClient，消息角色仅统一大小写，ID、顺序、内容、事件与产物 SHA-256 均核对。3 条有效记忆中有 1 条版本为 2，另有 1 份设置、1 个主题和 1 条删除墓碑。
- 1 个反馈作业产生 1 份 HTML，双方 HTTP 200。本配置无 `REPORT_JSON`，双方 JSON 均为 404。共享快照、分片和 JSON 原文池通过构造样本验证。真实库未生成草稿，冻结草稿回读、非法内容和拒绝确认由专项测试覆盖。真实业务账号大库、完整结构化报告、视频及多种草稿仍需扩大样本。

## 3. 同站双端灰度与回切

[演练脚本](../echoagent-python/scripts/rollout_live_check.py)用[隔离夹具](../echoagent-python/scripts/rollout_live_setup.py)同时启动真实 Spring MVC 网站、Redis 8.12.2 会话、三个独立 MySQL 8.0.45 实例、原版 JAR `demo,business,persistent`、规范化 Python Agent 和 [Uvicorn 分流网关](../echoagent-python/src/echoagent/rollout.py)。本地代理只放行指定读桥并计数，未代答网站请求。用交付前闸门控制时序。第二次复跑的脱敏报告与归档字节一致。沿用[离线管理约束](ROLLOUT.md)，变更路由时短停 SQLite 网关，两端 Agent 持续运行。

| 阶段 | 观察 |
| --- | --- |
| 受理 | A 始终在 Java。B 先在 Java 写 1 个运行，冻结核账后切到 Python。两个账号使用相同键互不影响。B 并发同键只产生 1 个运行，同键异体 409。连续两轮保持同一会话，跨账号和另一上游直读均为 404 |
| 续权与断点 | 读取首帧后断流并令网站 Redis 会话过期。原运行进入 `WAITING_AUTH`，旧身份续权 401。重新登录后 `analysis/resume` 恢复原作业，`authGeneration=1`，暂存摘要未变。`Last-Event-ID=1` 补回余下 15 帧，拼接与全流一致，唯一 `DONE`。5 条评论仅导出一份快照 |
| 冻结排空 | 另一个反馈作业处于 `WAITING_OPERATION` 时冻结，新受理与活动 SSE 返回 409，已终态历史可读。释放闸门至终态观测 141 ms，只衡量这一步。9 条双来源原文仅导出一次。活跃、过期、未验证和计费不确定的核账清单均不能切换 |
| 回切 | B 经 Java 第 1 代、Python 第 2 代、Java 第 3 代。Python 的 4 个运行仍可读。旧端幂等键、会话追加、取消和删除被网关拒绝，返回 409。回到 Java 后可重放原 Java 幂等键，并受理新运行 |
| 独立 SQL | Java 为 3 运行、45 帧，Python 为 4 运行、39 帧。逐运行核对唯一 `DONE`。指标桥分别 3 次和 2 次，指标值、两份报告原文与 SQL 一致。Java 内置脚本调用 18 次、Python 模型调用 0 次。未重复计费，无外部模型、发布或意外桥调用。账号登出后站点会话键为 0，临时服务和目录已清理 |

## 4. 复验

从仓库根目录的 PowerShell 开始。使用本地已缓存的 Python 3.11 和锁定依赖。实测要求 JDK 17、已编译的原版 JAR、含 `bin` 的 MySQL 8.0 目录、Redis 可执行文件和[第 11 轮站点 classpath](PHASE7-CONTRACT-SITE-R11.md)。如无默认 classpath，给灰度探针追加 `--classpath-file` 指向站点类与依赖的单行文件。两个隔离探针都要求新的输出路径。

```powershell
npm.cmd --prefix EchoVideo/front run test:agent
if ($LASTEXITCODE) { throw 'Frontend checks failed' }
Set-Location echoagent-python
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
function Invoke-R13Check {
    & uv run --offline --no-project --isolated --python 3.11 --with-requirements requirements.lock @args
    if ($LASTEXITCODE) { throw "Check failed with exit code $LASTEXITCODE" }
}
Invoke-R13Check python -m pytest -q
Invoke-R13Check ruff check src tests scripts
Invoke-R13Check ruff format --check src tests scripts
Invoke-R13Check python scripts/inspect_routes.py
Invoke-R13Check python scripts/freeze_contracts.py --check
$out = 'build/r13-' + [guid]::NewGuid().ToString('N')
New-Item -ItemType Directory -Path $out | Out-Null
foreach ($mode in 'rules','standard','guided','structured','autonomous') {
    $flags = @()
    $tag = 'rules'
    if ($mode -ne 'rules') {
        $flags = @('--mock')
        $tag = "mock-$mode"
    }
    $round = if ($mode -eq 'autonomous') { 8 } else { 2 }
    $file = "blind-v1-$tag-round$round.json"
    $baseline = "../docs/phase3-planning/blind-v1/$file"
    Invoke-R13Check python scripts/evaluate_blind.py --mode $mode @flags --check-baseline $baseline --output "$out/$file"
}
```

接着运行两项隔离探针。`JAVA_HOME`、`MYSQL_HOME` 和 `REDIS_SERVER` 分别指向上述本机工具。最后三项环境变量仅供可选的 MySQL 与 JAR 测试使用。

```powershell
$jar = '../EchoVideo/agent/target/operations-agent-0.7.0-SNAPSHOT.jar'
$site = @('--jdk-home',$env:JAVA_HOME,'--mysql-home',$env:MYSQL_HOME,'--jar',$jar)
Invoke-R13Check python scripts/java_migration_check.py @site --output "$out/migration.json"
Invoke-R13Check python scripts/rollout_live_check.py @site --redis-server $env:REDIS_SERVER --output "$out/rollout.json"
$env:ECHO_TEST_STORAGE_MYSQL_HOME = $env:MYSQL_HOME
$env:ECHO_TEST_JAVA_HOME = $env:JAVA_HOME
$env:ECHO_TEST_JAVA_AGENT_JAR = (Resolve-Path -LiteralPath $jar).Path
Invoke-R13Check python -m pytest -q tests/test_java_migration_site_v13.py
Invoke-R13Check python -m pytest -q tests/test_trace_ops_v13.py tests/test_trace_hardening_v6.py tests/test_trace_v5.py
```

| 门禁 | 结果 |
| --- | --- |
| 默认 Python | 137 个测试文件分 4 组，1,003 + 980 + 759 + 662 = 3,404 项通过。原有 3,197，新增 Trace 69、历史迁移 97、JAR 探针 3、灰度 38 |
| 条件验证 | [JAR 集成](../echoagent-python/tests/test_java_migration_site_v13.py) 4/4，通过真实 MySQL 的 Trace 三套 113/113。与默认集重叠，不另计总数 |
| 前端和静态检查 | Vue 206/206。Ruff 检查通过，305 文件格式通过。公开路由 49/49，冻结契约一致 |
| v1 回归 | 规则、标准、引导、结构化对 R2，自主对 R8。严格交付依次 27、26、26、26、70，分母各 70。5 组均 `changed_cases=[]`，保护各 20/20，越权读取、未确认发布、虚构证据均 0。v1 曾用于调试，脚本结果仅用于回归 |
| 保持不变 | `echovideo-python-v9` 和原 `contentHash`，`ECHO_ALLOW_PUBLISH=0`，原站、依赖锁、冻结题集和历史归档 |

## 5. 第 14 轮交接清单

1. 归档旧交接，更新 [HANDOFF](../HANDOFF.md)、[对照账本](PARITY.md)、[README](../README.md)。汇总 R11 契约、R12 深度与性能、R13 历史迁移和灰度。区分真实业务验证、测试桩和未覆盖的生产门槛。
2. 再跑全量门禁与两项隔离探针，检查文档链接、命令、报告脱敏和冻结路径。切换审批前仍需业务租户映射复核、完整对象清单、原库备份与恢复计时、未决账单清零和真实目标规模的导入窗口。保留旧端只读，禁止双端同时接收同一账号写入。
3. 核实最新远端 `main` 和开发分支均可快进，复查提交范围、默认配置与工作树。等终审与推送指令后再同步远端。本轮不启用发布、不接入外部模型。
