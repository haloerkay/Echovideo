# EchoVideo 助手功能对照

2026-12-25 · [主线交接](../HANDOFF.md) · [同站业务](PHASE3-AGENTS.md) · [网站联调](PHASE3-SITE.md) · [工具与模型](PHASE3-PLANNING.md) · [第九轮结果](ROUND9.md) · [第八轮结果](ROUND8.md) · [整合复验与已知差异](ROUND7-INTEGRATION.md) · [第七轮开发进展](ROUND7.md) · [启动与环境](START.md) · [第六轮基线](ROUND6.md) · [第五轮对照记录](ROUND5.md) · [离线评测](EVALUATION.md)

**当前能独立演示，能与 Java 业务桥联调，尚未证明可以等价替换整套线上服务。** 视频社区、播放器、业务鉴权、弹幕和真实写入继续使用仓库内的 Java 网站与 Vue 前端。以下只评估 Java Agent 到 Python Agent 的替换。网站原有能力不计入移植成果，设计稿里尚未落地的目标也不计作缺失。

## 比较基准

- **源文件。** [上游修订](../NOTICE)为 `a9fefd49560f81ecfe11364281d4678161daa8b5`。仓库保留[导入时的树](STATUS.md) `6c9d629:EchoFrame`，树对象为 `1d996d2c7c1f63a1eb0ec78cbc9eccfa1c08dcc1`。与 `933f92c:EchoVideo` 按同路径、对象内容、类型及模式比较，1,673 个原文件中 1,595 个未变，保留率 **95.3%**。保留代码与新写的 Python 辅助服务各自统计。
- **行为。** 用同一版本的 Java 演示服务与 Python 规则服务逐轮比较请求、终态、显式补答、回执和工具。两端也可能同时澄清或同时缺少真实材料。下文列出各组分母。
- **业务正确性。** 在[同站对照](PHASE3-AGENTS.md)中，用独立 SQL、作者权限和证据字段判定两端。Python 规则 11/11，Java 演示模型 2/11。其余 9 轮 Java 均澄清，没有越权取数。两端的测试策略不同。
- **能否上线。** [17 项浏览器检查](phase3-site-planning.json)通过，覆盖有限业务路径。[本机小模型](PHASE3-PLANNING.md)在 8 个新题上结构化严格交付 1 次。完整生产拓扑、媒体理解、长对话语义与历史迁移仍需验收。

在仓库根目录可运行下列只读命令复核导入路径。需含历史提交，浅克隆可能缺少初始对象。禁用改名识别，按同路径统计。原文件数减去修改数和移除数得到保留数，新增路径单列。

```powershell
git rev-parse 6c9d629:EchoFrame
(git ls-tree -r --name-only 6c9d629:EchoFrame | Measure-Object).Count
(git ls-tree -r --name-only 933f92c:EchoVideo | Measure-Object).Count
git diff --no-renames --name-status 6c9d629:EchoFrame 933f92c:EchoVideo | Group-Object { $_.Substring(0, 1) } | Select-Object Name, Count
```

## 三种运行结果不能混用

