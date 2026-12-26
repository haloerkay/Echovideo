# EchoVideo 助手功能对照

2026-12-26 · 第 18 轮从 `7f8ad42` 继续 · [主线交接](../HANDOFF.md) · [启动与环境](START.md) · [差异裁决](PARITY-DECISIONS.md)

**[第 18 轮源码差异审计](PHASE7-SOURCE-AUDIT-R18.md)**　对照 Java 源码与测试，修复作品标题和发布日期绑定、技能资源分页、弹幕高峰与报告引用、个人记忆配额及检索。反馈简答可在重新鉴权后用同一快照生成报告。原话仅在授权运行结果及 SSE 展示，会话保留交付说明。前端数据说明来自已核验回执。3,942 项 Python 功能测试通过（含新增 204），保留[兼容差异](PHASE7-SOURCE-AUDIT-R18.md#兼容与回退)。

**[第 17 轮自适应准备与恢复](PHASE7-ADAPTIVE-R17.md)**　自适应准备与联合识别分别由 `ECHO_ADAPTIVE_PREPARATION`、`ECHO_JOINT_RECOGNITION` 控制，默认关闭。可复用已核验单日回执，按依赖调整双日读取顺序，在已授权报告内查看主题和原文。联合识别只做本地协议校验，真实模型效果未评测。[候选库同步](PHASE7-ADAPTIVE-R17.md#离线增量同步)经真实 Java JAR 与隔离 MySQL 验证，仍须停写并全量核对。

**[第 16 轮历史回放与恢复](PHASE7-RECOVERY-R16.md)**　运行快照、SSE、幂等回放、草稿与 Trace 复核记忆依赖。原版 JAR 与隔离 MySQL 验证了摘要失效后的历史导入、两次停写之间的变化核对和迟写拒绝。新增 206 项常规工程测试，另跑 3 项条件集成。

**[第 15 轮历史资产与授权回读](PHASE7-HISTORY-R15.md)**　同一会话的站内报告链接按原运行和产物匹配。会话分页跳过已过期记录，记忆授权失效后隐藏相应回答及其历史副本。Java 归档笔记可按旧任务号回读。以下全量与模型数据沿用上次归档，本轮只做工程验证。

最新实测 · [第 11 轮 HTTP 契约与四进程业务站点](PHASE7-CONTRACT-SITE-R11.md) · [第 12 轮反馈、视频笔记与增量读取](PHASE7-DEPTH-PERF-R12.md) · [第 13 轮 Trace、迁移与灰度](PHASE7-TRACE-MIGRATION-R13.md)

第 1–9 轮 · [盲测基线](BLIND-EVAL-V1.md) · [自主规划设计](PHASE4-DESIGN.md) · [离线对照](PHASE4-SHADOW.md) · [自主只读](PHASE4-AUTONOMOUS-R3.md) · [自主创作与同站复核](PHASE4-AUTONOMOUS-R4.md) · [记忆与媒体](PHASE5-MEMORY-MEDIA.md) · [存储与运行时](PHASE6-STORAGE-RUNTIME.md) · [自主 v3](PHASE4-AUTONOMOUS-R8.md) · [多进程与回切](PHASE6-CONCURRENCY-R9.md)

早期记录（旧轮次编号） · [同站业务](PHASE3-AGENTS.md) · [网站联调](PHASE3-SITE.md) · [工具与模型](PHASE3-PLANNING.md) · [第九轮结果](ROUND9.md) · [第八轮结果](ROUND8.md) · [整合复验与已知差异](ROUND7-INTEGRATION.md) · [第七轮开发进展](ROUND7.md) · [第六轮基线](ROUND6.md) · [第五轮对照记录](ROUND5.md) · [离线评测](EVALUATION.md)

**Python Agent 已在隔离的 Java 业务站点通过四进程联调，并完成按账号切换与回退。生产替换仍待验收。** 评估范围是 Java Agent。社区业务、播放器、登录鉴权、弹幕和真实写入继续由原站与 Vue 前端提供。

| 验收范围 | 当前证据 | 结论边界 |
| --- | --- | --- |
| 自动化回归 | Python **3,404/3,404**，前端助手 **206/206**。HTTP 契约 **49/49**，覆盖 14 个 Java 控制器对应的成功及未登录路径 | [契约矩阵](../echoagent-python/tests/test_http_contract_parity_v11.py)按源码与 Python ASGI 实测核对，未逐字节比对两个在线服务的所有响应，也未覆盖整站 UI |
| [自主 v3 协议桩](phase3-planning/blind-v1/blind-v1-mock-autonomous-round8.json) | 70 个正例、10 个澄清、20 个保护题全部通过 | v1 已参与调试。真实强模型须用独立冻结的 v2 题集验收 |
| [第 8 轮隔离站点](PHASE4-AUTONOMOUS-R8.md#隔离站点) | 日指标扩展 26/26、概览目录 27/27、Python 报告与草稿主对照 9/9、双端草稿预览各 3/3 | 使用真实 Java 业务桥、合成账号与本地模型桩。未启用真实发布 |
| [第 9 轮四进程探针](phase3-planning/blind-v1/concurrency-round9.json) | 2 API + 2 Worker 共用 MySQL 8.0.45 与 Redis 8.12.2，验证幂等、取消、续读、故障接管 | 该轮使用 demo 身份，业务身份交接见第 11–12 轮 |
| [第 11 轮真实业务桥](phase3-planning/blind-v1/multiprocess-site-round11.json)与[第 12 轮复验](phase3-planning/blind-v1/multiprocess-site-round12.json) | 网站登录、同机 mTLS 凭据交接、2 API + 2 Worker、跨进程 SSE、撤权和接管。每轮 9 个运行、71 帧、9 个唯一 `DONE` | 真实 Spring MVC、独立数据库与合成账号。强杀点在业务派发前，发布桥调用 0 次 |
| [Java 历史导入](phase3-planning/blind-v1/java-migration-round13.json) | 用原版 JAR 和两个独立 MySQL 实例核对 36 份 Flyway 脚本、58 张表，导入 3 个运行。18 次跨账号读取全部被拒 | 演示持久库的停写快照。待核对生产租户映射和目标规模导入耗时 |
| [同站灰度回退](phase3-planning/blind-v1/rollout-live-round13.json) | 两端同时服务不同账号。7 个运行、84 帧、7 个唯一 `DONE`，无重复计费或发布 | 路由变更时短停网关，旧端保留可读历史。本次演练与停写导入分开进行 |

## 比较基准

- **源文件。** [上游修订](../NOTICE)为 `a9fefd49560f81ecfe11364281d4678161daa8b5`。仓库保留[导入时的树](STATUS.md) `6c9d629:EchoFrame`，树对象为 `1d996d2c7c1f63a1eb0ec78cbc9eccfa1c08dcc1`。与 `933f92c:EchoVideo` 按同路径、对象内容、类型及模式比较，1,673 个原文件中 1,595 个未变，保留率 **95.3%**。保留代码与新写的 Python 辅助服务各自统计。
- **行为。** 用同一版本的 Java 演示服务与 Python 规则服务逐轮比较请求、终态、显式补答、回执和工具。两端也可能同时澄清或同时缺少真实材料。下文列出各组分母。
- **业务正确性。** 在[第三阶段同站对照](PHASE3-AGENTS.md)中，用独立 SQL、作者权限和证据字段判定两端。Python 规则 11/11，Java 演示模型 2/11。其余 9 轮 Java 均澄清，没有越权取数。下表另列第四阶段的自主实验。两批策略、题目与分母不同。
- **能否上线。** [17 项浏览器检查](phase3-site-planning.json)覆盖有限业务路径。[本机小模型](PHASE3-PLANNING.md)在 8 个新题上结构化严格交付 1 次。后续确定性模型桩验证了工具链，双端演练验证了指定故障场景。真实模型泛化、目标规模迁移和生产故障恢复须分别验收。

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

默认采用 `echovideo-python-v9` 与单写存储，`ECHO_ALLOW_PUBLISH=0`。[实验开关](../echoagent-python/src/echoagent/config.py)均需显式开启。[当前自主实验](PHASE4-AUTONOMOUS-R8.md)使用 `echovideo-python-v9-autonomous-v3`，旧实验在途任务不得跨版恢复。隔离站点使用真实 Spring MVC、JWT、Redis 和 MySQL，账号和数据为合成样本，涉及推理的实验使用本地桩。站点通过数包含按预期澄清或拒绝的用例。

| 原版能力 | Python 已有路径 | 具体差异与限制 |
| --- | --- | --- |
| [HTTP 契约](PHASE7-CONTRACT-SITE-R11.md#契约核查)、[异常映射](../echoagent-python/src/echoagent/http_errors.py) | 核对 37 个 Java 领域错误的状态码，另将存储版本与租约冲突映射为 409。10 个 JSON 操作在输入校验失败时返回 `400 INVALID_REQUEST`，运行时和 OpenAPI 不再暴露原生 422。受理返回 `202`、`Location` 和 `X-Trace-ID`，响应禁止缓存 | **保留差异**　任务仅展示必要字段，消息角色大写，多原因错误采用固定安全文案。报告专用 URL 使用 CSP 沙箱，通用 HTML 下载为纯文本。[线格式测试](../echoagent-python/tests/test_http_wire_v11.py) |
| [登录身份、工具可用性](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/AssistantCapabilitiesController.java)和[视频权限](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/CreatorAccessController.java) | [业务桥](../echoagent-python/src/echoagent/business.py)区分可看视频与可用创作者工具，回读时[复核权限](../echoagent-python/src/echoagent/service.py#L309-L342) | **隔离站点已验，生产待验**　[浏览器](PHASE3-SITE.md)覆盖密码登录、JWT、Redis 与作者权限。[撤权和换版](phase3-access-live.json)覆盖 36 次读取。仍需验证生产部署、更多角色与网关策略 |
| [任务受理、查询、取消、证据](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/AgentController.java#L38-L62)、[事件流](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/SseEventStreams.java) | [FastAPI](../echoagent-python/src/echoagent/app.py)和[任务账本](../echoagent-python/src/echoagent/ledger.py)提供请求幂等、取消和证据。[SSE](../echoagent-python/src/echoagent/sse_hub.py)默认在提交后唤醒，按 `Last-Event-ID` 从账本续读，5 秒兜底复查 | **默认生效**　业务模式重新读取前复核身份和权限。每个 API 进程上限 64 路，超额返回 429。[ASGI 测试](../echoagent-python/tests/test_sse_events_v6.py)覆盖断线、阻塞、回滚和终态。[跨进程唤醒](../echoagent-python/src/echoagent/sse_broker.py)需配置 `ECHO_SSE_REDIS_URL`。[SSE 线格式](PHASE7-CONTRACT-SITE-R11.md#错误与流式边界)核对 `id/event/data` 与空行，尾游标返回空流，非法或越界游标返回 400。生产代理和慢客户端负载待验 |
| [会话消息、附件与删除](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/StorageController.java#L30-L38)、[历史报告](../EchoVideo/agent/src/main/java/com/tianmu/agent/application/HistoricalReportReader.java) | [历史读取](../echoagent-python/src/echoagent/history.py)按授权查消息、旧结果和报告原文。[文件与对象存储](../echoagent-python/src/echoagent/objects.py)支持报告内容。消息按游标每页最多 50 条 | **回读范围有别**　[自主实验](../echoagent-python/src/echoagent/creation_plan.py)只回读匹配的反馈报告摘要，复核原窗口、来源、版本和证据，历史请求不新建报告。[已导入的 Java 历史](../echoagent-python/src/echoagent/java_history.py)按当前权限和有效期回读。缺原版结构化报告时 JSON 仍返回 404。禁止追加旧会话、续跑或确认归档草稿 |
| [找视频及候选选择](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/VideoDiscovery.java)、[多轮指标](../EchoVideo/agent/src/main/java/com/tianmu/agent/application/MetricFollowUp.java) | [候选与澄清](../echoagent-python/src/echoagent/native_dialog.py)、[业务指标](../echoagent-python/src/echoagent/query.py)支持选片、追问与双日比较。自主实验按[标题、发布日与游标](../echoagent-python/src/echoagent/read_bindings.py)查本人目录 | **同站已验**　[扩展探针](phase3-planning/blind-v1/site-daily-extended-round8.json) 26/26 包含原 15 轮，20 次自主交付、3 次澄清、3 次拒绝。[回指](../echoagent-python/src/echoagent/metric_history.py)仅沿同账号同会话的连续指标记录，最多核验 50 个前轮。目录转查数须唯一命中且无下一页，并复核作者权限。空页或多条均未查数 |
| [弹幕分布](../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/QueryDanmakuTool.java)、[时间条件](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/TaskTimeText.java) | [上海时间窗口](../echoagent-python/src/echoagent/windows.py)和[汇总](../echoagent-python/src/echoagent/query.py#L325-L359)支持精确起止、近期和明确全量。“过去7天”取完整自然日，“最近一周”和无日期概览向前滚动七天。播放位置另算 | **策略差异**　Java demo 无日期总览从 1970 年起。[自主概览与目录](phase3-planning/blind-v1/site-catalog-round8.json)通过 27/27，含 7 次概览、10 次目录交付、7 次澄清、3 次拒绝。SQL 样本中完整七天 8 条，滚动七天 7 条 |
| [普通对话和任务识别](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/PreparationService.java#L328-L365) | 默认由[宿主规划](../echoagent-python/src/echoagent/planning.py)区分对话与业务请求。可选[自主规划](../echoagent-python/src/echoagent/autonomous.py)让模型提议目标，服务复核权限、用户原句和历史证据后执行 | **默认仍选一项**　自主 v3 支持有界转写和[同视频 2–3 步计划](../echoagent-python/src/echoagent/compound.py)。每步独立发放技能，共享预算。[交付前逐步核对证据](../echoagent-python/src/echoagent/compound_delivery.py)，一旦中断即停止后续派发。预览只在末步。多视频或条件不明时澄清。未移植全部情绪分支和[动态策略组合](../EchoVideo/agent/src/main/java/com/tianmu/agent/core/AdaptivePolicy.java#L14-L20) |
| [上下文选择](../EchoVideo/agent/src/main/java/com/tianmu/agent/model/ContextSelector.java)、[长会话压缩](../EchoVideo/agent/src/main/java/com/tianmu/agent/memory/CompactionPlanner.java) | [普通问答](../echoagent-python/src/echoagent/dialogue.py)默认最多回看 24 轮，开启[本地节选](ROUND7.md#持久化摘要)后最多 64 轮。保留最近至多 4 对，提交给正文模型的历史共限 6,000 个 UTF-8 字节 | **实验默认关闭**　[生成式摘要](../echoagent-python/src/echoagent/generative_digest.py)需 `ECHO_CHAT_SUMMARIES=1`、`ECHO_GENERATIVE_DIGEST=1`、已配置模型和本人记忆模式 `ON`。筛选后的原句会发送给模型，超时 800 ms 或引用不符退回节选。已测更正、失效和重启。[早期本机模型](ROUND7-MODEL.md)曾添加原文没有的物品，真实长对话质量待验 |
| [个人记忆管理](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java)、[总览行为](../EchoVideo/agent/src/test/java/com/tianmu/agent/memory/MemoryHostIntegrationTest.java#L38-L59) | [本人管理与主动保存](../echoagent-python/src/echoagent/memory.py)、[整理进度](../EchoVideo/front/src/components/agent/MemoryUsage.vue)、[连续声明与来源删除](MEMORY.md#第七轮增量)和[语义筛选](ROUND7-RECALL.md)。可选[持久化向量缓存](../echoagent-python/src/echoagent/memory_vectors.py)按账号、条目版本、模型和维度隔离 | **实验默认关闭**　自动提取、偏好分享分别控制。持久化向量需另开 `ECHO_MEMORY_VECTORS`。[离线整理](../echoagent-python/src/echoagent/memory_consolidation.py)需开启 `ECHO_MEMORY_CONSOLIDATION`，按每页 128 条核对有效的 USER 记忆。[后台整理](../echoagent-python/src/echoagent/memory_maintenance.py)另需后台记忆和个人自动提取授权。确认后还须[显式应用](../echoagent-python/tests/test_memory_apply_v12.py)，重新认证和核对版本，仅淘汰低优先级派生项，手工项保留，版本冲突返回 409。后台只生成建议。[隔离 MySQL](PHASE5-MEMORY-MEDIA.md)已验重启与重置，嵌入用桩 |
| [当前画面与片段](../EchoVideo/agent/src/main/java/com/tianmu/agent/video/VideoAnalysisService.java)、[转写查询](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/TranscriptQueryController.java) | [播放区间](../echoagent-python/src/echoagent/video/playback.py)、[视频问答](../echoagent-python/src/echoagent/video/chat.py)、[转写](../echoagent-python/src/echoagent/video/transcripts.py)和[缩略图](../echoagent-python/src/echoagent/video/pictures.py)按来源版本校验。分析上限 120 秒，转写查询上限 300 秒 | **媒体实测，推理用桩**　[仓库视频与 FFmpeg](PHASE5-MEMORY-MEDIA.md)已核对帧时间、音频采样、静音和换版拒绝。[自主转写](../echoagent-python/tests/test_media_v3.py)只读已有材料，当前播放位置最多回看 60 秒。五份转写回执仅一份含可引用正文，其他如实披露无音轨或未就绪。[进程内合并](../echoagent-python/src/echoagent/video/flights.py)按账号、来源版本、区间、策略、模型和读屏标志隔离。强制刷新绕过缓存和共享。池化 MySQL 配合 Worker 租约时可[跨进程合并和接管](PHASE7-ADAPTIVE-R17.md#视频分析与索引恢复)，派发结果未知时停止。单写仍限进程内共享，真实视听准确率待验 |
| [视频预分析](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/VideoIndexController.java)、[全片笔记](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/VideoNotesController.java) | [分析队列](../echoagent-python/src/echoagent/video/index.py)、[笔记作业](../echoagent-python/src/echoagent/video/notes.py)、[正文生成与复核](../echoagent-python/src/echoagent/video/synthesis.py)提供进度、重试、引用校验和有限修订 | **真实 MinIO，推理用桩**　[私有对象](../echoagent-python/src/echoagent/video/notes_objects.py)单件最多 1 MiB，已测重启、等长篡改 503 和换版 409。未配置时新任务内联 SQL，旧任务须保留原对象。仅当状态为 `PARTIAL`、失败依赖只有一个且符合原因限制时可[显式重试](../echoagent-python/tests/test_video_notes_depth_v12.py)，结果未知累计最多 3 次、质量不达标最多 4 次，未知预留按 `UNKNOWN_CHARGED` 记账。[混合音画笔记](PHASE7-RECOVERY-R16.md#视频和笔记)可按原覆盖状态导入。新笔记仅对完整 PCM 可证的全零区间免转写。真实账单待验 |
| [评论与弹幕反馈](../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackAnalysisService.java)、[报告交付](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/ReportController.java) | [快照](../echoagent-python/src/echoagent/feedback/snapshot.py)、[阶段工作流](../echoagent-python/src/echoagent/feedback/workflow.py)、[报告](../echoagent-python/src/echoagent/feedback/reports.py)支持原文追溯和 HTML、JSON 回读。新分析默认滚动七天，历史沿用原窗口。播放区间只限制画面。[自主 v3](../echoagent-python/src/echoagent/feedback/scope.py)允许只看评论并结合画面。若同时禁止和要求画面，先澄清 | **策略差异**　未要求画面时默认可直接分析留言。`assistant --require-visual` 可体验[先询问再按原快照续接](../echoagent-python/src/echoagent/feedback/consent.py)。[同站主对照](PHASE4-AUTONOMOUS-R4.md)中 Python 5 份报告两种格式均可读，Java `feedback-pipeline-v2` 的 JSON 均为 404，其他管线待验。第 12 轮已补齐代表项上下文及原文、回复出处 |
| [热评与原文](../echoagent-python/src/echoagent/feedback/reading.py)、[大报告](../echoagent-python/tests/test_feedback_depth_v12.py) | 热评按赞降序，未知值置后。须从偏移 0 连续读满目标数或读完。HTML 超过 256 KiB 先去图，再缩短和抽样内联原文，必要时省略原文池 | **合成数据验证**　1,500 条原文的 HTML 收缩至 185,040 字节，含 512 条摘录。授权 JSON 从冻结快照回填全部 1,500 条。固定正文仍超限时拒绝交付 |
| [分析进度和续权](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/FeedbackOperationController.java#L10-L24) | [进度与恢复接口](../echoagent-python/src/echoagent/feedback/api.py)和[已存快照](../echoagent-python/src/echoagent/feedback/stores.py)支持等待授权、重启检查和阶段恢复。自主实验冻结原请求、区间与版本 | **同站已验**　[报告和草稿主对照](phase3-planning/blind-v1/site-a4-a5-round8.json)中 Python 通过 9/9。单目标反馈失效后续权，原运行交付一份报告，未新增模型调用。Java 演示配置 5 成功、2 澄清、2 失败，计入原件和快照等完整断言后 0/9。已派发且结果不明时仍停止自动重试 |
| [反馈聚类](../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackClusters.java)、[向量检索](../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MilvusFeedbackVectorIndex.java) | [近邻筛选](../echoagent-python/src/echoagent/feedback/vectors.py)、[索引](../echoagent-python/src/echoagent/feedback/index.py)和[预热](../echoagent-python/src/echoagent/feedback/warm.py)支持受限查询与降级。[材料估算](../echoagent-python/src/echoagent/feedback/materials.py)含固定开销，32,767 和 32,768 字节直读，32,769 字节走代表筛选。中心化条件不足时回退原始余弦相似度。定向召回最多 14 条，每组附最多 5 条去重高赞回复 | **协议桩验证**　[520 条留言样本](../echoagent-python/tests/test_multimodal_retrieval_v5.py)保留原文，预算内选 32 组，送模型 10 组。已测换版、引用和降级。[筛选限制](../echoagent-python/src/echoagent/feedback/README.md)仍在，真实 Milvus、重排质量与吞吐待验 |
| [互动草稿](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/CreatorDraftController.java)、[确认发布](../EchoVideo/agent/src/main/java/com/tianmu/agent/interaction/CreatorPublicationService.java) | [工作台](../echoagent-python/src/echoagent/task_view.py)、[取材与条数](../echoagent-python/src/echoagent/draft_plan.py)、[预览与确认](../echoagent-python/src/echoagent/interaction.py#L284-L472)支持编辑、勾选、[冻结批次与重试](PUBLISH.md)。自主实验仅生成 1 至 10 条预览，无位置要求的视频级评论只取 0 ms 首帧 | **发布默认关闭**　[同站补测](phase3-planning/blind-v1/site-a5-tools-round8.json)两端各 3/3 预览成功、零发布。换版后 Python 拒绝旧预览（409），Java `demo,business,deepseek` 回环桩配置仍可读（200）。另有[隔离写入](PHASE3-PUBLISH.md)验证丢回包、重启与同批重试，浏览器止于预览 |
| [运行追踪](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/TraceQueryController.java)、[节点详情](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/TraceDetailController.java) | [执行记录](../echoagent-python/src/echoagent/telemetry.py)和[指标](../echoagent-python/src/echoagent/trace_metrics.py)提供模型、工具、技能、首段时间与用量。`METADATA_ONLY` 记录系统、工具、历史、摘要、记忆、证据、用户 7 类输入的 UTF-8 字节及占比、裁剪量和反馈前驱关系，不在 Trace 保存原文 | **仅统计构成**　字节占比不能推算计费 Token。未移植 [Kafka 导出](../EchoVideo/agent/src/main/java/com/tianmu/agent/harness/trace/KafkaTraceSink.java)及 [ClickHouse 归档](../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/ClickHouseTraceArchive.java)。[字段说明](PHASE7-TRACE-MIGRATION-R13.md) |
| [Trace 导出](../echoagent-python/src/echoagent/telemetry.py)与[死信运维](../echoagent-python/src/echoagent/trace_ops.py) | 配置目录或 OTLP 后最多尝试 5 次，持续失败转入死信。本人可分页查询、受控重入和按保留期清理。重入复核身份、会话、权限、运行及记忆版本，在同一事务更新队列与审计记录 | **离线操作**　CLI 需暂停 Agent 写入，保留站点认证。重入队列[已验证幂等](../echoagent-python/tests/test_trace_ops_v13.py)。外部已收数据无法撤回，回执不明时由接收端按 Trace/Span ID 去重 |

## 运行机制与验证缺口

按[第四阶段设计](PHASE4-DESIGN.md)，候选、提案、工具执行和交付分开核对。启用自主执行需配置模型，并同时开启 `ECHO_MODEL_FIRST`、`ECHO_MODEL_GUIDED`、`ECHO_MODEL_STRUCTURED`、`ECHO_AUTONOMOUS`。离线对照不会开启线上执行。

| 对照面 | 已有能力 | 尚不能据此得出的结论 |
| --- | --- | --- |
| [模型目录](../EchoVideo/agent/src/main/java/com/tianmu/agent/model/RuntimeModelCatalog.java)与[模型元数据](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/ModelsController.java) | [模型版本选择](../echoagent-python/src/echoagent/registry.py)、[可选发现](../echoagent-python/src/echoagent/discovery.py)、[模型调用](../echoagent-python/src/echoagent/model.py)与[流式返回](../echoagent-python/src/echoagent/stream.py) | 真实提供商接受哪些工具参数、流中断后如何计费、模型修订切换后回答质量如何，仍需在已授权的测试环境逐项验证 |
| [工具批处理](../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/ToolBatchExecutor.java)与[预算](../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/control/ModelBudget.java) | [工具清单](../echoagent-python/src/echoagent/catalog.py)、[规划与执行](../echoagent-python/src/echoagent/native.py)约束技能、参数、预算和纠错。[离线提案](PHASE4-SHADOW.md)最多描述四步，无执行权限。自主模式由服务重新绑定约束，逐步复核工具和证据 | [21 个工具与 8 个技能](../echoagent-python/src/echoagent/baseline.json)是描述清单。可并发批次和纠错策略未逐条对齐。切换策略前需排空在途作业，恢复时策略不符报 `EXECUTION_POLICY_CHANGED`。[执行限制](NATIVE.md) |
| [任务存储](../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MysqlRunRepository.java)与[等待操作](../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/OperationDispatcher.java) | [默认单写](../echoagent-python/src/echoagent/store.py)，规范化 MySQL 可显式启用[池化多写](../echoagent-python/src/echoagent/storage_pooled.py)。[启动恢复](../echoagent-python/src/echoagent/service.py#L249-L296)支持[只读与待交付检查点](../echoagent-python/src/echoagent/checkpoints.py)及[反馈分阶段恢复](../echoagent-python/src/echoagent/feedback/recovery.py) | [强制退出实验](CRASHCHECK.md)只覆盖特定恢复点。执行中缺安全检查点可报 `RUNNER_LOST`。已派发且结果不明、复合任务等待态丢失上下文时，以 `OPERATION_RESULT_UNKNOWN` 停止，避免重复计费或误报整链成功 |
| [运行、事件与消息存储](../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MysqlRunRepository.java) | 默认使用 `echo_documents_v1`。`ECHO_STORAGE_NORMALIZED=1` 试点将运行、事件、消息拆为[三张表](../echoagent-python/src/echoagent/storage_relational.py)，辅助文档仍在原表。[离线迁移与对账](../echoagent-python/src/echoagent/storage_migration.py)在 SQLite 和隔离 MySQL 各验证 500 次运行、3,000 条事件、1,000 条消息，按游标完整遍历 5 次 | 这组数据仅覆盖 Python v1 到规范化存储。迁移和回切都需停写。回切须先确认两库一致且 `rollback_safe=true`，新写入不会自动反向同步。生产数据量和切换时长待验 |
| [事件增量读取](../echoagent-python/src/echoagent/storage_relational.py)与[到期队列](../echoagent-python/src/echoagent/storage_due.py) | 规范化模式按游标每页至多 128 帧，逐帧核验授权。`echo_due_queue_v2` 与原标记同事务更新。[2,048 条 Trace 记录中有 16 条到期](../echoagent-python/tests/test_due_queue_v12.py)，MySQL 查询中位耗时由 22.271 降至 6.142 ms | [480 帧本机回放](phase3-planning/blind-v1/sse-replay-round12.json)中，池化 MySQL 续读最后 8 帧中位耗时由 33.503 降至 14.261 ms。全量回放需 4 页，由 123.843 增至 148.960 ms。授权使用本地计数实现。v1 保持整读 |
| [Java 原库](../EchoVideo/agent/src/main/resources/db/migration)到[规范化 Python 库](../echoagent-python/src/echoagent/java_migration.py) | 21 张表提取历史，9 张表的衍生数据按需重建，排除 28 张。原版 `demo,persistent` 实测 2 个会话、3 个运行、59 帧、6 条消息、5 份证据、6 份产物、3 条有效记忆、3 份运行记忆边界、1 份设置、1 个主题和 1 条删除墓碑。另用原版 Java 序列化的笔记和构造的发布行验证双 MySQL 回读 | [原站样本](PHASE7-TRACE-MIGRATION-R13.md#真实历史样本与限制)含 1 份 HTML，两端无 JSON。结构化报告、草稿和多来源记忆用构造样本。须停写、排空未决派发并备份原库与私有对象。[限同会话多来源](PHASE7-HISTORY-R15.md)，[会话摘要依赖](PHASE7-RECOVERY-R16.md#java-会话摘要依赖)按原消息重建，SESSION 作用域个人条目和在途笔记仍拒迁。向量和媒体索引另行授权重建 |
| [反馈作业](../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MysqlFeedbackJobStore.java)与[视频作业](../EchoVideo/agent/src/main/java/com/tianmu/agent/video/content/MysqlContentWorkStore.java) | `ECHO_WORKER_LEASES=1` 将[领取与续租](../echoagent-python/src/echoagent/worker_lease.py)用于[运行与反馈](../echoagent-python/src/echoagent/worker_runtime.py)、视频笔记、索引和[自动记忆队列](../echoagent-python/src/echoagent/memory_queue.py)。持有者在同一写回事务内核对租约，嵌套任务还要核对父级租约 | [真实站点四进程](PHASE7-DEPTH-PERF-R12.md#真实站点合流)在凭据交接后、外部派发前强杀 Worker，另一进程约 5.90 秒后接管。旧令牌写入返回 `409 STALE_WORKER_LEASE` 并回滚。派发后结果未知由[故障注入](../echoagent-python/tests/test_worker_multiprocess_v9.py)验证，真实付费调用仍需核账演练 |
| [场景清单](../EchoVideo/agent/eval/scenarios.json)与[工程定义](../EchoVideo/agent/eval/engineering-cases.json) | [路由脚本](../echoagent-python/scripts/inspect_routes.py)核对 49 组方法与路径，[离线评测](../echoagent-python/scripts/evaluate.py)将 24 个场景和 7 条工程定义映射到 33 项去重行为断言。[第 13 轮](PHASE7-TRACE-MIGRATION-R13.md)默认集 3,404 项均通过，含第 11 至 13 轮新增的 186、195 和 207 项 | 路由相同无法证明响应字段与错误分支完全一致。33 项与全量测试有重叠，不能相加。冻结题、同站业务和真实模型质量各自评估 |
| [冻结题集](BLIND-EVAL-V1.md)与[自主执行](PHASE4-AUTONOMOUS-R8.md) | 100 题、127 轮。70 个交付正例中，规则严格通过 27/70，标准、分步、结构化分步协议桩各 26/70，自主协议桩由 53/70 提升到 70/70。另有 10 个澄清题和 20 个保护题。正例末轮 `host_fallback` 第 3、4、8 轮依次为 37、1、0 | [第 13 轮回归](PHASE7-TRACE-MIGRATION-R13.md)中旧四组对第 2 轮、自主组对第 8 轮逐题零差异。五组保护均 20/20，越权读取、未确认发布和虚构证据均为 0 |

### 多进程验收与回切

- **进程与授权**　默认 `ECHO_PROCESS_ROLE=all`。拆分 `api` 与 `worker` 需同时启用 `ECHO_STORAGE_NORMALIZED=1`、`ECHO_STORAGE_POOLED=1`、`ECHO_WORKER_LEASES=1`，数据库为 `mysql+asyncmy`。业务角色拆分还需 `ECHO_WORKER_TLS_DIR`。签发 API 必须在交接时在线。[身份交接](../echoagent-python/src/echoagent/worker_grants.py)经同机双向 TLS 和租约复核，Worker 再向站点确认账号，[同租约二次交接](../echoagent-python/tests/test_worker_grants_v11.py)被拒。隔离探针在 Agent SQL 和 Redis 唤醒数据中未检出用户凭据。**原网站另在 Redis 保存带 TTL 的明文 JWT**，实测两账号在线时有 2 键，登出后归零。
- **事件流**　[第 9 轮 demo 实测](PHASE6-CONCURRENCY-R9.md#隔离实测)同键并发只受理一次，跨进程取消未产生产物。Redis 仅广播 32 字节唤醒摘要，正常、停机、重启后从放行 Worker 到下一帧分别为 90.386、5,004.354、59.393 毫秒。三次均从 SQL 核对 13 帧和唯一 `DONE`。在订阅端注入 401 后没有新帧。[第 12 轮真实站点](PHASE7-DEPTH-PERF-R12.md#真实站点合流)登出后 55.852 ms 断流，零新帧，旧身份新读 401，撤销视频权限后 4 个资源均返回 403。耗时均为隔离观测。
- **容量与回切**　同账号仍串行，工作队列共享索引行锁。[规模基准](PHASE6-CONCURRENCY-R9.md#迁移分页和并发受理)中 MySQL 池化分页 P95 为 25.721 毫秒，8 账号并发受理 P95 为 158.728 毫秒。该项仅测单进程存储层。升级规范化旧库前停写并备份，首次启动会在同一事务内分批补建到期索引，不可与旧写者混跑。池化回切前停写并停止所有池化实例，保留规范化库，以同版单写重启。回到旧 v1 库还要求迁移后无新写入并通过 [`rollback-check`](PHASE6-CONCURRENCY-R9.md#部署与回切)。

### Java 与 Python 同站灰度

[演练](../echoagent-python/scripts/rollout_live_check.py)使用真实网站、Redis、三实例 MySQL、Java Agent `demo,business,persistent`、规范化 Python Agent 和 [SQLite 分流网关](../echoagent-python/src/echoagent/rollout.py)。两端分别保有自己的历史。变更路由时短停网关，两个上游持续运行。

1. **按账号固定写端**　A 留在 Java，B 从 Java 切到 Python。同一账号并发提交同键请求只受理一次，异体 409。跨账号或在另一端直接读私有运行均为 404。
2. **续权与重连**　B 的网站会话过期后进入 `WAITING_AUTH`。重新登录后同一作业 `authGeneration=1`，原快照只导出一次。游标 1 后补回 15 帧，拼接与完整事件流一致。
3. **冻结与回切**　另一个等待作业尚未交付时冻结。新受理和活动 SSE 返回 409，已终态的历史仍可读。释放至终态实测 141 ms，仅计排空这一步。有活跃任务、计费不明、清单过时或未核验时，均拒绝回切。
4. **独立核账**　B 按 Java → Python → Java 完成三代切换后，Python 的 4 个运行仍可读，追加、取消和删除均被拒。Java 端 3 个运行共 45 帧，Python 端 4 个运行共 39 帧，每个运行只有一个 `DONE`。Java 18 次调用来自脚本，Python 模型调用为 0。没有自动反向同步或真实付费对账。

## 复跑多轮对照

以下是 2026-12-25 在 `933f92c` 对应代码上的历史对照。[逐轮记录](main-turns.json)与[第九轮记录](round9-turns.json)相比，只有 `sources/3` 两端的受理时刻及其相关窗口时间变化，五轮终态差异保持不变。Python 独立预期检查通过 35/35，包含澄清、无模型提示及拒绝。[后续裁决](PARITY-DECISIONS.md)保留原始计数，五处终态和三处回执差异有前后轮依赖。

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

**窗口二**　输入窗口一的临时目录。参数 `--java-archive` 需指向实际包含 `spans*.jsonl` 的 `trace/archive`。只给 `trace` 会报缺失根追踪，历史复核曾遇到这一问题，修正目录后重新执行。结果有效的条件是脚本退出码为零、归档齐全且 Python 独立断言通过。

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

结束后在窗口一按 Ctrl+C 停止本次 Java 演示服务。保留所需的脱敏摘要。当时的复核采用相同的 `compare`、`counts` 与 `check_python` 函数，通过临时目录与动态回环端口自动管理进程。

## 怎么判断还剩多少

核心用户入口均有 Python 路径，差距主要集中在三处。

1. **业务口径。** 保留[历史多轮对照](ROUND7.md#多轮对照)的数据。第 8 轮已在自主路径落实 [`feedback-07` 裁决](PARITY-DECISIONS.md)，并[验证文字来源与画面许可的正反例](../echoagent-python/tests/test_media_v3.py)。仍需复核 Java 其他分析管线的 JSON 回读、生产配置的换版隔离及真实发布审批、幂等和异常核账。
2. **模型与媒体质量。** 先冻结未见题集 v2，在授权强模型端点验证泛化、保护与成本。再基于[第 5 轮](PHASE5-MEMORY-MEDIA.md)的引用与采样检查，使用授权实片、人工标注和真实 Milvus 评估转写准确率、召回、误带率与报告质量。
3. **部署与恢复。** 依据[第 12 轮实测](PHASE7-DEPTH-PERF-R12.md)评估热点账号、连接池负载、队列补建和跨主机授权。按[第 13 轮导入条件](PHASE7-TRACE-MIGRATION-R13.md#导入条件与回退)复核业务租户与账号映射、对象清单和原库备份，计时目标规模的导入、验证与恢复。再用投产拓扑演练新增写入对账、旧端保留和回切。

目前没有约定功能权重，也缺少独立的模型质量验收和生产规模故障演练。现阶段可以比较每组测试的通过数与已知差异，不能可靠推算整体还原百分比。
