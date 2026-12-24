# 01 · 对外行为与工具清单

[返回总方案](README.md) · 基线 a9fefd4956 · 下面是迁移待办，不表示已经实现。

## 统计范围

从 14 个 Agent 控制器按 HTTP 方法和路径列出 49 个端点，另列 Java 业务服务 8 个桥接控制器的 22 个端点。同一路径不同方法分别计数。没有把 Actuator、网站普通业务 API、前端页面、新方案建议的接口计入。源码中的条件装配取并集，不等于某个运行环境全部开放。表中每行链接给出处理方法，重建 DTO 时还应核对其引用的记录类型和序列化设置。该表不是完整 OpenAPI 定义。

## 一、Python 要接替的 HTTP 接口

路径都省略 `/api/agent`。保留外部字段拼写与大小写，部分接口使用 camelCase，分析任务使用 snake_case。客户端进入助手的身份校验与资源访问分别执行。

| 方法 | 相对路径 | 行为与兼容重点 | Java 入口 |
|---|---|---|---|
| POST | `/runs` | 提交任务。可选 Idempotency-Key，202 + Location + Snapshot | [Agent L38](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/AgentController.java#L38-L45) |
| GET | `/runs/{id}` | 读取所属任务的 Snapshot | [Agent L46](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/AgentController.java#L46-L49) |
| GET | `/runs/{id}/events` | SSE，Last-Event-ID 默认 0，校验所属任务 | [Agent L50](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/AgentController.java#L50-L55) |
| POST | `/runs/{id}/cancel` | 取消已归属任务，返回状态快照 | [Agent L56](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/AgentController.java#L56-L59) |
| GET | `/runs/{id}/evidence/{evidenceId}` | 按任务内 evidenceId 查证据，缺失报 RESULT_NOT_FOUND | [Agent L60](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/AgentController.java#L60-L68) |
| GET | `/capabilities` | 展示 chat、creatorTools、videoContext，展示标记不能授权工具 | [AssistantCapabilities L14](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/AssistantCapabilitiesController.java#L14-L30) |
| GET | `/videos/{videoId}/access` | 确认作者入口，视频公开不等于能进作者助手 | [CreatorAccess L33](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/CreatorAccessController.java#L33-L41) |
| GET | `/videos/mine` | 查询自己的视频，query/offset/limit | [CreatorAccess L42](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/CreatorAccessController.java#L42-L51) |
| GET | `/videos/mine/history` | 按 beforeVideoId 游标查更早视频 | [CreatorAccess L52](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/CreatorAccessController.java#L52-L82) |
| GET | `/runs/{runId}/creator-draft` | 读取成功任务的草稿，响应 no-store | [CreatorDraft L29](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/CreatorDraftController.java#L29-L32) |
| POST | `/runs/{runId}/creator-draft/confirm` | 提交确认的 items，冻结实际选择，不能直接接受模型发帖 | [CreatorDraft L33](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/CreatorDraftController.java#L33-L38) |
| GET | `/runs/{runId}/analysis` | 按 run 查 job_id、phase、completed_work、model_calls、charged_tokens、deadline、error_code | [FeedbackOperation L16](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/FeedbackOperationController.java#L16-L20) |
| POST | `/runs/{runId}/analysis/resume` | 核对 WAITING_OPERATION 与 job 绑定，更新授权，WAITING_AUTH 时唤醒 | [FeedbackOperation L21](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/FeedbackOperationController.java#L21-L27) |
| GET | `/models` | 模型候选，未接目录时返回空列表 | [Models L13](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/ModelsController.java#L13-L16) |
| GET | `/models/metadata` | 可用模型元数据，缺提供方则空列表 | [Models L17](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/ModelsController.java#L17-L21) |
| PUT | `/memory-settings/automatic` | expectedVersion + enabled，自动学习开关 | [PersonalMemory L49](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java#L49-L51) |
| GET | `/memory-topics` | 主题列表 | [PersonalMemory L52](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java#L52-L52) |
| POST | `/memory-topics` | 创建主题，输入 name | [PersonalMemory L53](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java#L53-L53) |
| GET | `/runs/{runId}/memory` | 本轮引用快照，按可见性返回 id、版本和可读内容 | [PersonalMemory L54](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java#L54-L68) |
| GET | `/runs/{runId}/memory-jobs` | 本轮后台任务 | [PersonalMemory L69](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java#L69-L69) |
| POST | `/runs/{runId}/memory-jobs/{jobId}/retry` | 在原任务作用域重试指定 job | [PersonalMemory L70](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java#L70-L70) |
| GET | `/memory-settings` | 账户设置 | [PersonalMemory L71](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java#L71-L73) |
| PATCH | `/memory-settings` | expectedVersion + mode | [PersonalMemory L74](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java#L74-L76) |
| GET | `/memories` | 按 scopeType、scopeKey、beforeSequence、limit、query 分页 | [PersonalMemory L77](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java#L77-L82) |
| GET | `/memories/{id}` | 单项，先按存量作用域鉴权 | [PersonalMemory L83](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java#L83-L85) |
| POST | `/memories` | Idempotency-Key，expectedVersion 必须为 0 | [PersonalMemory L86](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java#L86-L90) |
| PATCH | `/memories/{id}` | Idempotency-Key + expectedVersion，同时重验新旧作用域 | [PersonalMemory L91](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java#L91-L100) |
| DELETE | `/memories/{id}` | Idempotency-Key + 查询参数 expectedVersion | [PersonalMemory L101](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java#L101-L104) |
| POST | `/memories/reset` | 账户重置，必须带 Idempotency-Key | [PersonalMemory L105](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java#L105-L109) |
| GET | `/runs/{runId}/reports/{artifactId}` | 下载 HTML，保留 no-store、CSP、nosniff | [Report L17](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/ReportController.java#L17-L26) |
| GET | `/runs/{runId}/reports/{artifactId}/json` | 重新核对产物及反馈证据，普通报告不保证有 JSON | [Report L27](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/ReportController.java#L27-L36) |
| GET | `/sessions/{id}/messages` | 按 before 读取历史，先校验会话归属 | [Storage L30](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/StorageController.java#L30-L32) |
| GET | `/runs/{id}/artifacts` | 列任务产物，要求持久化管理能力 | [Storage L33](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/StorageController.java#L33-L36) |
| DELETE | `/sessions/{id}` | 请求删除会话，202，不等于物理清理完成 | [Storage L37](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/StorageController.java#L37-L40) |
| GET | `/runs/{id}/artifacts/{artifact}` | 读取受权 JSON 产物，no-store | [Storage L41](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/StorageController.java#L41-L47) |
| GET | `/runs/{runId}/trace-payloads/{spanId}/{direction}/{bytes}/{sha}` | 原始详情须校验 run、span、方向、大小与摘要，必要时复验来源权限 | [TraceDetail L19](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/TraceDetailController.java#L19-L35) |
| GET | `/traces/{traceId}/records` | 面向展示的 TraceRecord 列表 | [TraceQuery L15](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/TraceQueryController.java#L15-L19) |
| GET | `/traces/{traceId}` | TraceEnvelope 列表 | [TraceQuery L20](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/TraceQueryController.java#L20-L27) |
| GET | `/videos/{videoId}/transcript/identity` | 获取当前内容身份 | [TranscriptQuery L28](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/TranscriptQueryController.java#L28-L31) |
| POST | `/videos/{videoId}/transcript/query` | 带业务上下文查现成转写 | [TranscriptQuery L32](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/TranscriptQueryController.java#L32-L37) |
| POST | `/videos/{videoId}/transcript/citation` | 按 context 和 citationId 获取引文 | [TranscriptQuery L38](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/TranscriptQueryController.java#L38-L44) |
| GET | `/videos/{videoId}/index` | 索引状态，未建立为 NOT_INDEXED 和空 chunks | [VideoIndex L18](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/VideoIndexController.java#L18-L18) |
| POST | `/videos/{videoId}/index` | 开始索引 | [VideoIndex L19](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/VideoIndexController.java#L19-L19) |
| DELETE | `/videos/{videoId}/index` | 取消索引，未建立返回 NOT_INDEXED | [VideoIndex L20](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/VideoIndexController.java#L20-L21) |
| GET | `/videos/{videoId}/notes` | 查询笔记状态，可能 NOT_STARTED | [VideoNotes L36](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/VideoNotesController.java#L36-L40) |
| POST | `/videos/{videoId}/notes` | Idempotency-Key 与 sourceVersion，202 | [VideoNotes L41](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/VideoNotesController.java#L41-L46) |
| GET | `/videos/{videoId}/notes/{jobId}` | 按视频与 jobId 查当前状态 | [VideoNotes L47](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/VideoNotesController.java#L47-L51) |
| POST | `/videos/{videoId}/notes/{jobId}/retry` | 校验视频归属后重试，202 | [VideoNotes L52](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/VideoNotesController.java#L52-L57) |
| GET | `/videos/{videoId}/notes/{jobId}/document` | 读取已发布的文档并复核 coverage 对应视频 | [VideoNotes L58](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/VideoNotesController.java#L58-L65) |

### 接口级约束

- [创建任务](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/AgentController.java#L18-L45)包含 message、sessionId、replyToRunId、context、modelId。原 message 限长 2000 且非空白，modelId 限长 64。[RequestContext](../../EchoVideo/agent/src/main/java/com/tianmu/agent/core/RequestContext.java#L3-L17) 的 videoId 是正整数字符串，playbackMs 范围 0–3600000，sourceVersion 为可选 64 位小写十六进制字符串。复现 Java 字符长度校验时专测 emoji 和组合字符。
- [Event、Snapshot](../../EchoVideo/agent/src/main/java/com/tianmu/agent/core/AgentTypes.java#L206-L219) 与 [Answer](../../EchoVideo/agent/src/main/java/com/tianmu/agent/core/AgentTypes.java#L37-L47) 要保留可空值、序号、证据、计费和终止原因。领域状态只有 [7 个](../../EchoVideo/agent/src/main/java/com/tianmu/agent/core/AgentTypes.java#L10-L12)。SSE 重连看 [02](02-runtime.md)。
- [原错误映射](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/ApiExceptionHandler.java#L11-L35) 使用 code 和 message。Python 注册领域异常处理器与请求校验异常处理器。普通校验错误按原契约返回 400 INVALID_REQUEST，权限 401/403，找不到 404，冲突 409，事件过期 410，过大 413，容量 429，依赖失败 503，内容查询超时 504。必须逐个对照错误码，例如未列入专门映射的 AgentException 走 400。不可把业务桥的 422 或框架自带的校验错误直接透出。
- [个人记忆管理](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java#L19-L48)、[转写查询](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/TranscriptQueryController.java#L13-L26)、[视频笔记](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/VideoNotesController.java#L14-L24)有独立启用条件。存储接口中[部分方法要求持久化管理组件](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/StorageController.java#L22-L45)。区分未注册、依赖不可用、未生成、用户无权这四类响应。

## 二、Python 调用、Java 保留的内部接口

以下路径省略 `/internal/agent`。处理服务凭证对应 X-Content-Processing-Token，向量工作凭证对应 X-Vector-Work-Token，普通作者与媒体读取沿用用户授权。不要把后台凭证、下载地址或 Bearer 放入模型可见工具参数。开关与请求头见对应控制器类头及方法。

| 方法 | 相对路径 | 作用和调用边界 | 业务入口 |
|---|---|---|---|
| GET | `/principal` | 用户身份、租户 | [AgentBridge L20](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/AgentBridgeController.java#L20-L23) |
| GET | `/video-context` | 按 videoId 读取页面上下文，可选封面 | [AgentBridge L24](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/AgentBridgeController.java#L24-L27) |
| GET | `/my-videos` | 查我的视频，支持日期、页偏移、游标 | [AgentBridge L28](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/AgentBridgeController.java#L28-L34) |
| POST | `/authorize-readable` | 可读视频集合 | [AgentBridge L35](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/AgentBridgeController.java#L35-L38) |
| POST | `/authorize` | 作者资源集合，区别于可读 | [AgentBridge L39](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/AgentBridgeController.java#L39-L43) |
| GET | `/metrics` | 按视频、自然日和 metric 查询 | [AgentBridge L44](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/AgentBridgeController.java#L44-L53) |
| GET | `/danmaku-analysis` | 时间范围内的弹幕概览 | [AgentBridge L54](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/AgentBridgeController.java#L54-L59) |
| POST | `/content-processing/grants` | 处理服务凭证。requestId、videoId 换 grant | [ContentProcessing L34](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/ContentProcessingController.java#L34-L41) |
| POST | `/content-processing/check` | 处理服务凭证。按检查点复验 grant | [ContentProcessing L42](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/ContentProcessingController.java#L42-L45) |
| POST | `/content-processing/media` | 处理服务凭证。按授权区间取媒体 | [ContentProcessing L46](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/ContentProcessingController.java#L46-L54) |
| POST | `/content-processing/grants/{id}/revoke` | 处理服务凭证。撤销授权 | [ContentProcessing L55](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/ContentProcessingController.java#L55-L61) |
| GET | `/content-identity` | 当前内容身份，另要求 content-reading | [ContentReadBridge L15](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/ContentReadBridgeController.java#L15-L22) |
| POST | `/creator-publications` | 作者一次提交评论或弹幕批次，回包为 published 布尔值 | [CreatorPublication L17](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/CreatorPublicationController.java#L17-L27) |
| POST | `/feedback-snapshot` | 作者反馈快照 NDJSON，完整读取到 receipt | [FeedbackSnapshot L15](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/FeedbackSnapshotController.java#L15-L25) |
| POST | `/vector-work/claim` | 向量工作凭证。领取租约，无任务 204 | [FeedbackVectorWork L24](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/FeedbackVectorWorkController.java#L24-L24) |
| POST | `/vector-work/snapshot` | 向量工作凭证。按租约获取工作快照 | [FeedbackVectorWork L25](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/FeedbackVectorWorkController.java#L25-L31) |
| POST | `/vector-work/complete` | 向量工作凭证。报告成功或失败 | [FeedbackVectorWork L32](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/FeedbackVectorWorkController.java#L32-L34) |
| POST | `/notes-processing/check` | 处理服务凭证。复核笔记上下文 | [NotesProcessing L35](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/NotesProcessingController.java#L35-L35) |
| POST | `/notes-processing/grants` | 处理服务凭证。签发笔记用途 grant | [NotesProcessing L36](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/NotesProcessingController.java#L36-L43) |
| GET | `/video-source` | 读取媒体源版本与时长 | [VideoContentBridge L13](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/VideoContentBridgeController.java#L13-L16) |
| GET | `/video-content-media` | 带版本、区间与 maxFrames 采样 | [VideoContentBridge L17](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/VideoContentBridgeController.java#L17-L22) |
| GET | `/video-content-frame` | 按版本和 atMs 取单帧 | [VideoContentBridge L23](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/VideoContentBridgeController.java#L23-L32) |

## 三、模型工具全集

共 21 份工具描述与 21 个同名处理器。名字和参数来自 tool.json 的 inputSchema，星号标示顶层必填。没有参数的工具会依赖任务上下文。点击“参数”查看嵌套约束。可读目录不代表可执行权限。[注册阶段](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/ToolRegistry.java#L15-L40)检查集合一致和技能关联，[发现与执行](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/ToolRegistry.java#L52-L81)仍需任务快照、工具可见性与已激活技能。Python 侧应保存目录版本，构建模型可见子集，并在执行前独立检查。

| 工具 | 参数名 | 用途 | 定义与 Java 处理器 |
|---|---|---|---|
| `analyze_comments` | — | 分析评论 | [参数 L1](../../EchoVideo/agent/src/main/resources/tools/analyze_comments/tool.json#L1-L10) · [执行 L9](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/AnalyzeCommentsTool.java#L9-L12) |
| `analyze_danmaku` | `video_evidence_id` | 分析弹幕 | [参数 L1](../../EchoVideo/agent/src/main/resources/tools/analyze_danmaku/tool.json#L1-L17) · [执行 L9](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/AnalyzeDanmakuTool.java#L9-L12) |
| `analyze_feedback` | `video_evidence_id`, `analysis_id` | 统一反馈分析 | [参数 L1](../../EchoVideo/agent/src/main/resources/tools/analyze_feedback/tool.json#L1-L23) · [执行 L10](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/AnalyzeFeedbackTool.java#L10-L15) |
| `analyze_video_content` | `video_id*`, `start_ms`, `end_ms`, `focus` | 读取视频区间、画面证据 | [参数 L1](../../EchoVideo/agent/src/main/resources/tools/analyze_video_content/tool.json#L1-L36) · [执行 L21](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/AnalyzeVideoContentTool.java#L21-L106) |
| `ask_clarification` | `question*` | 澄清，通用工具 | [参数 L1](../../EchoVideo/agent/src/main/resources/tools/ask_clarification/tool.json#L1-L12) · [执行 L12](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/AskClarificationTool.java#L12-L18) |
| `create_feedback_report` | `evidence_id`, `comment_evidence_id`, `danmaku_evidence_id` | 按已有分析证据出报告 | [参数 L1](../../EchoVideo/agent/src/main/resources/tools/create_feedback_report/tool.json#L1-L29) · [执行 L14](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/CreateFeedbackReportTool.java#L14-L67) |
| `create_video_report` | `evidence_id*` | 按视频证据出报告 | [参数 L1](../../EchoVideo/agent/src/main/resources/tools/create_video_report/tool.json#L1-L19) · [执行 L13](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/CreateVideoReportTool.java#L13-L37) |
| `generate_feedback_report` | `materials_id*`, `video_evidence_id` | 按代表材料及可选画面出报告 | [参数 L1](../../EchoVideo/agent/src/main/resources/tools/generate_feedback_report/tool.json#L1-L25) · [执行 L6](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/GenerateFeedbackReportTool.java#L6-L17) |
| `prepare_comment_draft` | `video_id*`, `video_evidence_id*`, `items*`, `feedback_evidence_id` | 准备评论草稿 | [参数 L1](../../EchoVideo/agent/src/main/resources/tools/prepare_comment_draft/tool.json#L1-L59) · [执行 L12](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/PrepareCommentDraftTool.java#L12-L16) |
| `prepare_creator_interactions` | `video_id*`, `video_evidence_id*`, `kind*`, `items*` | 兼容旧任务的草稿入口 | [参数 L1](../../EchoVideo/agent/src/main/resources/tools/prepare_creator_interactions/tool.json#L1-L63) · [执行 L13](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/PrepareCreatorInteractionsTool.java#L13-L15) |
| `prepare_danmaku_draft` | `video_id*`, `video_evidence_id*`, `items*`, `feedback_evidence_id` | 准备弹幕草稿 | [参数 L1](../../EchoVideo/agent/src/main/resources/tools/prepare_danmaku_draft/tool.json#L1-L66) · [执行 L12](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/PrepareDanmakuDraftTool.java#L12-L16) |
| `prepare_feedback_materials` | — | 准备报告代表材料 | [参数 L1](../../EchoVideo/agent/src/main/resources/tools/prepare_feedback_materials/tool.json#L1-L5) · [执行 L6](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/PrepareFeedbackMaterialsTool.java#L6-L10) |
| `query_danmaku` | `video_id*`, `start*`, `end*` | 弹幕概览 | [参数 L1](../../EchoVideo/agent/src/main/resources/tools/query_danmaku/tool.json#L1-L32) · [执行 L16](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/QueryDanmakuTool.java#L16-L49) |
| `query_video_metrics` | `video_id*`, `date*`, `metric*` | 查询作者日指标 | [参数 L1](../../EchoVideo/agent/src/main/resources/tools/query_video_metrics/tool.json#L1-L34) · [执行 L15](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/QueryVideoMetricsTool.java#L15-L32) |
| `read_history` | `before`, `limit`, `query` | 历史对话 | [参数 L1](../../EchoVideo/agent/src/main/resources/tools/read_history/tool.json#L1-L28) · [执行 L9](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/ReadHistoryTool.java#L9-L18) |
| `read_report` | `run_id*`, `artifact_id*`, `section`, `offset`, `limit` | 读取报告节选 | [参数 L1](../../EchoVideo/agent/src/main/resources/tools/read_report/tool.json#L1-L48) · [执行 L8](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/ReadReportTool.java#L8-L18) |
| `read_result` | `result_id*`, `offset`, `limit`, `section`, `topic_id`, `original_id` | 按结果证据和分页参数回读 | [参数 L1](../../EchoVideo/agent/src/main/resources/tools/read_result/tool.json#L1-L55) · [执行 L13](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/ReadResultTool.java#L13-L56) |
| `read_skill` | `name*`, `resource`, `offset`, `limit` | 加载技能或指定资源，通用工具 | [参数 L1](../../EchoVideo/agent/src/main/resources/tools/read_skill/tool.json#L1-L36) · [执行 L11](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/ReadSkillTool.java#L11-L49) |
| `read_video_transcript` | `query` | 查询可用转写 | [参数 L1](../../EchoVideo/agent/src/main/resources/tools/read_video_transcript/tool.json#L1-L10) · [执行 L15](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/ReadVideoTranscriptTool.java#L15-L25) |
| `search_feedback` | `result_id*`, `query*`, `offset`, `limit` | 搜索本次分析材料 | [参数 L1](../../EchoVideo/agent/src/main/resources/tools/search_feedback/tool.json#L1-L38) · [执行 L7](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/SearchFeedbackTool.java#L7-L15) |
| `search_my_videos` | `query`, `start_date`, `end_date`, `offset`, `limit` | 搜索自己发布的视频 | [参数 L1](../../EchoVideo/agent/src/main/resources/tools/search_my_videos/tool.json#L1-L41) · [执行 L16](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/SearchMyVideosTool.java#L16-L38) |

## 四、技能与工具的多对多关系

技能有 8 份清单，同一工具可被多个技能使用。实际暴露还受请求类型和运行策略限制。这里只列公开登记关系，不复制提示词。

| 技能 | 声明的工具 | 来源 |
|---|---|---|
| `audience-report` | `read_result`, `search_feedback`, `analyze_video_content`, `analyze_feedback`, `create_feedback_report`, `analyze_comments`, `analyze_danmaku`, `prepare_feedback_materials`, `generate_feedback_report` | [登记 L1](../../EchoVideo/agent/src/main/resources/skills/audience-report/skill.json#L1-L17) |
| `comment-analysis` | `read_result`, `search_feedback`, `analyze_video_content`, `analyze_feedback`, `analyze_comments`, `analyze_danmaku`, `create_feedback_report`, `prepare_feedback_materials`, `generate_feedback_report` | [登记 L1](../../EchoVideo/agent/src/main/resources/skills/comment-analysis/skill.json#L1-L16) |
| `danmaku-analysis` | `read_result`, `search_feedback`, `query_danmaku`, `analyze_video_content`, `analyze_feedback`, `create_feedback_report`, `analyze_comments`, `analyze_danmaku`, `prepare_feedback_materials`, `generate_feedback_report` | [登记 L1](../../EchoVideo/agent/src/main/resources/skills/danmaku-analysis/skill.json#L1-L17) |
| `resource-discovery` | `read_result`, `read_history`, `search_my_videos`, `read_report`, `search_feedback` | [登记 L1](../../EchoVideo/agent/src/main/resources/skills/resource-discovery/skill.json#L1-L15) |
| `smart-comment` | `read_result`, `analyze_video_content`, `prepare_creator_interactions`, `prepare_comment_draft`, `analyze_feedback` | [登记 L1](../../EchoVideo/agent/src/main/resources/skills/smart-comment/skill.json#L1-L15) |
| `smart-danmaku` | `read_result`, `analyze_video_content`, `prepare_creator_interactions`, `prepare_danmaku_draft`, `analyze_feedback` | [登记 L1](../../EchoVideo/agent/src/main/resources/skills/smart-danmaku/skill.json#L1-L15) |
| `video-content` | `read_result`, `analyze_video_content`, `read_video_transcript`, `create_video_report` | [登记 L1](../../EchoVideo/agent/src/main/resources/skills/video-content/skill.json#L1-L11) |
| `video-metrics` | `query_video_metrics` | [登记 L1](../../EchoVideo/agent/src/main/resources/skills/video-metrics/skill.json#L1-L11) |

## 五、49 个端点的 Python 归属和验收批次

按[目标目录](06-python.md)和[实施批次](07-migration.md)分配，每个外部端点只计一次。表中指定的是主要验收责任。所有模块仍需复用身份、对象可见性和错误映射。

| 对照范围 | 数量 | Python 主要模块 | 批次与容易遗漏的验收点 |
|---|---:|---|---|
| [任务和证据](01-contracts.md#L15-L19) | 5 | runtime、graphs | M1–M2，重传、事件游标、取消、终态竞争、证据隔离 |
| [入口和视频选择](01-contracts.md#L20-L23) | 4 | access、query | M1，区分功能可见、公开可读和作者本人 |
| [草稿和确认](01-contracts.md#L24-L25) | 2 | interaction | M5，原稿、已选载荷、业务回执三者分别保存 |
| [分析进度与补授权](01-contracts.md#L26-L27) | 2 | feedback、runtime | M3，验证任务和作业绑定，超时后不能无条件重启 |
| [模型目录](01-contracts.md#L28-L29) | 2 | model | M2 接适配器，M4 对齐目录缺失时的行为 |
| [记忆与设置](01-contracts.md#L30-L43) | 14 | memory | M4，覆盖自动开关、主题、历史快照、作业、版本冲突与删除 |
| [报告](01-contracts.md#L44-L45) | 2 | feedback、video | M3，分别核对页面可见范围和结构化来源 |
| [历史与产物](01-contracts.md#L46-L49) | 4 | query、adapters | M2–M4，删除后的历史、产物与旧引用要共同检查 |
| [追踪查询](01-contracts.md#L50-L52) | 3 | telemetry | M4，归档未接、范围越权和大对象摘要错误分别验收 |
| [转写、索引与笔记](01-contracts.md#L53-L63) | 11 | video | M4，重点核对内容换版、索引中断、过期引用与重试 |

22 个内部接口仍由网站提供，Python 只实现调用适配器。21 个工具也不需要逐一暴露成公网路由。两者均不计入这里的 49 个外部端点。
