# 第七轮进展 · 意图识别、任务规划、长对话与个人记忆

> 这是 12 月 24 日的阶段记录。12 月 25 日的修复、兼容边界和新数据见[第七轮补强](ROUND7-INTEGRATION.md)。历史实测数字保留原口径。

2026-12-24 · 基于[第六轮](ROUND6.md)提交 `4688229`，保留原 HTTP 路由与默认开关。意图与规划参照 [PreparationService](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/PreparationService.java) 和 [Java 准备阶段测试](../EchoVideo/agent/src/test/java/com/tianmu/agent/preparation/Stage7aPreparationRebalanceTest.java)。在[多轮对照](#多轮对照)、[长对话](#长对话)和[个人记忆](#个人记忆)之后，补充了[真实文本模型评测](ROUND7-MODEL.md)、[偏好召回对照](ROUND7-RECALL.md)和[网站登录及故障恢复联调](ROUND7-BUSINESS.md)。

## 从一条请求看执行范围

在[本地助手](START.md)中发送“查视频1001昨天的弹幕数，然后只根据昨天的评论写一条弹幕草稿”。首轮返回 `NEEDS_INPUT`，列出两项任务，不读反馈或生成草稿。回复“第二项”后，仅执行草稿任务。直接调用 API 时，补答需带上原 `sessionId` 和最后一条待澄清任务的 `replyToRunId`。

| 要核对的内容 | 可观察结果 |
| --- | --- |
| 选择关系 | 一个新运行承接被选中的原始子句。编号越界、改换目标、跨上海自然日或无法确认条件时，要求重新说明。重复使用已经补答的旧运行会返回 409 |
| 取材 | 视频编号 1001，读取草稿所需的视频证据。反馈证据中的 `feedback.request.sources` 只有 `COMMENT`，时间范围为上海时间昨天零时至今天零时，右端不含 |
| 输出 | 只有一条 `DANMAKU` 草稿，状态为 `DRAFT`。评论是依据，弹幕是输出。真实发送仍需独立的[确认发布事务](PUBLISH.md) |
| 恢复 | 如果在补答入队后、第一次反馈快照前退出，可恢复的演示任务从保存的子句和视频继续。校验失败时终止，避免把“第二项”当作一次新的默认范围查询 |

## 实现与边界

- [意图选择](../echoagent-python/src/echoagent/planning.py)在接入领域工具前处理能力咨询、讨论、跨账号请求、选片、复合任务和来源冲突。规则可以识别部分口语表达。多个独立任务只处理用户选定的一项。显式查数、候选视频补答、同一任务的多种材料仍使用各自的授权和验证流程。
- [工具计划](../echoagent-python/src/echoagent/native_plan.py)先确定允许的工具、视频及条件。配置模型并打开 `ECHO_MODEL_FIRST=1` 后，对部分含糊的观众讨论或视频片段提问，可额外调用一次无工具分类。只接受当前候选名称，返回其他内容、提议工具或提供商不可用时请求澄清。没有启用时，用户可以补答。模型无法借此创建新的任务类别、选定视频或授权发布。
- [来源解析](../echoagent-python/src/echoagent/feedback/scope.py)区分肯定、排除、仅限、列举与引文。纯画面交给视频分析。需要文字与画面时，按原有[缺画面策略](../echoagent-python/src/echoagent/feedback/README.md)处理。演示画面为合成样本。复杂否定、指代和隐含条件仍可能误判。
- [草稿规划](../echoagent-python/src/echoagent/draft_plan.py)分别解析输出类型、条数和取材条件。支持明确的 1 至 10 条，规则演示未指定时生成 3 条。范围冲突、混合草稿类型、禁止必需画面等情况先澄清。
- [账本](../echoagent-python/src/echoagent/ledger.py)与[运行恢复](../echoagent-python/src/echoagent/service.py)将分类调用计入原预算及 `preparationCalls`，与后续执行调用分开显示。反馈续权包含已发生的分类成本。规则路径中改写过的任务只额外保存解析后的文本、页面上下文与补答关系，结束时删除这份临时记录。
- 新受理策略为 `echovideo-python-v7`。升级前建议排空在途运行。旧策略的排队请求、缺少有效策略的活动请求及旧策略下尚未封存反馈任务的等待请求会停止并返回 `EXECUTION_POLICY_CHANGED`。已有的只读检查点、待交付结果及已封存的反馈任务仍需通过原策略、版本、权限与用量核对。
- Windows 锁定依赖包含 `tzdata`。契约校验显式读取 UTF-8，仅统一 CRLF 和 LF，保留原版清单及其他字节差异。

## 验证方式

在 `echoagent-python` 下使用 Python 3.11 和锁定依赖，安装步骤见[服务说明](../echoagent-python/README.md)。原 33 项离线检查和新增回归都包含在全量测试中。两组成绩分别报告。

```sh
python -m pytest -q -k v7 --tb=short
python -m pytest -q --tb=short
python scripts/freeze_contracts.py --check
python scripts/inspect_routes.py
python scripts/evaluate.py
python scripts/crashcheck.py
python scripts/smoke.py
python scripts/rehearse_cutover.py
```

[Java 来源选择测试](../EchoVideo/agent/src/test/java/com/tianmu/agent/application/ReportClarificationContractTest.java#L138-L152)中的 8 条输入，在第六轮 Python 演示服务上有 4 条符合取材预期，3 条多取材料，1 条报时间范围错误。本轮已将其固化到[服务级回归](../echoagent-python/tests/test_feedback_sources_v7.py)，同时核对实际导出、画面证据及任务回执。

其余用例见[意图与恢复](../echoagent-python/tests/test_preparation_v7.py)、[草稿范围](../echoagent-python/tests/test_draft_scope_v7.py)和[契约复现](../echoagent-python/tests/test_contracts_v7.py)。本阶段未连接生产网站、真实用户数据和付费服务。

## 本阶段实测

2026-12-24 在 Windows、Python 3.11 下完成以下检查。各组有重叠，不能相加计算覆盖率。

| 检查 | 结果 |
| --- | --- |
| Python 全量回归 | 711/711 通过。原有 382 项，第七轮 329 项。前一阶段第七轮为 223 项，本阶段增加 106 项 |
| 真实文本模型 | 同一组 19 轮合成对话，Qwen2.5-0.5B-Instruct 的流程检查由 15/19 提高至 18/19。口语视频分析仍缺证据，回顾会添加原文没有的物品 |
| 本机真实向量 | BGE 的 16 条问句回放，默认阈值下相关偏好命中 1/7，误带 0/9。只有词项命中，语义分支未补入候选 |
| 网站联调 | Java 网站 9 个测试类 35/35，含真实 FFmpeg 取帧。另在 Spring MVC、JWT 和 MySQL 环境中两次中断 Python 进程，重登后一次恢复交付，另一次因撤权停止。Redis 用内存替身 |
| Java 上下文相关测试 | 34 项中通过 32 项，跳过需要真实模型的 2 项。含独立 MySQL 8.0.45 的 12 项集成测试，使用本地模型替身。仅运行所列测试类 |
| Java 个人记忆相关测试 | 77 项中通过 76 项，跳过需要真实模型的 1 项。下文列出 6 个测试类 |
| Python 与 MySQL 8.0.45 | 独立空库通过单写者、12 路幂等并发、恢复、跨会话更正及按来源删除验证 |
| 两端的持久化个人记忆 | [同一组声明](#持久化记忆对照)的新增、更新、按来源删除及手工条目保留结果一致。两次作业类型和两处历史引用可用性不同 |
| Vue 助手 | `npm run test:agent` 通过 197/197。生产构建成功，仍有 15 条 ESLint 警告及浏览器数据、旧 CSS 语法和包体积提示 |
| 来自 Java 测试的取材场景 | Python 演示服务符合预期的场景由 4/8 提高至 8/8。这组用例未同时启动 Java 服务 |
| 既有离线评测 | 33/33 项独立检查通过，关联 24 个场景和 7 个工程验证项 |
| 接口与公开描述 | 49/49 条请求方法与路径匹配，8 个技能和 21 个工具的公开描述通过冻结清单校验。未覆盖全部响应语义 |
| 崩溃恢复 | 5/5 符合预期。模型调用中断以 `RUNNER_LOST` 终止，另外覆盖交付前恢复、只读检查点、取消和删除 |
| 本地 HTTP 与 SSE | 冒烟测试通过。另用测试客户端复核上文两轮请求，确认任务只生成一条待确认草稿，终止事件只有一个，重复补答返回 409 |
| 其他 | Ruff 检查与格式校验通过。离线灰度和回退演练通过，未切换流量 |

## 多轮对照

使用本仓库的 Java 0.7.0-SNAPSHOT（JDK 17、demo 脚本模型）和 Python 工作区（默认配置、无外部模型）。先跑对照，再改上下文，最后用新会话重跑。原 [20 条对照](../echoagent-python/scripts/compare_demo.py)中，7/7 个只读请求及 3/3 个日指标一致，4 个区间一致 3 个。只有日期、未给时分的区间仍有差异。终态默认一致 11/20，Python 要求画面证据时为 12/20。

新增 [8 组会话](../echoagent-python/scripts/compare_turns.py)共 35 轮。每端独立维护会话和运行编号。每个运行均核对轮号、连续的 SSE 序号、唯一 DONE 和快照状态。两端都接受的 35 轮中，Python 单独按请求、验证条件和演示限制断言，通过 35/35。个人记忆改动后再次对照，与长对话改动后的[逐轮记录](round7-turns.json)相比，只有 sources 第 3 轮默认反馈区间的时分秒随执行时间变化。以下比较长对话重构前后两次结果。

| 核对范围 | 重构前 | 重构后 | 如何解释 |
| --- | --- | --- | --- |
| 状态、错误码、停止原因同时一致 | 30/35 | 30/35 | 包含 14 轮两端均要求澄清的普通对话 |
| 是否通过 replyToRunId 补答 | 34/35 | 34/35 | 仅 choose 第 2 轮不同。Java 上轮失败，Python 上轮询问选择 |
| 至少一方有 task 时，任务类型相同 | 9/31 | 9/31 | Java 在多种澄清场景中也返回任务类型。Python 主要展示完成且有证据的业务任务 |
| 两端都有可比回执时，证据字段相同 | 8/11 | 8/11 | 日指标比较视频、日期、指标、值、时区和完整性。反馈比较视频、起止时间和来源，演示样本量各自独立 |
| 至少一方调用工具时，名称和次数相同 | 1/33 | 0/33 | Java 常有 read_skill 或 ask_clarification，Python 的直接处理不产生对应调用。旧版曾因“长镜头”误入视频分支，多产生一次相同的澄清调用 |
| 双方均去掉上述两个控制工具后，至少一方仍有工具的轮次 | 9/16 | 9/16 | 按名称排序，保留重复次数。差异在 metric 第 2、4 轮，sources 第 2～4 轮和 choose 第 1、2 轮 |

### 具体差异

- **日期**。12 月 24 日在上海时区实测。clarify 第 3 轮问“那2026-12-22呢？”，Java 回执仍是 23 日，Python 是 22 日。correct 第 3 轮问“那昨天呢？”，Java 沿用 22 日，Python 切到 23 日。两边演示值都是 128 条。保留 Python 按最新明确日期重查的行为。
- **反馈区间**。sources 第 3 轮都只读取评论，Java 从 1970 年开始，Python 从受理前七天开始。用户没指定区间，维持已公开的 Python 默认口径。
- **五轮终态不同**。metric 第 2 轮“那前天呢”、sources 第 2 轮沿用视频改查弹幕、第 4 轮回读报告，Java 均追问，Python 成功。choose 第 1 轮 Java 返回 INVALID_EVIDENCE，Python 要求二选一。第 2 轮 Java 要求澄清，Python 只准备选定的弹幕草稿。access 第 2 轮两边都拒绝访问 1002，下一轮均未沿用旧视频。
- **澄清的含义**。topic 的 5 轮和 story 的 9 轮都缺少可展开自由对话的模型。旧 Python 会误问视频编号或弹幕日期。新实现说明未配置对话模型，或提示缺少可复述原文。两端相同的终态无法衡量续写质量。

### 复现

在项目根目录使用独立的演示环境，清除真实提供商和站点配置。在两个终端中依次启动 Java 并运行对照。示例使用相对当前目录的 Java 文件追踪归档。脚本仅取本次运行的追踪编号，逐轮保留结果、证据字段、工具名称与澄清提示，省略身份及运行编号。日期按当天生成，跨上海零点请重跑。

```sh
mvn -B -ntp -f EchoVideo/agent/pom.xml -DskipTests package
java -jar EchoVideo/agent/target/operations-agent-0.7.0-SNAPSHOT.jar --spring.profiles.active=demo --server.address=127.0.0.1 --server.port=18471 --harness.trace.directory=./var/round7-demo --harness.trace.details.enabled=false
```

```sh
cd echoagent-python
python scripts/compare_demo.py --demo-port 18471 --extended
python scripts/compare_demo.py --demo-port 18471 --extended --require-visual
python scripts/compare_turns.py --demo-port 18471 --java-archive ../var/round7-demo/archive --output turns.json
```

## 长对话

对照 [Java 上下文选择](../EchoVideo/agent/src/main/java/com/tianmu/agent/model/ContextSelector.java)和[压缩规划](../EchoVideo/agent/src/main/java/com/tianmu/agent/memory/CompactionPlanner.java)。Python 在[选择问答](../echoagent-python/src/echoagent/dialogue.py)后用[本地节选](../echoagent-python/src/echoagent/chat_window.py)组装历史。默认按需重建，不增加模型调用。可选择启用[持久化摘要](#持久化摘要)。

| 请求 | 发送给模型的历史 |
| --- | --- |
| “换个话题，什么是蒙太奇？” | 不附加上一主题。没有页面或指定视频时，电影术语解释走普通对话 |
| “这个概念有什么用？” | 可以确定上轮定义的主题时，带入主题和至多 160 个字符的完整短回答。较长回答只保留主题，去掉旧字数要求 |
| “再举一个这种剪辑手法的例子” | 先找主题和唯一完整示例。候选不唯一时保留完整上轮，无法完整放入时请用户补充 |
| “改写上段” | 需要上轮完整问答。超限或不可用时澄清 |
| “继续写”“回顾前面的故事” | 最近最多四组问答。较早部分按连续轮号提供问答节选，并标出起止轮次。最近一组本身放不下时，也会明确标记截短 |
| “请逐字复述第2轮的回答” | 本地沿关联链取回原回答，模型调用为零。缺失、越界、切换主题或来源不合格时要求补充 |

普通追问只读取同账号、同会话、轮号连续、前序引用一致的可见问答。默认最多回看 24 轮，按原问答 JSON 的 32768 字节限制向前扩展。遇到视频权限、记忆引用、工具结果、敏感信息、删除或断链即停。受理策略记录 `projectionVersion=echovideo-v7`。旧窗口下的排队请求不会按新规则重算，已封存的结果仍可按原策略校验。

当有更早内容且已累积 8 轮、达到 5632 字节或用户明确请求回顾时，尝试压缩。节选按原轮次成对保留，最多 1800 字节且必须比原问答短。历史 JSON 总计不超过 6000 个 UTF-8 字节。预算单独计算，不包含本轮请求、提示词和偏好。每次按需重建，Trace 仅记录模式、近期对数、节选对数与字节数。节选可能丢失句尾、更正或隐含条件，不能用于授权或证明事实。

[模型输入测试](../echoagent-python/tests/test_context_v7.py)通过 HTTP 替身检查实际请求，涵盖 28 次连续续写、中文及转义字符计量、话题切换、来源断链与越权工具提议。[恢复与撤权测试](../echoagent-python/tests/test_context_recovery_v7.py)检查第 10 轮交付前重启、个人记忆清空及视频撤权。重启后没有第二次调用，检查点没有复制历史节选。

Java 侧运行 `ResponsePlannerTest` 15 项、`CompactionActivationTest` 2 项、`CompactionPlannerTest` 3 项。两个 MySQL 测试类 [CompactionIntegrationTest](../EchoVideo/agent/src/test/java/com/tianmu/agent/memory/CompactionIntegrationTest.java) 和 [CompactionOnlyIntegrationTest](../EchoVideo/agent/src/test/java/com/tianmu/agent/memory/CompactionOnlyIntegrationTest.java) 分别通过 5 项与 7 项。临时空库使用 MySQL 默认排序规则时，V7 迁移的 `fk_focus_session` 外键不兼容。改用独立的 `utf8mb4_bin` 空库后完成 V1 至 V36，未修改原迁移。未启用 `CompactionRealModelTest`。

### 持久化摘要

普通续写遇到开头已移出四对近期问答、又没有更早节选可用的情况时，会尝试保留不超过 160 字符的故事开篇请求。实际模型对照中，原先的目的地在这一轮丢失。补入开篇后，人物按设定到达了灯塔。此行为不需要开启持久化。

部署设为 `ECHO_CHAT_SUMMARIES=1` 且个人记忆模式为 `ON` 时，连续追问及回顾可按需使用[同会话持久化节选](../echoagent-python/src/echoagent/chat_digest.py)。最多校验 64 轮和 98304 个原始 JSON 字节。累计至少 8 轮时，在最近四对问答之前按四轮划分稳定区间，每个会话只保存一份带原轮次的节选。优先保留开头、结尾和最近三次带明确更正词的轮次，其余位置按间隔选择。缺失的轮次以 `omittedTurns` 标明。模型接收的节选仍限 1800 字节，连同近期历史共限 6000 字节。

重用前重查原始链和指纹。旧节选不能绕过断链、权限或话题边界，也不能作为逐字复述的原文。逐字复述仍只回看默认窗口。修改记忆授权、删除记忆或清空记忆时移除账号节选，删除会话时移除该会话节选。改写、复述等派生回答保留授权依赖，在调用前、交付时及下一次回读时检查。持久化保留的是本机截取的片段，可能遗漏事实和更正。关闭部署开关后不再按持久化规则取用旧节选，已有数据随上述删除操作清理。

[节选与重启](../echoagent-python/tests/test_chat_digest_v7.py) 11 项、[撤权传播](../echoagent-python/tests/test_digest_revocation_v7.py) 6 项。[真实模型专项脚本测试](../echoagent-python/tests/test_model_eval_v7.py) 9 项。新开关影响受理时的执行策略，切换部署建议先排空在途请求。

## 个人记忆

本轮把普通对话的短期历史与跨会话偏好分开处理。自动提取、向模型分享偏好、分享主题和视频范围偏好三个开关均默认关闭。用户可以主动保存、补充原文、确认或取消。仅在授权和来源仍有效时提交，有限的单值属性可更新。**删除最后一次有效声明所在会话，会同时移除对应的提取条目。** 管理页手工创建或编辑保存的条目保留。示例、开关和冲突处理见[记忆说明](MEMORY.md#第七轮增量)。

| Python 用例 | 检查内容 |
| --- | --- |
| [声明与更新](../echoagent-python/tests/test_learning_v7.py) 45 项 | 相邻轮确认、用户原话、独立日指标查询、去重、乱序交付、人工改动、撤销与来源删除 |
| [偏好筛选](../echoagent-python/tests/test_recall_v7.py) 23 项 | 核对模型输入、本人范围、主题标签、视频权限、相关词与字节上限 |
| [并发与恢复](../echoagent-python/tests/test_memory_races_v7.py) 12 项 | 修改和删除与在途保存、总览、视频鉴权及交付相遇，检查 SQLite 重启后旧答案不能继续交付 |
| [批量声明](../echoagent-python/tests/test_memory_batch_v7.py) 29 项 | “请记住刚才这两条”等显式指令，仅取相邻的 2 至 4 条用户声明。冲突、否定或来源不完整时阻止部分写入 |
| [自动整理队列](../echoagent-python/tests/test_memory_queue_v7.py) 11 项 | 可选的单写者持久化队列。更正优先，处理中断可重试，删除和撤权能取消未执行作业 |
| [语义补充](../echoagent-python/tests/test_memory_semantic_v7.py) 40 项 | 仅显式配置本地回环向量服务时生效，核对输入、重定向、私有范围、撤权、歧义分数、阈值及失败回退 |

[MySQL 验证](../echoagent-python/scripts/check_mysql.py)使用单独的空白 `echo_test_*` 库。设置仅指向该库的 `ECHO_CHECK_DATABASE` 后，在 Python 服务目录执行 `python scripts/check_mysql.py`。实测从会话 A 的版本 1 更新到会话 B 的版本 2，重启后删除 A 仍能读到同 ID 的新版，删除 B 后只能读到手工条目。该脚本会写入测试数据。

Java 参考实现使用 JDK 17、隔离的 MySQL 8.0.45、`utf8mb4_bin` 空库及 36 个原始迁移。通过 `MemoryHostTest` 7 项、`MemoryHostIntegrationTest` 13 项、`MemoryLearningPolicyTest` 6 项、`MemoryLearningIntegrationTest` 20 项、`NativeMemoryIntegrationTest` 10 项、`MemoryRuntimeIntegrationTest` 20 项。跳过 `realModelJourneyWritesUpdatesAndRecallsAcrossSessions`。

Vue 使用 Node 24.13.0 和 npm 11.10.0，在 `EchoVideo/front` 下运行 `npm ci --ignore-scripts --no-audit --no-fund`、`npm run test:agent` 和 `npm run build -- --dest build/round7-front`。记忆展示和事件测试 6 项包含在 197 项内。安装时 `@achrinza/node-ipc` 声明的 Node 版本上限是 22。未改锁文件或替换站点发布目录。

### 持久化记忆对照

[对照脚本](../echoagent-python/scripts/compare_memory.py)通过 HTTP 使用两个独立的 MySQL 8.0.45 测试库。两边使用初始为空的 `demo-alice`，关闭自动提取，所有消息分别新建会话。每端检查 SSE 顺序和唯一终止事件，等待保存作业完成再读。对照只保留业务字段，见[逐项结果](round7-memory.json)。每个引用数组依次表示版本、可用性、可见正文。

| 操作 | Java | Python |
| --- | --- | --- |
| A 说“请记住，我来自天津大学”，另开会话查看记忆 | 新增，版本 1，引用可读 | 相同 |
| B 说“请记住，我现在转到南开大学了”，另开会话查看记忆 | 原 ID 更新至版本 2，新引用可读 | 相同 |
| 检查上述两次作业 | 异步 `CONSOLIDATE`，决策依次为 `ADD` 和 `SUPERSEDE_AUTO` | 交付时 `EXTRACT`，两次决策相同 |
| 更新后回读版本 1 的引用 | 可查看原版本 | 标记为不可用，省略正文 |
| 删除 A 后读取管理页及版本 2 的引用 | 管理页保留版本 2，历史引用不可用 | 管理页保留版本 2，历史引用仍可用 |
| 在管理页新增“先举例”，再删除 B | 只剩手工偏好，版本 2 的引用不可用 | 相同 |

Python 沿用按当前条目 ID、版本、有效期和读取设置检查引用的规则。以上引用指 `GET /api/agent/runs/{id}/memory` 的返回内容。此前已显示的聊天文字仍在各自会话中。

原版 `demo,persistent` 的直接保存请求返回 `MEMORY_UNAVAILABLE`。只接入提取替身时，后台追踪显示来源复核报 `MEMORY_SOURCE_UNAVAILABLE`，作业进入 `MEMORY_WINDOW_CHANGED` 重试。[独立 Java 测试入口](../echoagent-python/scripts/fixtures/MemoryDemo.java)提供两条固定学校声明的提取结果，并按演示账号已有的 1001 或 1002 授权返回合成页面信息。原版 Java 源码未改。该测试可验证存储、作业和历史可见性，不能评价对任意文本的提取质量或真实网站鉴权。

复现时先按多轮对照步骤打包 Java。仅在本机隔离环境使用全新的两个数据库。Java 用 `utf8mb4_bin`，通过环境变量 `AGENT_JDBC_URL`、`AGENT_DB_USER`、`AGENT_DB_PASSWORD` 连接。Python 通过 `ECHO_CHECK_DATABASE` 连接另一个全新的 `echo_test_*` 空库，不要复用上文已执行过 `check_mysql.py` 的库。脚本仅删除本次测试创建的两个来源会话，其余测试数据留在临时库。以下 PowerShell 示例从仓库根目录启动 Java，使用 JDK 17。

```powershell
$source = (Resolve-Path echoagent-python/scripts/fixtures/MemoryDemo.java).Path
$work = New-Item -ItemType Directory -Path "EchoVideo/agent/target/compare-$([guid]::NewGuid())"
Set-Location -LiteralPath $work.FullName
jar -xf ../operations-agent-0.7.0-SNAPSHOT.jar BOOT-INF/classes BOOT-INF/lib META-INF/spring.factories
javac -encoding UTF-8 -proc:none -cp 'BOOT-INF/classes;BOOT-INF/lib/*' -d . $source
java '-Dfile.encoding=UTF-8' -cp 'BOOT-INF/classes;BOOT-INF/lib/*;.' fixture.MemoryDemo `
  --spring.profiles.active=demo,persistent --server.address=127.0.0.1 --server.port=18472 `
  --agent.storage.object-store=file --agent.storage.object-directory=./files `
  --agent.storage.redis.enabled=false --agent.memory.embedding.enabled=false `
  --agent.memory.runtime.poll-millis=250 --harness.trace.directory=./trace --harness.trace.details.enabled=false
```

在另一个终端进入 `echoagent-python`，运行 `python scripts/compare_memory.py --demo-port 18472`。预期输出有四个字段不同，其中两个是作业类型。使用 `--output` 可保存 JSON。

## 后续验收

1. 优先在独立留出的口语视频请求上验证工具参数纠错，并用原文核查回顾中新增的物品和人物。保持权限、参数与证据检查。
2. 分开建立召回阈值校准集和验证集，覆盖近义表达、同词异义、兴趣与客观事实的区别。扩大样本后再考虑调整默认门槛。
3. 继续验证真实 Redis 失效、对象存储和网关共同重启。跨版本写入与发布仍需独立的授权和回执验证。
