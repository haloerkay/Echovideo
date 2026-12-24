# 03　视频理解、转写引用与全片笔记

## 1　同一条视频，四种不同承诺

用户停在 75 秒问“刚才老师讲了什么”，只应使用符合播放范围的材料。假如一句话标在第 70 秒，生成它的音频却覆盖 60～90 秒，转写模型可能已经听到了后面的解释。只截掉文字尾巴仍有剧透风险。[依赖校验](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/content/ContentBoundary.java#L42-L71)会沿引用追到原始切片。

原项目另有三个独立入口。[索引](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/index/VideoIndex.java#L6-L15)按段展示摘要、转写与采样点，[转写查询](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/content/TranscriptRetrievalService.java#L11-L30)返回已发布的片段、引用和缺口，[全片笔记](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/notes/NotesDocument.java#L8-L38)在用户明确提交后产出带出处的结构化文档。即使某一项已经就绪，另外两项也未必有数据。

## 2　按凭据和结果分流

下图表示 `EchoVideo@a9fefd4` 的调用关系。虚线表示独立准备转写所需的显式调度，当前主程序未见自动装配。下文的索引、转写和笔记接口共用前缀 `/api/agent/videos/{videoId}`，内部业务桥共用 `/internal/agent`。

```mermaid
flowchart TD
  Q[聊天任务] --> V[抽帧分析或读屏]
  I[创建分段索引] --> V
  V -->|用户凭据| B[业务桥查可读范围与媒体版本]
  B --> M[MinIO 与 FFmpeg]
  M --> F[视觉分析与可选音频转写]
  F --> E[聊天证据或用户索引块]
  Q -->|启用字幕问答且任务匹配| T[查询转写与复核引用]
  T -->|用户凭据| A[当前公开资产与撤权代次]
  T --> R[已发布转写与文件摘要]
  P[单独准备转写] -.-> W[授权后台任务]
  W --> R
  N[创建全片笔记] --> A
  N --> H[笔记分段与汇总任务]
  W --> G[服务令牌与限期授权]
  H --> G
  G --> M
  H --> D[质量审核与文档发布]
```

## 3　沿五个入口读原实现

### ① 业务桥如何决定能看什么

[business 配置](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/business/BusinessAdapters.java#L24-L37)下，[业务适配器](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/business/BusinessAdapters.java#L283-L325)用用户凭据访问 [video-source、video-content-media、video-content-frame](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/VideoContentBridgeController.java#L6-L26)。业务端按库中引用解析未删除的公开视频或本人作品，只支持指定桶里的合规对象名，最长一小时、最大 64 MiB。`sourceVersion` 由对象名、ETag、字节数、毫秒时长计算。下载后再核版本，抽取并发上限为 2。[对象约束与版本](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/BusinessVideoContent.java#L30-L56) · [下载与释放](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/BusinessVideoContent.java#L115-L141)

[content-identity](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/ContentReadBridgeController.java#L8-L18)要求 `agent.bridge.enabled` 和 `agent.content-reading.enabled` 同时开启，只认当前公开资产。资产键为租户、视频、版本、授权域和 `revocationEpoch`。读源前后都要核对代次。下架再上架即使文件相同，旧转写也不能直接沿用。[身份读取](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/BusinessContentIdentityReader.java#L16-L24) · [业务库触发器与安装标记](../../EchoVideo/deploy/site/migrations/20261115_content_processing_authority.sql#L24-L44)

后台需打开 [agent.content-processing.enabled](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/ContentProcessingController.java#L9-L22)，用 `X-Content-Processing-Token` 调用 [content-processing 的 grants、check、media 和撤销接口](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/ContentProcessingController.java#L24-L57)。[笔记授权](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/NotesProcessingController.java#L13-L41)另需启用 `agent.content-processing.notes-enabled`，从服务端任务取用户身份，查主库账号和资产。授权记录绑定[笔记所有人及用途](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/BusinessContentAuthority.java#L34-L47)，取媒体前后都查有效期、撤销、公开状态和版本。[授权校验](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/BusinessContentAuthority.java#L80-L117) · [所有人表](../../EchoVideo/deploy/site/migrations/20261117_notes_grant_owners.sql#L1-L9)

### ② 从“刚才”到画面证据

[AI 规划器](../../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/AiFirstTaskPlanner.java#L429-L456)优先采用原话中的明确区间。问当前片段且没有其他边界时，向前取 30 秒，缺匹配页面或播放点则澄清。显式视频区间最多 120 秒。需要区分两种来源。

- [TaskMeaning](../../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/TaskMeaning.java#L133-L149) 会标记 `current_playback_default`，初始 30 秒，允许最多回看 90 秒。[CurrentVideoWindow](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/CurrentVideoWindow.java#L14-L27) 依赖这两个来源标记。[AI 规划器组装分支](../../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/AiFirstTaskPlanner.java#L186-L210)直接填写区间，未写这两个标记。不能仅按区间长度授予扩展范围。
- 命中初始窗口、未指定读屏或强制刷新，并打开[默认关闭的复用开关](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/VideoReusePolicy.java#L4-L7)后，才尝试复用先前完整片段并补尾，衔接处最多重叠一秒。保留各自证据，避免把重复语句计作两件事。[工具分支](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/AnalyzeVideoContentTool.java#L35-L76) · [复用及复核](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/VideoAnalysisService.java#L227-L250)

[analyze_video_content](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/VideoAnalysisService.java#L77-L127) 在鉴权和读取当前版本之后查缓存。省略两端表示全片抽样。按**视频总时长**分档，≤90 秒、≤240 秒、更长默认最多抽 6、8、12 帧，短片段再按秒数限制，取各小段中点。超过 120 秒的整片只给画面，短片可附 16 kHz 单声道 WAV。[采样分档](../../EchoVideo/agent/src/main/java/com/tianmu/agent/core/VideoContent.java#L10-L27) · [默认参数](../../EchoVideo/agent/src/main/resources/application.yml#L48-L55) · [业务端采样](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/BusinessVideoContent.java#L82-L110)

[视频属性默认值](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/VideoModelProperties.java#L15-L48)关闭视觉，支持兼容接口及 MiniMax。[deepseek 配置](../../EchoVideo/agent/src/main/resources/application-deepseek.yml#L4-L10)默认打开，但仍需可用的多模态模型和密钥，转写模型名默认空。可单独启用[百炼 ASR](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/content/BailianAsrConfiguration.java#L9-L17)。[默认串行路径](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/VideoUnderstandingPolicy.java#L6-L13)在有音频和转写模型时先转写再看图。[可选并行模式](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/VideoUnderstanding.java#L31-L64)一次占两个工作槽，视觉输入不依赖转写，适配器真正退出才释放容量。[模型输入与证据生成](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/VideoAnalysisService.java#L258-L286)

程序将摘要、观察、采样点、转写及精度封装为 `video-content-v1`。[观察时间必须来自采样清单](../../EchoVideo/agent/src/main/java/com/tianmu/agent/core/VideoContent.java#L68-L90)。仅在观察数量吻合、首项落在片头至首帧之间、其余时间逐项吻合时，才将首项修回首帧时间。[首帧纠偏](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/VideoFactsValidator.java#L34-L69)

只读屏幕文字要求纯视频、有区间且不出报告。跳过音频转写，按实采时间过滤标题、警告、状态、字幕，排序去重，无可辨内容时明确告知。[文字校验](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/ScreenTextEvidence.java#L30-L64) · [直接答复](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/AnalyzeVideoContentTool.java#L77-L96) 报告还可用缩略图和指定时点帧，按弹幕主题选图并生成图注，图片失败可降级。[配图](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/VideoAnalysisService.java#L129-L173) · [选图和图注](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/VideoAnalysisService.java#L174-L219)

### ③ 分段索引的生命周期

[GET、POST、DELETE /index](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/VideoIndexController.java#L9-L20) 分别查、建、取消。未建返回 `NOT_INDEXED`。同一租户、用户、视频复用活动或 READY 任务。默认按 120 秒顺序切段，两个工作线程、队列容量 16、每用户在本进程最多两个活动索引。单任务上限为 30 分钟、120 次模型调用和 25 万 token。每段写入摘要、转写、覆盖类型和帧时刻，结束复核版本才置 READY。[预算](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/VideoRuntimeProperties.java#L7-L21) · [执行与取消](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/index/VideoIndexService.java#L52-L106)

[查询](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/index/VideoIndexService.java#L29-L50)时如果已通过 scope 检查，但实时源接口返回 FORBIDDEN 或 VIDEO_NOT_FOUND，清空分块、标记 REVOKED 并抛错。版本或时长变化则标记 STALE。超过截止时间或心跳过旧则 FAILED，错误为 `INDEX_INTERRUPTED`，后续 POST 重建。[MySQL 版本比较](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/index/MysqlVideoIndexStore.java#L16-L34)用文档摘要防止旧任务改写新结果。

### ④ 转写生产、检索与聊天交付

**按范围生产转写**　[TranscriptPreparation.admit](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/content/TranscriptPreparation.java#L10-L40) 只收结束点不晚于传入观看锚点、时长最多 30 秒的片段，[绑定请求 ID、读者、观看锚点和工作单元](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/content/ContentRequestBinding.java#L30-L44)，截止时间不得晚于授权到期。[工作线程](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/content/ContentTranscriptionWorker.java#L35-L84)按阶段版本领取，续租、校验 WAV、调用转写、存文件、登记回执，再提交。已有暂存回执时先验文件，可跳过模型。[部署说明](../../EchoVideo/deploy/site/README.md#L170-L182)也明确，开读取开关不会启动生产器。

**只读查询**　需启用 `agent.video.transcript-query.enabled`，配好固定阶段版本、共享结果目录、MySQL 和业务读取权限。[装配](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/content/TranscriptQueryConfiguration.java#L11-L19) · [接口](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/TranscriptQueryController.java#L13-L43) 先 GET `/transcript/identity`，再 POST `/transcript/query`。请求带版本，CURRENT 给锚点，默认检索前 60 秒，允许依赖从片头到锚点。INTERVAL 给显式起止，最长 300 秒，整个依赖必须在区间内。[默认限制](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/content/TranscriptQueryProperties.java#L6-L18) · [范围校验](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/content/TranscriptRetrievalService.java#L108-L141)

只读[同资产、同阶段版本的成功任务](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/content/MysqlContentWorkStore.java#L70-L75)，[验文件摘要](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/content/FileContentTranscriptStore.java#L50-L73)后按匹配度筛选、去重、按时间返回。结果附已处理范围、缺口与限制，区分 READY、PARTIAL、NOT_READY、NO_TEXT、LIMITED。POST `/transcript/citation` 要带原上下文和 `ts:任务UUID:片段序号:结果摘要`，重新核对范围和身份。[结果及引用](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/content/TranscriptRetrievalService.java#L44-L106)

**接入聊天**　另启 `agent.video.transcript-chat.enabled` 后，[组装器](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/TaskAssembler.java#L78-L85)可将有边界的非报告视频任务改为 `video.transcript`，要求播放器版本一致。[绑定条件](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/TranscriptChatService.java#L52-L84)按 `current_playback_default` 区分 CURRENT 和 INTERVAL，没有单独排除读屏。复现时应覆盖二者同时开启的组合。工具 [read_video_transcript](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/ReadVideoTranscriptTool.java#L15-L21) 从任务取冻结的范围，允许模型补充检索词。[完成策略](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/TranscriptCompletionOwner.java#L13-L30)只接受最近一次有效转写工具证据，没文字时由程序说明缺口。[交付前](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/TranscriptChatService.java#L108-L132)逐条重读引用，比对文本、起止和精度。两类视频答复都[禁止提前流出正文](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/VideoAnswerBoundary.java#L12-L27)，[交付层](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/DeliveryService.java#L115-L126)还会拦截暴露内部字段的答案。

### ⑤ 全片笔记如何从提交走到发布

[GET /notes](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/VideoNotesController.java#L35-L64) 查本版，未启动返回 NOT_STARTED。POST 带 `sourceVersion` 和 `Idempotency-Key`，返回 202。用 GET `/notes/{jobId}` 轮询，GET `/notes/{jobId}/document` 读文档，POST `/notes/{jobId}/retry` 申请续做。同一用户、资产和策略共用根任务，同键换请求触发冲突。[创建事务](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/notes/MysqlNotesJobStore.java#L27-L42) · [根键](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/notes/MysqlNotesJobStore.java#L431-L435)

[显式启用 agent.video.notes.enabled](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/notes/NotesConfiguration.java#L20-L75) 后还要有处理令牌文件、素材目录、MySQL、对象存储和可用的语音、视觉、汇总模型。根任务有效期 12 小时，每 30 秒建转写和视觉两个单元，依赖向两端各延伸至多一秒。例如 75 秒视频有三个主区间和六个源任务，中段负责 30～60 秒，实际处理 29～61 秒。视觉每段最多送四帧。缺失音轨会阻断音频单元，不能当成成功的空转写。[分段](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/notes/NotesJob.java#L49-L59) · [实际输入](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/notes/NotesSourceProcessor.java#L42-L79) · [轮询](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/notes/NotesWorkerScheduler.java#L26-L49)

[完整覆盖](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/notes/NotesCoverage.java#L51-L59)要求各主区间无缺口且两路处理都未失败，仍可能漏掉采样间的事件。[汇总](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/notes/NotesSynthesisWorker.java#L35-L57)先起草、检查，未过再修复、复检，必要时仲裁。段落、列表、表格、公式和代码块都需来源。音频引用保留完整依赖区间，视觉引用要覆盖实采帧。[文档约束](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/notes/NotesDocument.java#L39-L70) 发布核对根版本、代次、计划、素材回执、质量凭证，读取只放行 READY，读取前后再次校验。[发布与读取](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/notes/NotesPublicationService.java#L21-L52)

## 4　Python 复现顺序与故障验收

以下为建议。保留 Java 业务桥负责鉴权与媒体提取。先用录制的脱敏响应或合成数据对齐契约，最后单独验收模型效果。下表是拟验收场景，未运行项目、模型或测试。

| 模块与数据 | 实现取舍 | 复现时应观察到的结果 |
|---|---|---|
| `video/bridge.py`、`bounds.py` | 分开用户和服务客户端。冻结资产键、区间及来源，使用整数毫秒。保留[原转写精度](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/content/TimedTranscript.java#L40-L64) | 播至 75 秒若无其他范围，初始看 45～75 秒。跨到 90 秒的音频被拒。仅 CLIP 精度不得生成逐句时间 |
| `video/analysis.py`、`cache.py` | 按租户、用户、视频、版本、范围、模型和策略[合并同键请求](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/VideoAnalysisFlights.java#L15-L72)。用 `asyncio.shield` 避免等待者取消共享任务。读屏独立键，强刷绕开旧值及合并。[缓存](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/VideoContentCache.java#L46-L80)优先查库，库不可用才退到内存。保留期为零表示库中无时间过期 | 换问题可复用通用事实，换用户、版本或读屏模式不得串用。同一视频抽样过程中换源则拒绝交付 |
| `video/index.py` | 按用户和视频存索引文档，写入比较任务 ID 和旧摘要，保留有界队列 | 取消后迟到的结果不得恢复 READY。重启后心跳超时，读取报告中断，重新创建走新任务 |
| `video/transcripts.py`、`workers/content.py` | 读写进程分开。沿用[工作表](../../EchoVideo/agent/src/main/resources/db/migration/V29__video_content_work.sql#L1-L20)及[请求绑定](../../EchoVideo/agent/src/main/resources/db/migration/V31__content_request_binding.sql#L1-L5)。在[准入、领取、派发、提交](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/content/ContentWorkService.java#L21-L65)复查授权。用[租约持有人和递增序号](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/content/MysqlContentWorkStore.java#L80-L109)限制写入 | 查询缺口时模型调用数为零。回执已暂存后崩溃，接手者验摘要再提交。若模型已返回而回执未存，仍可能重复调用 |
| `video/notes.py`、`workers/notes.py` | 保留根任务、依赖、[调用账本](../../EchoVideo/agent/src/main/resources/db/migration/V32__video_notes_foundation.sql#L1-L25)、[阶段检查点](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/notes/NotesSynthesisWorker.java#L60-L76)与[发布记录](../../EchoVideo/agent/src/main/resources/db/migration/V35__notes_document_publication.sql#L1-L9)。外部授权放在短事务外，[入队和绑定同事务](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/notes/NotesCoordinator.java#L70-L88) | 模型调用发出后失联，确认租约失效才把 [DISPATCHING 改为 UNKNOWN](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/notes/MysqlNotesJobStore.java#L360-L375)，保留预算。质量未通过不可下载 |

笔记重试尤其容易做错。原 [retry](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/notes/NotesRetryService.java#L18-L39) 要求根任务为 PARTIAL，只有一个失败依赖，且失败原因为调用结果未知或质量不合格。两种原因分别要求已有尝试少于 3 次或 4 次，重试前重新签发授权。对未知调用，[事务](../../EchoVideo/agent/src/main/java/com/tianmu/agent/video/notes/MysqlNotesJobStore.java#L224-L243)将旧预留金额计入已用预算，记作 `UNKNOWN_CHARGED` 并重新入队。这是内部保守记账，无法证明供应商实际扣费。建议单独模拟同一请求重复点击和新旧工作线程同时提交。

## 5　读完源码再自测

1. 同样是 45～75 秒，哪个字段决定能否继续向前取材？切换字幕问答后检索边界如何变化？
2. 视频下架再上架，为什么内容版本没变也要拒绝旧引用？哪个表负责识别？
3. 分段索引、独立转写和笔记汇总分别在模型调用后宕机，哪些能从回执恢复？
4. 两个请求用不同幂等键提交同一版笔记，怎样防止重复调模型？哪一步仍然不能证明只计费一次？

[返回总方案](README.md)
