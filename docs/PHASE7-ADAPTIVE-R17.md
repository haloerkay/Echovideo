# 第 17 轮 · 自适应准备、视频接管与离线增量同步

2026-12-26，基线 `40a6abd`。本轮只做工程验证。模型交互使用内存中的本地协议桩，未连接外部模型，未运行盲测、模型能力或性能评测。原版前端、Java 站点、22 个业务桥、依赖锁和历史归档保持原样。

## 启用与回退

[开关](../echoagent-python/src/echoagent/config.py)由 API 和 Worker 一致配置。[受理策略](../echoagent-python/src/echoagent/ledger.py)绑定配置、模型修订和预算。[恢复时](../echoagent-python/src/echoagent/service.py)复核完整策略。切换前暂停新受理，排空前台与等待任务。策略不匹配返回 `409 EXECUTION_POLICY_CHANGED`。不要更改已入库的策略或重放计费步骤。

| 设置 | 新运行的策略 | 启用内容 |
| --- | --- | --- |
| 新开关均为 0，默认配置 | `echovideo-python-v9` | 原规则路径。发布开关 `ECHO_ALLOW_PUBLISH=0` |
| 仅沿用原有自主配置 | `echovideo-python-v9-autonomous-v3` | 原 `plan-v1` 路径保持原样 |
| `ECHO_ADAPTIVE_PREPARATION=1` | `echovideo-python-v9-adaptive-v1` | 不需要模型即可使用精确 FAQ、单日追问和话题重置。分步查数可调整独立读取顺序。与自主配置叠加时可查历史报告详情，策略哈希同时绑定 `planning` |
| 上一行再开 `ECHO_JOINT_RECOGNITION=1` | `echovideo-python-v9-autonomous-v4` | 还要求 `ECHO_AUTONOMOUS=1`、结构化分步的全部前置项和有效模型配置。用 `joint-v1` 一起识别主目标、情绪和 `plan-v1` 提案，缺少前置项拒绝启动 |

回退时先关闭联合识别，再关闭自适应准备，恢复原自主或规则配置。当前只需复跑本地测试，不必配置模型地址或密钥。视频租约随原池化配置启用，和上述两个开关独立。

## 运行时与历史报告

1. [准备层](../echoagent-python/src/echoagent/preparation.py)保留原禁用项、跨账号和换片检查。明确换话题时不预读上一视频。带 `replyToRunId` 的补答继续绑定原任务。
2. [单日追问](../echoagent-python/src/echoagent/adaptive_metric.py)对照 [Java MetricReference](../EchoVideo/agent/src/main/java/com/tianmu/agent/core/MetricReference.java)。仅在相邻会话轮次、原账号、原任务、原授权和已交付的唯一单日证据均可核验时生效。询问刚才的结果不再查数，生成本轮证据并保存来源。改查前天时重新授权并查指定日期。双日、多个目标和补答不会借此复用单日证据。派发后无可用断点时以 `OPERATION_RESULT_UNKNOWN` 停止，已封存决定可以继续交付。
3. [联合识别](../echoagent-python/src/echoagent/joint_recognition.py)参照 [Java 准备服务](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/PreparationService.java)。按 13 个已有意图说明任务、边界和缺项，检查技能与工具注册关系。候选不授予权限。换片后不向识别器携带无关视频的历史标识。主目标和行动冲突时只澄清，备选不会自动执行。情绪只影响语气提示，异常值降级为 `UNKNOWN`。后续请求和 [Trace](../echoagent-python/src/echoagent/telemetry.py)使用经过校验的枚举与计数，保留 `METADATA_ONLY`。
4. [补正规则](../echoagent-python/src/echoagent/model.py)只允许在一个有效分支缺少另一分支、无明确必问条件且预算有余时补正一次。两次请求共享时限和计量锁，每次预留后再验身份、权限和运行状态。明确未派发时退回本次 Token 预留，保留尝试计数。已派发的超时不退款或重试。无效 JSON、重复键、未知引用、工具夹带、拒绝与多选返回均直接终止。原始响应不会回传给下一次请求。只有已完成的 `READY` 或联合策略下的 `INCOMPLETE → READY` 才允许从已封存的确定性回读断点继续。
5. [按回执调整顺序](../echoagent-python/src/echoagent/guided.py)仅适用于已绑定的独立日期。一个日期暂时读取失败时先取未尝试的另一天，再补缺失日。显式顺序和依赖链保持原顺序。成功日不重取，答案按原计划排列。同一只读工具连续失败三次停止，更换参数无法重置失败计数。越权、错误证据、未知派发和写入不参与调整。
6. [历史详情](../echoagent-python/src/echoagent/history_detail.py)仅对可唯一绑定的原反馈报告开放。示例为“打开刚才的评论反馈报告的第一个主题”“打开刚才的评论反馈报告 T1 的原文 C:1”“打开刚才的评论反馈报告搜索‘字幕’”。先按原账号、会话、报告和证据重建授权快照，再用 `read_report` 取得本次引用。第二步仅允许绑定的 `read_result` 或 `search_feedback`，分别复核摘要、详情页及答案。主题须唯一，指定原文须属于该主题和来源，单条最多 4,096 字符。检索只接受一个带成对引号的字面词，最多 120 个 Java 字符单位，只查原文，最多展示前 10 条。没有命中如实返回 0。多条件或歧义先澄清，禁止重导快照、重建报告或发布。

仍未实现任意目标的长程自主重规划。新协议的真实模型遵循度和情绪分类质量尚未验证。

## 视频分析与索引恢复

