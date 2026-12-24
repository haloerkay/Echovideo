# 04 观众反馈 · 从一条弹幕到一份可追溯的报告

基线为 EchoVideo `a9fefd4`。前三节描述 Java 现状，第四节标出 Python 复现建议。下文只涉及业务数据、工具契约、任务调度和交付。

## ① 先分清三种数字

假设 30 条留言里有 3 条作者回复、7 条纯表情，其余 20 条中有 8 条被确认与「字幕太小」有关。报告可以说「有 8 条证据支持这个观察」。若模型只看过代表材料，就不能据此断言其余 12 条都没有这个问题。再把按发布时间统计的留言高峰当成视频里的具体秒数，还会把创作者引到错误片段。

复现时要让用户能查清**收到了多少、哪些有分析价值、结论具体引用了什么**。重排路径分别记录原始量、有效量和已确认原文的去重数。主题间可部分重叠，不能直接把卡片数字相加。[计数与解释口径](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackReportJson.java#L103-L139)

## ② 从用户意图到交付

```mermaid
flowchart TD
    T[冻结视频、来源、时间、关注点] --> O[弹幕概览]
    T --> Q[快捷问答或热评]
    Q --> S[原文快照]
    S --> A[主题阅读或定向检索]
    T --> R[反馈报告]
    R --> M[一次导出并核对回执]
    M --> P[按所选来源准备评论和弹幕]
    P -->|关闭压缩| F[原文分批分类和分层归并]
    P -->|压缩开启| C{材料协议}
    C -->|五桶| B[向量分桶和代表复核]
    C -->|重排且可直读| D[精确分组]
    C -->|重排且超预算或关闭直读| V[筛选、向量分桶、重排]
    D --> E[补充关注点和楼内回复]
    V --> E
    E --> H[确认主题后撰写]
    F --> G[核验覆盖、引用与权限]
    B --> G
    H --> G
    G --> X[空反馈回执、简报、完整报告或失败]
```

| 用户意图 | 现有工具及行为 |
|---|---|
| 弹幕量和活跃时段 | `query_danmaku` 查总量、去重发送者、12 个发布时间桶。带 audience 时给模型的投影只保留概览和播放分布等有限字段。[业务聚合](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/BusinessDanmakuAnalysis.java#L44-L68) [工具投影](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/QueryDanmakuTool.java#L19-L46) |
| 「大家主要吐槽什么」 | `analyze_feedback` 的 `feedback-quick-v1` 保存完整快照。超过 320 组时按作者、点赞、弹幕频次、长度和时间选组，再切批。模型覆盖检查针对选中部分。[选组](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackPlanner.java#L173-L205) [归并](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackAnalysisService.java#L484-L515) |
| 「给我前三条热评」 | 非报告问答中，仅选评论且明确要求排行时用 `feedback-ranked-comments-v1`，跳过主题分组。[协议选择](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/FeedbackTaskPolicy.java#L12-L25)按点赞降序，未知值排末尾。必须从偏移 0 连续读到所需条数或读完，不能只报第一条。[快照](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackPlanner.java#L75-L106) [排序](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackAnalysisService.java#L1239-L1251) [阅读门槛](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/AnalysisExecutionPolicy.java#L140-L185) |
| 普通报告 | `feedback-pipeline-v2` 按需调用 `analyze_comments` 和 `analyze_danmaku`，再用 `create_feedback_report` 收齐同一次运行、同一作业的来源凭据。旧 `feedback-analysis-v1` 的单个 `evidence_id` 仍有兼容入口，禁止混传。[来源核验](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/ToolDispatcher.java#L547-L573) [兼容参数](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/CreateFeedbackReportTool.java#L27-L65) |
| 压缩报告 | `prepare_feedback_materials` 返回统计与 `materials_id`，再用 `generate_feedback_report` 提交，可附本轮视频凭据。与普通报告工具互斥。新任务选择 `feedback-five-buckets-v2` 或 `feedback-five-rerank-v1`，既有作业沿用已冻结的代表材料版本，包括旧 `feedback-representatives-v1`。[工具过滤](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/ToolDispatcher.java#L85-L91) [绑定](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/ToolDispatcher.java#L497-L525) [版本](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackCompression.java#L21-L27) [选择](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackPreparationService.java#L41-L49) |

追问原话时，普通快捷问答可按 `read_result` 的 `next_offset` 读完顶层主题，也可定向读 `originals` 或用 `search_feedback`。后者忽略大小写做字面匹配，分别统计正文命中和仅父链命中，首页另列高赞命中项，每页最多 10 条。需要全文时用 `original_text` 按原文 ID 读取，带主题 ID 时校验成员关系。[完整原文](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackAnalysisService.java#L1156-L1188) 代表材料禁止模型借此展开全部原文。历史报告用 `read_report` 定位旧快照，明确索要原话时由宿主查正文并直接交付，支持指定赞数或最高赞前 1～10 条。[当前搜索](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackAnalysisService.java#L856-L909) [读取限制](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackAnalysisService.java#L1188-L1195) [历史路由](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/ToolDispatcher.java#L419-L451) [历史筛选](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackAnalysisService.java#L714-L755) [历史交付](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/HistoricalReportReader.java#L72-L115)

## ③ 亲眼读这五处

### 1. 一次导出锁定两个来源

先读 [BusinessFeedbackSnapshot.write](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/BusinessFeedbackSnapshot.java#L40-L76)。业务侧对 `POST /internal/agent/feedback-snapshot` 鉴权，在只读可重复读事务中校验未删除视频归属，再按主键每批 500 条导出到私有临时文件。事务结束后流式发送 NDJSON。按上海时间的创建区间 `[start,end)` 取数，通常限近 30 天，1970 年起点表示全部留存。弹幕的 `playbackMs` 是另一个坐标，越界置空。[时间契约](../../EchoVideo/agent/src/main/java/com/tianmu/agent/core/DanmakuTypes.java#L9-L22) [事务](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/BusinessFeedbackSnapshot.java#L24-L38) [传输](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/FeedbackSnapshotController.java#L9-L22)

`C:7` 与 `D:7` 分属评论和弹幕。父链可以补读区间外同视频评论，仅作上下文。缺失标记、循环报错，深度上限 64。无点赞表时点赞数为 null，有表且无记录才是 0。流限 2 万条、64 MiB、单行 256 KiB。末尾唯一 `receipt` 带截止时间和分项计数，Agent 核对来源、时间、重复 ID 和计数后才发布分区清单，按 job 保留对象。[父链](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/BusinessFeedbackSnapshot.java#L88-L110) [解析](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/business/BusinessAdapters.java#L57-L94) [清单](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/SharedFeedbackSnapshot.java#L60-L101)

### 2. 材料大小何时改变执行路径

看 [FeedbackPreparationService.advance](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackPreparationService.java#L294-L357)。普通报告保留所有输入，没接向量库时只精确分组。接入后查 32 个近邻，与快照版本取交集，按相似度、作者身份、评论上下文或弹幕时间差重排。[分来源聚合](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackClusters.java#L19-L69)

压缩路径先做 NFKC 和空白归一化，剔除作者、空白、纯提及、纯表情、低信息和过短文本，保留排除原因。每日数量和播放分布在剔除前累积。[过滤](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackTextQuality.java#L10-L33) [统计](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackCompression.java#L119-L130)

**只有重排协议会尝试直读。** 默认开启分层，先跳过楼内回复，按来源、正文、上下文、作者标识和 15 秒播放桶精确去重。估算值为 4096 加每组证据序列化的 UTF-8 字节数及每组 48 字节开销。默认不超过 32768 字节就走 `DIRECT_LLM`，跳过本次向量与重排调用。后续补充的回复和关注点不在此估算内。[阈值](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackTieredProperties.java#L6-L14) [直读判断](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackCompression.java#L137-L181)

### 3. 大材料如何留下代表

看 [FeedbackCompression.screen](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackCompression.java#L286-L333)。重排路径最多入选 `min(2000, 向量字节预算 // (12 × 维度))` 个表达。超限按高互动评论、重复与分时弹幕、零赞长评、时间补齐依次选取，前三路目标约 40%、30%、20%，空位顺延。普通五桶路径超过内存额度会报错。[上限](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackCompression.java#L13-L17) [分支](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackCompression.java#L197-L218)

按版本取缓存向量，缺失才补算。任务内可做均值中心化，样本太少或方差过低回退原始余弦。以有邻居支持的候选为中心反复分配、复核，默认最多 5 桶，支持不足的留在未归类。[编码](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackCompression.java#L473-L496) [变换](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackVectorTransform.java#L13-L31) [分桶](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FiveBucketClustering.java#L26-L65)

未启用重排时，先让每桶出现的每种来源各占一个位置，按桶大小和剩余字节预算补充候选，默认每桶最多 8 条。[五桶选择](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackCompression.java#L408-L436)

重排每桶除中心外最多 20 个候选，优先保留中心和至多 2 个高赞候选，每桶总计最多 5 条。计划冻结后共享 5 秒期限，每波并行两桶。失败可沿原序选取并标记降级。部分未归类长评可独立入选。关注点按关键词额外召回最多 14 条，核实祖先后每组再附最多 5 条按赞排序、按文本去重的回复。[候选](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackCompression.java#L383-L405) [配额](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackReranker.java#L9-L35) [计划与独立组](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackRerankPreparation.java#L35-L86) [执行](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackRerankPreparation.java#L95-L162) [关注点](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackFocusRecall.java#L70-L109) [回复](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackDiscussionMaterials.java#L44-L72)

### 4. 主题和引用由谁确认

读 [FeedbackRerankConfirmation.validate](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackRerankConfirmation.java#L78-L133)。重排先确认后撰写。去重表达数或记录数不足 15 时最多 2 个主题，否则最多 5 个。一般主题至少需要两个表达，直读或独立材料允许单条。代表 ID 须为主题成员，限 1～3 个。重复标题、证据集互相包含等会被筛掉，非空提案全部被拒时要求纠正。确认帧须同时命中采样时刻与视频事件。[样本与视频帧](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackRerankConfirmation.java#L24-L43)

撰写阶段逐一对应已确认主题，沿用标题、数量和引用。回复草稿必须能在本主题正文或回复中找到带提问、建议等信号的引句。互动刷屏单独处理，去掉建议和回复。普通分批路径要求每个输入恰好分配一次，五桶分类还禁止跨桶合并或拆桶，之后可按模型能力做代表复核。[写作校验](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackReportWriting.java#L31-L76) [引句](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackReportWriting.java#L91-L97) [分配](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackPlanner.java#L259-L297) [归并](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackAnalysisService.java#L529-L568)

### 5. 分析完成后如何判断可以交付

读 [FeedbackOperationCoordinator.deliver](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/FeedbackOperationCoordinator.java#L88-L127)。有效数为零返回 `NO_FEEDBACK`，区分无记录、全是作者、全为无实质内容三类，不附链接。1～9 条允许简报。至少 10 条有效反馈却没有主题时返回 `REPORT_NO_TOPICS`。纯反馈任务可在调用视觉前筛空。[空回执](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackChatSummary.java#L45-L71) [筛空条件](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/FeedbackMaterialEvidence.java#L26-L39) [视觉前检查](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/ToolDispatcher.java#L163-L175)

HTML 上限 256 KiB，原文池可压缩、抽样，必要时缩小配图，仍超限报 `ARTIFACT_TOO_LARGE`。代表报告额外保存 `feedback-report-json-v1`，含主题、关键词、统计、播放趋势及可用的视频证据。创作者访问 `/api/agent/runs/{runId}/reports/{artifactId}/json` 时重新授权并从共享快照补回完整原文池。交付还须核对 URL、产物 ID 与证据 ID。[页面](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackReportHtml.java#L55-L81) [检索池](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackReportSearch.java#L68-L102) [结构化报告](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackReportJson.java#L140-L156) [原文回填](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackPreparationService.java#L84-L122) [下载](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/ReportController.java#L17-L35) [回执核验](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/FeedbackReportAuthority.java#L40-L58)

## ④ 运行取舍、故障与 Python 复现

### Java 现有边界

- 默认开关 `auto` **按配置项解析**。Embedding 需要端点、令牌文件和修订号。Milvus 需要端点、令牌文件、集合和正维度。二者齐备才自动开压缩，维度须一致。再配重排端点和密钥才自动开重排。任务默认上限为 1 小时、2000 次模型调用、1600 万 token，同时受运行截止时间约束。模型单次默认 30 秒，DeepSeek 配置覆盖为 120 秒。[自动开关](../../EchoVideo/agent/src/main/java/com/tianmu/agent/config/FeatureDefaults.java#L32-L55) [维度与修订](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackCompression.java#L107-L117) [默认值](../../EchoVideo/agent/src/main/resources/application.yml#L56-L121) [覆盖](../../EchoVideo/agent/src/main/resources/application-deepseek.yml#L1-L4) [作业准入](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackAnalysisService.java#L63-L85)
- 启用**后台预热**后，Canal 消费者在确认前按视频记录评论、弹幕和视频变更。业务端 `feedback.vector-work.enabled` 与 Agent 端 `agent.feedback.warm.enabled` 配合，使用独立服务令牌，经 `claim → snapshot → complete` 每批处理 16 条。租约 20 分钟，完成时只推进领取的代次，新变更仍待处理。向量按租户、用户、视频、来源、嵌入版本、原文 ID 和内容版本隔离。[变更](../../EchoVideo/src/main/java/com/orangecode/tianmu/client/CanalClient.java#L224-L231) [代次](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/FeedbackVectorWork.java#L18-L36) [接口](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/FeedbackVectorWorkController.java#L14-L32) [预热](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackWarmWorker.java#L18-L62) [索引](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackVectorIndex.java#L11-L40)
- **准备阶段**默认有两个工作线程、4 个排队位置和 600 秒租约。MySQL 每次领取递增 `fence`，最多领取 3 次，旧租约不可提交。部分向量、业务与存储故障释放后重试。凭据过期进入 `WAITING_AUTH`，仅匹配等待中操作的运行可以续权。取消和权限撤销均不能视作成功。模型或策略变化拒绝续算。[配额](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackRuntimeProperties.java#L8-L26) [租约](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MysqlFeedbackPreparationStore.java#L41-L59) [异常](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackPreparationService.java#L359-L375) [续权](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/FeedbackOperationController.java#L16-L26) [取消与版本](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackAnalysisService.java#L118-L135)
- **已验收提案**默认复用 10 分钟，键包含归属、模型、策略、来源、关注点和材料。重排确认遇强制重算、纠正或重排降级时绕过此缓存，命中仍需校验。仅视觉不可用或超时且本轮同视频有对应宿主回执时，代表报告允许降为仅反馈并注明原因。主题确认服务报错不能冒充空反馈。[复用键](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackResultCache.java#L55-L75) [确认](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackAnalysisService.java#L403-L445) [视觉回执](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/FeedbackVisionFallback.java#L18-L36) [终态核验](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/AnalysisExecutionPolicy.java#L70-L99)

异步工具先回 `PENDING` 和 `operation_id`。材料在 run 仍为 `RUNNING` 时可以预先计算，仅在 `WAITING_OPERATION` 对上本轮调用后回填。模型批次默认最多尝试 3 次，重排报告上限取 2 与配置值中的较小者，具体错误还要看能否重试。[准备与交付](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/FeedbackPreparationCoordinator.java#L27-L62) [分析调度](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/FeedbackOperationCoordinator.java#L31-L68) [尝试上限](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackAnalysisService.java#L572-L581)

### 建议的 LangGraph 子图与模块

第一版继续调用 Java 业务桥。把模型调用封装成可替换端口，先用固定返回值对照协议，随后接真实模型。下表为拟建模块。

| 模块 | 节点与状态写入 |
|---|---|
| `feedback/graph.py` | `authorize → freeze → route`。状态保存 run、job、冻结请求、协议版本、截止时间和对象引用。快捷问答和热评先保存完整原文，分别进入选组分析和按赞读取。报告进入共享导出。 |
| `snapshot.py`、`stores.py` | `export → verify_receipt → commit_manifest`。异步逐行读，按来源分块。复用 `Unit`、`Counts`、`Blob(key,bytes,sha256)`。先登记对象归属再写入，读取校验长度与摘要。[对象契约](../../EchoVideo/agent/src/main/java/com/tianmu/agent/core/FeedbackAnalysis.java#L24-L79) [读写](../../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackObjects.java#L23-L47) |
| `materials.py`、`vectors.py` | 只向选中来源分发 `prepare_source`，按来源合并返回引用。核对清单一致后选择 `full_batches`、`five_buckets`、`direct` 或 `rank`。保存排除原因、未分组 ID、成员、代表和降级标志。预热独立于请求图。 |
| `topics.py`、`reading.py` | 普通批次 `classify → validate → reduce`，重排 `confirm → validate → write → validate`。按协议选择校验器。分页读取、字面搜索、历史交付各自核验凭据，记录成功阅读区间。 |
| `reports.py`、`worker.py` | `reconcile → render → persist → verify_receipt → resume_operation`。写报告前和领取结果时均复查授权。图检查点只存引用，MySQL 决定哪个工作结果被采纳。 |

沿用 [作业、分批和计费唯一键](../../EchoVideo/agent/src/main/resources/db/migration/V8__feedback_analysis_jobs.sql#L6-L57)、[准备步骤](../../EchoVideo/agent/src/main/resources/db/migration/V12__feedback_preparation.sql#L1-L10) 和 [重排占位](../../EchoVideo/agent/src/main/resources/db/migration/V28__feedback_rerank_slots.sql#L1-L7)。同一 run 最多一个 job，分批按 `(job,level,ordinal)` 去重。建议把「写请求」「等待」「接收」拆成独立节点，等待节点只执行 `interrupt`。恢复时查已接受结果，匹配 operation 后再唤醒。若重排请求已占位却未落结果，按原策略降级，避免直接重发付费请求。检查点不能保证外部调用只发生一次。

### 纸面验收样例

| 给定输入或故障 | 预期可观察结果 |
|---|---|
| 仅评论，三条热评只读偏移 0 和 2 | 阅读缺口阻止交付，补读 1 后才满足覆盖条件 |
| 同视频 `C:7` 与 `D:7` 各一次，随后再传 `C:7` | 前两条可共存，重复 ID 阻止发布清单 |
| 重排直读估算为 32768 和 32769 字节 | 前者直读，后者进入向量路径。关闭重排后两者均不走直读 |
| 主题引用未知 ID 或回复引文无出处 | 剔除非法主题，非空提案全失效则纠正。无依据草稿置空 |
| 有效量分别为 0、9、10，均无主题 | 空回执、简报、无主题失败 |
| 工作者 A 过期，B 重新领取，A 晚到 | A 的提交影响行数为零，B 的结果须再次通过授权与租约检查 |

## ⑤ 自测

1. 为什么两个来源都在同一次运行中，还要比对同一份清单？
2. 若一条反馈同时支持两个主题，报告中的确认数、主题数和桶内数如何核对？
3. 重排接口已扣费，进程在写结果前退出。哪些记录能阻止再次调用，哪些代价仍无法消除？
4. 创作者能在结构化报告中查看完整原文，为什么模型有时只能看到代表材料？请沿两条读取路径说明。

建议先亲眼读第 2、4、5 处，用一条带回复的高赞评论复述从入选到交付的过程。

[返回总方案](README.md)
