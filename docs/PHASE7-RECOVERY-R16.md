# 第 16 轮 · 记忆依赖、历史回放和离线切换

2026-12-26 · 基线 `2357566` · [上一轮](PHASE7-HISTORY-R15.md) · [工程交接](../HANDOFF.md)

本轮保留原站、Java Agent、Vue、22 个业务桥和 49 条公开路由。默认策略 `echovideo-python-v9`、单写模式和 `ECHO_ALLOW_PUBLISH=0` 不变。只做功能开发与隔离工程验证，按用户要求暂停模型接入和能力评测。

## 回放授权

| 场景 | 处理规则 | 工程依据 |
| --- | --- | --- |
| 读取带记忆依赖的运行、重新提交同一幂等键、取消时运行刚好已交付 | 重新检查原账号、会话、运行、依赖版本、授权及擦除代次。授权失效返回 `409 MEMORY_CONTEXT_CHANGED`，重放不创建新运行 | [Service.require_replay](../echoagent-python/src/echoagent/service.py) 与 [回放测试](../echoagent-python/tests/test_replay_privacy_v16.py) |
| 打开证据、草稿、报告、Trace，或让死信再次入队 | 校验原运行的依赖，慢授权返回后再检查。会话页保留用户问题、遮盖相关助手消息。记忆使用情况可返回 `available=false` | [历史权限](../echoagent-python/src/echoagent/history.py)、[消息可见性](../echoagent-python/src/echoagent/message_visibility.py)、[Trace 运维](../echoagent-python/src/echoagent/trace_ops.py) |
| SSE 首次订阅、续读或发送时撤权 | 响应头前拒绝，发流后终止，不补发正文和虚假 `DONE`。受保护的流在每帧前复核。规范化存储读取 [history_source](../echoagent-python/src/echoagent/storage_relational.py) 中的授权字段，避免反复读整个事件列表 | [发送逻辑](../echoagent-python/src/echoagent/sse_hub.py) 对已发出的帧无法追溯撤回。逐帧检查增加数据库访问，旧文档库仍会读取整条运行 |

这是读取限制。既有快照、已交付的历史文本和备份没有被批量抹除。涉及法定删除或备份清除时仍需独立的留存处置流程。

### Java 会话摘要依赖

[java_projections.py](../echoagent-python/src/echoagent/java_projections.py) 对照原版 [ProjectionChecks](../EchoVideo/agent/src/main/java/com/tianmu/agent/memory/ProjectionChecks.java) 和 [CompactionPlanner](../EchoVideo/agent/src/main/java/com/tianmu/agent/memory/CompactionPlanner.java) 重建 `compaction_refs`。表分类仍为 21 张迁移、9 张重建、28 张排除。只处理已引用的投影，在 `java_projection` 存引用、摘要校验值、版本、代次和时限，不导入生成的摘要正文或整个 `pending_json`。

- 仅接受同租户、同账号、同会话、严格早于使用轮的完整问答对。核对原消息 ID、角色、顺序、原文摘要和 Jackson 输入字节。单次最多 16 个直接引用，递归合计最多 128 个投影、256 轮来源、32 个视频。来源权限和版本也绑定至使用轮。缺页、孤立成员、跨会话、循环、过期或未能覆盖原授权均拒绝。
- 旧代次 `INVALID` 只有在 Java 已清空摘要且全部原始依赖仍能核实时才可保留永久失效标记。关闭再开启记忆也不能复活该回答。当前代次异常失效、非空残留或不完整证据仍拒迁。重置和删除会话时同步清理投影记录。[依赖测试](../echoagent-python/tests/test_projection_v16.py)
- [原版 JAR 集成](../echoagent-python/tests/test_projection_site_v16.py) 生成同一会话 3 轮实际查数，由 JAR 中的规划器独立核对前 4 条消息的时间串与数字时间两种指纹。演示配置没有摘要模型，投影头及成员关系由夹具写入。迁入后实测跨账号 404、关闭记忆后快照和 SSE 409，再让 Java 自己关闭和重开记忆，重新迁移并核对失效标记。没有验证摘要语义质量。

## 跨会话整理

[整理器](../echoagent-python/src/echoagent/memory_consolidation.py) 以每页 128 条读取本人有效的 `USER/self` 记忆。跨页只保留比对用的指纹、字段和优先级等元数据，检查来源与版本，避免漏掉旧的手工条目。视频和主题正文不参与跨会话比较。按手工、明确声明、自动提取排序，生成重复、可合并、冲突和陈旧建议。

[队列](../echoagent-python/src/echoagent/memory_maintenance.py) 需要 `ECHO_MEMORY_CONSOLIDATION=1`、`ECHO_MEMORY_BACKGROUND=1`、个人记忆可用、账号 `ON` 且已同意自动提取。按 [Java MemoryDream](../EchoVideo/agent/src/main/java/com/tianmu/agent/memory/MemoryDream.java) 的默认口径使用账号全局序号，差值至少 5，保留检查点时距上次完成至少 24 小时。创建、编辑和实际提取变更触发排队，单账号合并为一个不含正文的标记。规范化库使用到期索引，池化模式使用数据库时间，开启租约时写回受围栏保护。工作进程复核当前代次与序号，过时任务不得按旧状态执行。单个账号事务失败不会回滚同批其他账号。