[并发协调](../echoagent-python/src/echoagent/video/flights.py)在规范化池化 MySQL 与 `ECHO_WORKER_LEASES=1` 下生效。每个进程先合并本地等待者，再以账号和分析缓存键竞争租约。视频、版本、时间范围、分析策略、模型和读屏模式参与隔离。等待方有截止时间，读到结果后各自复核来源和权限。单写环境保留原进程内合并。

- [音画请求](../echoagent-python/src/echoagent/video/analysis.py)在实际派发前写 `video_dispatch`，只保存状态、令牌代次和模态。持有者成功时同事务发布完整缓存并清标志。失联后无可核实结果就返回 `409 OPERATION_RESULT_UNKNOWN`。回落规范化单写仍须保留标志，先核对供应方记录，不得自动重派或批量删标志。显式强制刷新会发起独立请求，可能再次计费。
- [索引作业](../echoagent-python/src/echoagent/video/index.py)在缓存提交时绑定本片段摘要。若在进度提交前失去持有者，接管者先重新验权、核对来源、策略和片段边界，再在写进度的同一事务复核缓存、摘要和预留。缺失、替换或篡改时停止。没有把空转写、取材失败或 422 当成无音轨凭据。
- [双池测试](../echoagent-python/tests/test_video_flights_v17.py)使用隔离 MySQL 8.0.45。两个独立连接池并发分析同键，只有一次本地协议请求。独立子进程在派发后被终止，过期接管未重派。已写缓存的索引断点可由另一池免调用恢复。

## 离线增量同步

沿用[第 16 轮三库准备](PHASE7-RECOVERY-R16.md#两次停写之间的变化核对)。Java 源库 `ECHO_MIGRATION_SOURCE` 只读，`ECHO_MIGRATION_CURRENT` 是首次导入的封存库，`ECHO_MIGRATION_TARGET` 是独立候选库。每个核对窗口均要求停写、排空、备份和固定私有对象。使用相同站点、映射文件、`ECHO_JAVA_OBJECT_DIR` 及三库身份。禁止对在线库或已经开始服务的候选库运行同步。

在 `echoagent-python` 目录执行。下例沿用默认账号映射，若自定义映射，每一步都要传同一 `--owners` 文件。各次停写之间须安全保存摘要。

```powershell
$env:PYTHONPATH = 'src'
# 首次导入并验证完成，Java 恢复受理前
python -m echoagent.java_cutover baseline

# 第二次停写，向空的候选库写入完整快照
python -m echoagent.java_cutover stage --baseline $baseDigest

# 后续每次停写都用上次 review，返回结果中的新 review 用于下一次
python -m echoagent.java_cutover sync --baseline $baseDigest --previous $previousReview

# 同次停写中若回执丢失，或需只读翻页，使用返回的 next_offset
python -m echoagent.java_cutover recover --baseline $baseDigest --offset 0 --limit 50

# 人工审完全部变化并确认各页摘要一致后
python -m echoagent.java_cutover check --baseline $baseDigest --approve $approvedReview
```

[同步器](../echoagent-python/src/echoagent/java_delta.py)按主键核对，只写变化的运行和文档。`writes` 是本批变化，`counts` 是相对首库的累计差异。未变时零写。候选在一个事务中完成写入与再次全量投影核验。保留会话只可追加轮次，原证据、授权、记忆引用和来源策略不能被改写。拒绝延长保留期、设置代次倒退、同版本篡改记忆和增量同步时丢失墓碑。按完整快照另建候选时允许报告已物理清理的墓碑，但不得把它恢复成活跃记忆。整会话删除单独进入差异清单，须在切换前人工复核。

[回执](../echoagent-python/src/echoagent/java_cutover.py)包含物理库身份和五表全部列。旧回执、迟写或历史冲突会拒绝同步。若提交结果不确定，保持停写并使用 `recover` 完整核验。核验失败时保留备份与候选，查清来源后另建候选，禁止盲重试或切路由。`check` 不会切换流量。

[真实 Java JAR 和三套隔离 MySQL](../echoagent-python/tests/test_java_delta_site_v17.py)验证了同会话追加第 3 轮，更新 2 个旧运行的会话头并新增 1 个运行。下一批删除 1 条记忆、增加 1 个墓碑，旧运行无更新。最后候选库 4 个运行、2 个墓碑，首库保持 3 个运行，报告和私有原件不变。此路径仍要全量读取源快照并保存按键摘要，不能代替在线变更捕获、生产规模导入验证或反向同步。

## 工程复跑

本轮 6 个新增测试文件共 292 项通过，包含隔离 MySQL 双连接池、子进程中断和真实 Java JAR 三库同步。另复跑历史报告、规划、工具、切换与 HTTP 契约等 418 项既有测试，全部通过。Ruff 检查及 337 个文件格式核对通过，公开路由 49/49，冻结清单一致。本轮未执行全量测试或能力评测。

使用 Python 3.11 与仓库锁定依赖。默认只跑本地功能测试。最后一组可选集成需已有原版 JAR、JDK 和 MySQL 8，夹具使用独立临时数据库及合成账号。

```powershell
$env:PYTHONPATH = 'src'
$tests = @(Get-ChildItem -Path tests -Filter 'test_*_v17.py' | ForEach-Object { $_.FullName })
python -m pytest -q @tests
ruff check src tests scripts
ruff format --check src tests scripts
python scripts/inspect_routes.py
python scripts/freeze_contracts.py --check

$env:ECHO_TEST_STORAGE_MYSQL_HOME = $env:MYSQL_HOME
$env:ECHO_TEST_JAVA_HOME = $env:JAVA_HOME
$env:ECHO_TEST_JAVA_AGENT_JAR = (Resolve-Path '../EchoVideo/agent/target/operations-agent-0.7.0-SNAPSHOT.jar').Path
python -m pytest -q @tests
```