| 入口 | 数据来自哪里 | 成功后能证明什么 |
| --- | --- | --- |
| [静态预览](../scripts/run_site.py) · `preview` | 仓库里的视频与预录问答 | 页面和素材可以打开。回放中的模型回答不代表本次执行了模型 |
| [本地助手](../echoagent-python/src/echoagent/webdemo.py) · `assistant` | Vue 正式构建、Python 服务、演示账号和合成数据 | 可发起新任务、获取事件、生成报告、查看记忆或模拟确认草稿。重启清空内存数据。可[另接本机模型](START.md#接入本机模型)检查真实提案 |
| [开发站点](START.md#完整开发站点) · `dev` | Java 网站和中间件，按启动参数选 Python 或 Java Agent | 需独立配置开发库、登录和业务服务。自由聊天、音画理解等另有模型依赖。Python 开发启动器强制关闭真实发布 |

[Java 演示适配器](../EchoVideo/agent/src/main/java/com/tianmu/agent/demo/DemoAdapters.java#L19-L35)按 profile 使用模拟身份、目录和任务识别。实际网站通过 [BusinessAdapters](../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/business/BusinessAdapters.java#L25) 接入。另有 [persistent 配置](../EchoVideo/agent/src/main/resources/application-persistent.yml)控制独立存储。比如原版纯 demo 不能直接验证完整个人记忆，缺画面时的演示回答也不能代表接入真实视觉模型后的表现。

## 最容易把演示成功当成功能等价的四个例子

| 可以复核的场景 | 应当检查的结果 | 测试依据 |
| --- | --- | --- |
| “统计视频1001过去两周的弹幕数” | “过去两周”以请求时刻向前计算 14 天。“过去7天不含今天”截至当天零时。仅检查回答里有数字会漏掉日期错误 | [查询、原生工具与反馈时间](../echoagent-python/tests/test_windows_v5.py#L32-L57) |
| “给视频1001结合0分12秒到0分22秒的画面生成昨天的观众反馈报告” | “昨天”限制留言发送时间，12～22 秒限制视频播放位置。二者不能互相替代。缺画面时是否需要同意由独立策略控制 | [双范围](../echoagent-python/tests/test_video_v5_playback.py) · [确认与重启](../echoagent-python/tests/test_feedback_v4_consent.py#L45-L98) |
| 关闭自动整理后发送“请记住我的偏好：先举例”，然后在新会话问“你了解我吗” | 明确保存可成功，总览显示原文且不调用模型。普通聊天是否把偏好交给模型还有单独开关 | [主动保存与隔离](../echoagent-python/tests/test_memory_v5.py) · [作业显示](../EchoVideo/front/tests/memory-usage.test.mjs) |
| 点击确定性查数回答下的“查看过程” | 有查询工具的完成事件也可能没有模型调用。页面不能把缺失耗时、真实用量或模型输出填成虚构数据 | [运行追踪与 Vue 解析测试](../echoagent-python/tests/test_trace_v5.py) |

## 按用户操作核对

左列列出 Java 源码或外部契约，中列链接到 Python 实现。右列区分功能缺口、策略选择和验证范围。标为“待验”的行为已有部分实现或适配器，外部环境下的结果仍未知。

| 原版能力 | Python 已有路径 | 具体差异与限制 |
| --- | --- | --- |
| [登录身份、工具可用性](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/AssistantCapabilitiesController.java)和[视频权限](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/CreatorAccessController.java) | [业务桥](../echoagent-python/src/echoagent/business.py)区分可看视频与可用创作者工具，回读时[复核权限](../echoagent-python/src/echoagent/service.py#L219) | **隔离站点已验，生产待验**　[浏览器](PHASE3-SITE.md)覆盖密码登录、JWT、Redis 与作者权限。[撤权和换版](phase3-access-live.json)覆盖 36 次读取。仍需验证生产部署、更多角色与网关策略 |
| [任务受理、查询、取消、证据](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/AgentController.java#L38-L62)、[事件流](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/SseEventStreams.java) | [FastAPI](../echoagent-python/src/echoagent/app.py)和[任务账本](../echoagent-python/src/echoagent/ledger.py)提供请求幂等、状态、终态、事件续读和证据 | **部分对齐**　对应接口存在。文字分段、进度事件集合和错误信息有差异。部分路径只在最终校验通过后输出正文 |
| [会话消息、附件与删除](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/StorageController.java#L30-L38)、[历史报告](../EchoVideo/agent/src/main/java/com/tianmu/agent/application/HistoricalReportReader.java) | [历史读取](../echoagent-python/src/echoagent/history.py)按会话查消息、按授权取旧结果和报告原文，[文件与对象存储](../echoagent-python/src/echoagent/objects.py)支持报告内容 | **部分对齐**　历史搜索有窗口与长度限制。没有把任意旧分析编号都变成可复用任务，也没有导入 Java 历史库和在途任务 |
| [找视频及候选选择](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/VideoDiscovery.java)、[多轮指标](../EchoVideo/agent/src/main/java/com/tianmu/agent/application/MetricFollowUp.java) | [候选与澄清](../echoagent-python/src/echoagent/native_dialog.py)、[业务指标](../echoagent-python/src/echoagent/query.py)支持目录查找、按序号选择、复述、改日期、两天比较 | **策略差异**　第六轮 Java demo 遇到两种“前天”表达要求补充，Python 能直接查询。需要比对视频、日期、数值和时区，不能仅按是否追问判优劣 |
| [弹幕分布](../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/QueryDanmakuTool.java)、[时间条件](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/TaskTimeText.java) | [上海时间窗口](../echoagent-python/src/echoagent/windows.py)和[汇总](../echoagent-python/src/echoagent/query.py#L281)支持日期、精确起止、近期和明确全量。“过去7天”按完整自然日，“最近一周”按请求时刻向前滚动。播放秒数单独解析 | **策略差异**　Python 的无日期弹幕汇总默认近七天，Java demo 的无日期总览从 1970 年开始。非全量区间有长度和时间范围检查。不要用两个相同的演示总数推断口径相同 |
| [普通对话和任务识别](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/PreparationService.java#L328-L365) | [任务规划](../echoagent-python/src/echoagent/planning.py)区分能力说明、讨论和业务请求，支持按序号选择独立任务。模型优先模式可对部分口语表达进行受限分类 | **部分对齐**　复杂表达仍会漏判。未移植全部情绪分支和[动态策略组合](../EchoVideo/agent/src/main/java/com/tianmu/agent/core/AdaptivePolicy.java#L14-L20)。一轮只执行一项独立任务 |
| [上下文选择](../EchoVideo/agent/src/main/java/com/tianmu/agent/model/ContextSelector.java)、[长会话压缩](../EchoVideo/agent/src/main/java/com/tianmu/agent/memory/CompactionPlanner.java) | [普通问答回溯](../echoagent-python/src/echoagent/dialogue.py)默认最多 24 轮，开启[同会话节选](ROUND7.md#持久化摘要)后最多 64 轮。近期最多 4 对，含早期节选共限 6000 个 UTF-8 字节 | **部分对齐**　采用本地节选，未实现后台生成式摘要。[本机模型](ROUND7-MODEL.md)能回顾人物与目的地，仍会加入原文没有的物品 |
| [个人记忆管理](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java)、[总览行为](../EchoVideo/agent/src/test/java/com/tianmu/agent/memory/MemoryHostIntegrationTest.java#L38-L59) | [本人管理与主动保存](../echoagent-python/src/echoagent/memory.py)、[整理进度](../EchoVideo/front/src/components/agent/MemoryUsage.vue)、连续 2 至 4 条声明、版本更新、按来源删除、后台偏好整理和[语义筛选](ROUND7-RECALL.md) | **部分对齐**　自动提取和向模型分享偏好默认关闭。主动保存只支持附带一次明确的弹幕日查询。尚缺任意多轮合并、持久化向量索引及 Dream 整理。[详细边界](MEMORY.md#第七轮增量) |
| [当前画面与片段](../EchoVideo/agent/src/main/java/com/tianmu/agent/video/VideoAnalysisService.java)、[转写查询](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/TranscriptQueryController.java) | [播放区间解析](../echoagent-python/src/echoagent/video/playback.py)、[视频问答](../echoagent-python/src/echoagent/video/chat.py)、[转写](../echoagent-python/src/echoagent/video/transcripts.py)、[缩略图](../echoagent-python/src/echoagent/video/pictures.py)支持按来源版本校验和有条件复用 | **部分对齐**　视频分析上限 120 秒，转写查询上限 300 秒。多个不连续区间、单独一个端点、超精度输入等会要求补充。演示视频和转写是样本，实片识别准确性待验 |
| [视频预分析](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/VideoIndexController.java)、[全片笔记](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/VideoNotesController.java) | [分析队列](../echoagent-python/src/echoagent/video/index.py)、[笔记作业](../echoagent-python/src/echoagent/video/notes.py)、[正文生成与复核](../echoagent-python/src/echoagent/video/synthesis.py)提供进度、重试、引用校验和有限修订 | **部分对齐**　后台轮询与服务同进程，笔记中间材料及文档使用 SQL，未复刻 [Java 笔记对象存储](../EchoVideo/agent/src/main/java/com/tianmu/agent/video/notes/NotesObjectIO.java)和多实例执行。超过合成输入上限会停止生成。[视频限制](../echoagent-python/src/echoagent/video/README.md) |
| [评论与弹幕反馈](../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackAnalysisService.java)、[报告交付](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/ReportController.java) | [快照](../echoagent-python/src/echoagent/feedback/snapshot.py)、[阶段工作流](../echoagent-python/src/echoagent/feedback/workflow.py)、[报告](../echoagent-python/src/echoagent/feedback/reports.py)实现原文追溯、主题和计数校验、HTML 与 JSON 回读 | **策略差异**　无画面时默认可直接分析留言。用 `assistant --require-visual` 体验[先询问再按原快照续接](../echoagent-python/src/echoagent/feedback/consent.py)。规则主题归类与模型理解的质量不能等同 |
| [分析进度和续权](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/FeedbackOperationController.java#L10-L24) | [进度与恢复接口](../echoagent-python/src/echoagent/feedback/api.py)和[已存快照](../echoagent-python/src/echoagent/feedback/stores.py)支持等待授权、重启检查和阶段恢复 | **部分对齐**　当已有模型调用预留却不能确认返回结果时，服务会停止处理。不能保证所有中断都能从上个步骤继续 |
| [反馈聚类](../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackClusters.java)、[向量检索](../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MilvusFeedbackVectorIndex.java) | [近邻筛选](../echoagent-python/src/echoagent/feedback/vectors.py)、[索引](../echoagent-python/src/echoagent/feedback/index.py)和[预热](../echoagent-python/src/echoagent/feedback/warm.py)具备候选复核、受限查询和降级路径 | **部分对齐**　使用有限中心和贪心筛选，筛选顺序、缓存寿命、召回范围与 Java 有差异。真实 Milvus、重排效果及大快照吞吐待验。[更多限制](../echoagent-python/src/echoagent/feedback/README.md) |
| [互动草稿](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/CreatorDraftController.java)、[确认发布](../EchoVideo/agent/src/main/java/com/tianmu/agent/interaction/CreatorPublicationService.java) | [工作台任务字段](../echoagent-python/src/echoagent/task_view.py)、[草稿取材与条数](../echoagent-python/src/echoagent/draft_plan.py)、[草稿与确认](../echoagent-python/src/echoagent/interaction.py#L270-L432)支持预览、编辑、勾选、冻结批次、权限复核、[并发确认与同批次重试](PUBLISH.md) | **隔离写入已验**　[临时 MySQL 与 Java 事务](PHASE3-PUBLISH.md)覆盖评论和弹幕的丢回包、重启、同批重试及条目冲突。浏览器停在预览。真实部署下结果未知时需保留冻结批次并核账 |
| [运行追踪](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/TraceQueryController.java)、[节点详情](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/TraceDetailController.java) | [执行记录](../echoagent-python/src/echoagent/telemetry.py)和[指标](../echoagent-python/src/echoagent/trace_metrics.py)支持模型、工具、技能、首段时间、用量及元数据详情 | **未完整移植**　不提供原始提示词、推理和工具正文。未复刻全部上下文构成、[Kafka 导出](../EchoVideo/agent/src/main/java/com/tianmu/agent/harness/trace/KafkaTraceSink.java)及 [ClickHouse 归档](../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/ClickHouseTraceArchive.java)。[字段级差异](TRACE.md) |

## 运行机制与验证缺口

| 对照面 | 已有能力 | 尚不能据此得出的结论 |
| --- | --- | --- |
| [模型目录](../EchoVideo/agent/src/main/java/com/tianmu/agent/model/RuntimeModelCatalog.java)与[模型元数据](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/ModelsController.java) | [模型版本选择](../echoagent-python/src/echoagent/registry.py)、[可选发现](../echoagent-python/src/echoagent/discovery.py)、[模型调用](../echoagent-python/src/echoagent/model.py)与[流式返回](../echoagent-python/src/echoagent/stream.py) | 真实提供商接受哪些工具参数、流中断后如何计费、模型修订切换后回答质量如何，仍需在已授权的测试环境逐项验证 |
| [工具批处理](../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/ToolBatchExecutor.java)与[预算](../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/control/ModelBudget.java) | [工具清单](../echoagent-python/src/echoagent/catalog.py)、[规划与执行](../echoagent-python/src/echoagent/native.py)具备参数约束、技能授权、批量预检、预算和有限纠错 | [21 个工具与 8 个技能](../echoagent-python/src/echoagent/baseline.json)是描述清单。工具说明、可并发批次和纠错策略没有逐条等价。模型规划对话未跨进程保存。[执行限制](NATIVE.md) |
| [任务存储](../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MysqlRunRepository.java)与[等待操作](../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/OperationDispatcher.java) | [单写者存储](../echoagent-python/src/echoagent/store.py)和[恢复分支](../echoagent-python/src/echoagent/service.py#L153-L202)支持[只读与待交付检查点](../echoagent-python/src/echoagent/checkpoints.py)和[反馈分阶段恢复](../echoagent-python/src/echoagent/feedback/recovery.py) | Java 将符合条件的中断运行记为失败。Python 额外恢复两个前台边界，其余无检查点运行仍返回 `RUNNER_LOST`。没有任意图节点续跑或多写者接管。[强制退出实验](CRASHCHECK.md)不覆盖机房故障与跨版本数据迁移 |
| [场景清单](../EchoVideo/agent/eval/scenarios.json)与[工程定义](../EchoVideo/agent/eval/engineering-cases.json) | [路由脚本](../echoagent-python/scripts/inspect_routes.py)检查方法和路径，[离线评测](../echoagent-python/scripts/evaluate.py)将 24 个场景和 7 条工程定义映射到 33 项去重行为断言 | 49 组方法和路径一致不能证明所有响应字段、错误分支都相同。33 项行为检查会与全量测试重复，不能相加当作独立覆盖。它们也不对真实模型效果打分 |

## 复跑多轮对照

2026-12-25 在 `933f92c` 对应代码上重新执行。[本次逐轮记录](main-turns.json)与[第九轮记录](round9-turns.json)对比，只有 `sources/3` 两端的受理时刻及其相关窗口时间变化，五轮终态差异保持不变。Python 独立预期检查通过 35/35，包含澄清、无模型提示及拒绝，不能当作完成了 35 个业务请求。

| 比较字段 | 一致 / 可比 | 分母和差异 |
| --- | --- | --- |
| 终态、错误码、结束原因三项同时相同 | **30/35，85.7%** | `metric/2`、`sources/2`、`sources/4`、`choose/2` 为 Java 澄清、Python 交付。`choose/1` 为 Java 证据错误、Python 请用户选择任务。见[逐题解释](ROUND9.md#双端不同的-5-轮) |
| 是否携带显式补答 | 34/35 | 全部轮次。上一轮状态不同会影响下一轮携带的关联信息 |
| 业务回执字段 | **8/11，72.7%** | 双方都有可识别的回执才比较。`clarify/3` 和 `correct/3` 取数日期不同，演示值同为 128。`sources/3` 未指定区间，Java 自 1970 年起，Python 默认最近七天 |
| 任务类型标签 | 10/31 | 至少一方有任务类型。标签设计与拆分策略会影响一致性 |
| 工具名称列表 | 全部 0/33，领域工具 9/16 | 至少一方有对应调用。保留重复次数、按名称排序比较。领域工具排除 `read_skill` 与 `ask_clarification`。调用路径差异需要结合回执判断 |

[脚本](../echoagent-python/scripts/compare_turns.py)定义 8 个会话共 35 轮，无需网站、外部模型或数据库。每组两端独立串联会话，只有特定补答轮在前一轮要求输入时携带 `replyToRunId`。Java 使用 `demo`，Python 使用内存服务与规则配置。无发布调用。不要跨上海午夜，脚本会根据当前日期生成部分问题。测试归档可能含合成上下文，只提交脱敏后的结果。

用两个 PowerShell 窗口，起始目录都为仓库根目录。例子使用空闲回环端口 18763，JDK 17、Maven、uv 与 Python 3.11。若端口被占用，两处一同改。已有相应 JAR 时可跳过构建。本次复用的 JAR SHA-256 为 `f069b76a6e4b79f7c7a3ebdb708e183919796faeba43f9e631517cb542922252`，重新打包时也记录实际摘要。

**窗口一**　保持前台运行。首次构建可执行 `mvn -B -ntp -f EchoVideo/agent/pom.xml -DskipTests package`。记下打印的临时目录，等待就绪。

```powershell
$jar = (Resolve-Path -LiteralPath 'EchoVideo/agent/target/operations-agent-0.7.0-SNAPSHOT.jar').Path
Get-FileHash -LiteralPath $jar -Algorithm SHA256
$work = New-Item -ItemType Directory -Path (Join-Path $env:TEMP "echo-demo-$([guid]::NewGuid())")
$env:HARNESS_TRACE_DIRECTORY = Join-Path $work.FullName 'trace'
Write-Output $work.FullName
Set-Location -LiteralPath $work.FullName
java '-Dfile.encoding=UTF-8' '-XX:TieredStopAtLevel=1' '-XX:ActiveProcessorCount=2' -jar $jar --spring.profiles.active=demo --server.address=127.0.0.1 --server.port=18763
```

**窗口二**　输入窗口一的临时目录。参数 `--java-archive` 需指向实际包含 `spans*.jsonl` 的 `trace/archive`。只给 `trace` 会报缺失根追踪，此次发布复核首次运行就遇到这一问题，修正目录后重新执行。结果有效的条件是脚本退出码为零、归档齐全且 Python 独立断言通过。

```powershell
$work = Read-Host '粘贴窗口一输出的临时目录'
$archive = Join-Path $work 'trace/archive'
Invoke-RestMethod -Uri 'http://127.0.0.1:18763/actuator/health/readiness'
Set-Location -LiteralPath echoagent-python
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
$out = Join-Path $work 'turns.json'
uv run --no-project --isolated --python 3.11 --with-requirements requirements.lock python scripts/compare_turns.py --demo-port 18763 --java-archive $archive --output $out
if ($LASTEXITCODE -ne 0) { throw '多轮对照未通过，请检查日志和归档路径' }
```

结束后在窗口一按 Ctrl+C 停止本次 Java 演示服务。保留所需的脱敏摘要。发布时的复核采用相同的 `compare`、`counts` 与 `check_python` 函数，通过临时目录与动态回环端口自动管理进程。

## 怎么判断还剩多少

核心用户入口均有 Python 路径，差距主要集中在三处。

1. **同一句话能否得到同口径结果。** 第七轮[多轮对照](ROUND7.md#多轮对照)已定位两处追问日期差异和一处默认区间差异。[第八轮](ROUND8-PARITY.md)已用固定日期和网站 JDBC 快照对比日指标、分桶和报告来源。本次复测仍有 5 轮终态不一致。下一步沿用[同一网站的双端读数](PHASE3-AGENTS.md)，增加报告回读和草稿预览对照。
2. **长对话和真实多模态质量。** 需要同一批经授权的真实媒体、问题与人工标注，分别评估引用准确性、检索遗漏、转写错误和报告建议。合成样本无法回答这些问题。
3. **异常后能否安全恢复。** [网站联调](ROUND7-BUSINESS.md)验证了登录失效、进程中断及撤权，[真实 Redis](ROUND8-BUSINESS.md)已补测会话替换、短时到期、断连和空库重启。仍需验证生产拓扑的队列重投、对象存储不可用和读写切换演练。

目前没有按功能权重约定的全量验收集，也缺少独立的模型质量验证集和完整站点故障演练。现阶段可以给出每组测试的通过数和已知行为差异，不能可靠推算整体还原百分比。