Python 在本地比对，允许只有手工记忆的账号生成建议。不会自动修改任何条目。`review` 只记录决定，`apply_confirmed` 需要再次认证和核对版本，手工记录仍由用户自行管理。没有新增公开 HTTP 接口。每次整理的元数据总量随账号记忆数增长，旧文档库仍扫描待处理标记。[跨页、撤权、异常恢复和双池测试](../echoagent-python/tests/test_consolidation_v16.py)

## 视频和笔记

- [历史笔记](../echoagent-python/src/echoagent/java_notes.py) 允许包含 `NO_AUDIO_TRACK`、`NO_SPEECH` 或 `NO_VISUAL_TRACK` 的分段。每段仍须有可核验的转写或画面引用。三段混合样本经原版 Java `NotesDocument` 校验并核对摘要，来源为结构化夹具。
- [新笔记](../echoagent-python/src/echoagent/video/notes_audio.py) 仅对有完整、格式正确的单声道 16 kHz 16 位 PCM 证据且所属半开区间全部为零的片段，记录本地静音凭据并省去该段 ASR 派发。相邻重叠区的声音不能作为本段对白。已有费用和旧任务的恢复策略保留。空转写、音轨提取失败或业务桥 422 不能证明静音或无音轨。非零环境声仍需正常处理。[音画覆盖测试](../echoagent-python/tests/test_notes_audio_v16.py)

## 两次停写之间的变化核对

[java_cutover.py](../echoagent-python/src/echoagent/java_cutover.py) 适用于原 Java 库在两次停写之间继续产生数据、Python 初次导入库保持封存的场景。使用全量重建和逐键差异核对，不做在线变更捕获、原地合并、自动路由切换或反向同步。

1. 停写并排空源库，备份库与私有对象。根据[原导入说明](PHASE7-TRACE-MIGRATION-R13.md)完成首次 `migrate` 和 `verify`。设置只读 Java 地址 `ECHO_MIGRATION_SOURCE`，将首份封存的 Python 规范化库设为 `ECHO_MIGRATION_CURRENT`。首次核对通过后保存 `baseline`。保持该库不写，Java 可以在两次停写之间继续受理。
2. 再次停写、排空并固定对象快照，将 `ECHO_MIGRATION_TARGET` 指向第三个独立空库。两次使用同一账号映射、站点标识和正确的 `ECHO_JAVA_OBJECT_DIR`。现库和候选库只支持单写规范化五表，拒绝池化附加表、其他表、视图和复用同库。
3. 在 `echoagent-python` 目录用配置好的 Python 3.11 环境执行。下例使用默认账号映射，自定义映射须在三条命令中传相同的 `--owners` 文件。凭据从环境注入，禁止写入文档或日志。

```powershell
$env:PYTHONPATH = 'src'
python -m echoagent.java_cutover baseline

# 第二次停写后，填入首次保存的摘要。逐页检查，直到 next_offset 为空。
python -m echoagent.java_cutover stage --baseline $baseDigest --offset 0 --limit 50

# 仅在人工核对完整差异并批准 review 后执行。
python -m echoagent.java_cutover check --baseline $baseDigest --approve $approvedReview
```

每页 1–100 项，按返回的 `next_offset` 翻页。输出仅含变化类别、资源类型、键摘要和计数等。各页 `review` 必须相同。首库发生迟写、候选库与原库不一致、批准摘要变化或存在未决派发时停止。`check` 返回 `verified=true` 仅证明该次快照通过核对，继续保持停写直到另行完成路由决策。失败时保留已知可用库和备份，同一未变快照可重复暂存。若已发生新写入，先核账并准备新的空目标。

[三库集成](../echoagent-python/tests/test_java_cutover_site_v16.py) 使用原版 `demo,persistent` JAR 和三个隔离 MySQL 8.0 实例。首库 3 个运行，Java 新增第 4 个运行后候选库有 4 个，首库仍为 3 个。重复暂存结果一致，原对象未变。模拟首库版本被修改后，旧批准被 `JAVA_CUTOVER_BASELINE_CHANGED` 拒绝。[事务与故障测试](../echoagent-python/tests/test_java_cutover_v16.py)

## 工程复跑

本轮新增 206 项常规工程测试，最终全部通过。首批相关回归 925 项通过。补充用例后重新跑完上述新增测试和 259 项相关既有测试，均通过。批次之间有重叠。另跑原版 JAR 摘要迁移、三库切换和 MySQL 双连接池领取 3 项条件集成，全部通过。Ruff 校验、327 个文件格式检查、49/49 路由与冻结契约通过。未执行模型、盲测或性能评测。

在 `echoagent-python` 目录用锁定依赖运行。条件集成只使用本机隔离环境，需预先准备原版 JAR、JDK 和 MySQL。测试自行创建临时实例和合成数据。

```powershell
$env:PYTHONPATH = 'src'
$tests = @(Get-ChildItem -Path tests -Filter 'test_*_v16.py' | ForEach-Object { $_.FullName })
python -m pytest -q @tests
ruff check src tests scripts
ruff format --check src tests scripts
python scripts/inspect_routes.py
python scripts/freeze_contracts.py --check

$env:ECHO_TEST_STORAGE_MYSQL_HOME = $env:MYSQL_HOME
$env:ECHO_TEST_JAVA_HOME = $env:JAVA_HOME
$env:ECHO_TEST_JAVA_AGENT_JAR = (Resolve-Path '../EchoVideo/agent/target/operations-agent-0.7.0-SNAPSHOT.jar').Path
python -m pytest -q tests/test_projection_site_v16.py tests/test_java_cutover_site_v16.py tests/test_consolidation_v16.py::test_owner_fenced_review_across_mysql_pools
```
