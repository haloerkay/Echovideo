# 观众反馈模块

通过 `POST /api/agent/runs` 提交任务。默认演示模式的创作者令牌是 `demo`，示例视频为 `1001`。业务模式仅使用 Java 网站当前授权的数据。首次读取、写入和交付前都需验证视频作者权限。演示数据只用于检查流程，不能用于验证真实业务指标或模型质量。

## 试用

提交下面的请求体。终态 `SUCCEEDED` 的 `answer.evidenceIds` 可用于同一 run 的证据读回。后续提问需带原 `sessionId`。

```json
{"message":"请分析评论和弹幕，生成观众反馈报告","context":{"videoId":"1001"}}
```

| 需求 | 示例与行为 |
|---|---|
| 单来源报告 | “分析昨天的评论并生成报告”仅导出评论。默认取提交前七天，明确“全部”从上海时间 1970-01-01 零点起算，起点包含、终点排除。 |
| 跨来源报告 | “生成观众反馈报告”一次导出两个来源。页面展示引用与计数，JSON 可检索全部原文。 |
| 视频补充 | “结合视频画面生成观众反馈报告”同时附采样概览。视频模型不可用或超时会标注原因，仅展示留言。权限失败、源版本变化会中止交付。 |
| 快捷查询 | “前三条热评”按已知点赞降序返回，未知排末尾。“弹幕最密集的片段”用有效播放位置统计，并注明缺失条数。 |
| 证据回读 | “在刚才的报告里搜索‘字幕’”在历史快照正文做字面检索。“C:1 原文”按来源和原文编号取回原话。“T1 C:1 原文”还会检查主题成员。追加“偏移 10”翻页，原文按字符计，搜索按记录计。 |

| 方法与路径，省略 `/api/agent/runs/{runId}` | 用途 |
|---|---|
| `GET /analysis` | 获取阶段、截止时间、工作量和主题模型用量。未返回供应商用量时按预算预留估算。 |
| `POST /analysis/resume` | 在 `WAITING_OPERATION` 与 `WAITING_AUTH` 同时成立、操作编号匹配且未过期时，使用新授权继续。已有持久化结果时复用，费用结果不明时禁止重发。 |
| `GET /reports/{artifactId}` | 鉴权后返回无脚本 HTML，包含 CSP、no-store、nosniff。亦可读取视频模块生成的 HTML。 |
| `GET /reports/{artifactId}/json` | 核对报告、任务和证据关系后回填原文池。仅反馈报告支持此格式。 |

### 复核留言与画面

[原文检索](reading.py)只匹配字面文本，长留言的命中片段保留前后各 60 个字符。新快照区分正文命中与仅父评论命中，回复数只统计此次快照里的父链。历史查询先校验原会话、报告、证据和视频权限，只检索正文。直接父评论的引文限于同一快照中能按 ID 找到的原文。

- “在刚才的报告中搜索‘字幕’，点赞前 3 条”按赞数从高到低选择赞数已知的评论，同赞数按原文编号的字典序排列。最多十条。
- “在刚才的报告中搜索‘字幕’，24 赞”限定精确赞数。若关键词未命中且恰好只有一条该赞数的评论，会明确标注仅赞数吻合。两种过滤互斥。
- [画面关联](pictures.py)使用视频模块授权回执中的采样缩略图，最多补取四个来自代表弹幕的去重播放位置。缺少精确帧时，最多向前或向后找三秒内的采样帧。另可展示三张弹幕密集时间段的采样帧。图片只供复核时间邻近关系，不能据此判断弹幕意图。取不到有效 JPEG 时省略，源版本变化或权限失效中止交付。HTML 使用本地内嵌图片，不放开远程图源。

## 模型和数据流

未配置对话模型时，使用明确标识的关键词规则。设置根服务的 `ECHO_MODEL_URL`、`ECHO_MODEL_NAME`、`ECHO_MODEL_TOKEN` 后，提交的反馈分析可将用户留言发给该模型。小材料按来源、归一化正文、父评论上下文和 15 秒播放桶合并。直读预算为 32,768 字节，计入 4,096 字节固定开销、每组序列化长度及 48 字节额外开销。超出预算且未配置向量服务时，按规则归类并标记 `DIRECT_BUDGET_EXCEEDED`。

### 可选的大材料提供方

交互分析仅在主题模型已启用、材料超出直读预算且设置完整时调用。独立的后台预热需另行启用。下表中的 URL 是完整端点。生产地址仅接受 HTTPS，本机 localhost 或 127.0.0.1 可用 HTTP。不会跟随重定向。密钥由运行环境提供，禁止提交仓库。配置前需确认所选服务可以处理观众留言。向量、重排只接收正文前 300 个字符，主题模型可见原文编号、内容与统计字段，直读路径亦含父评论。不会把登录令牌或原始用户编号作为输入字段。

| 环境变量 | 含义 |
|---|---|
| `ECHO_FEEDBACK_EMBEDDING_URL` | OpenAI 兼容的 `/embeddings` 接口。 |
| `ECHO_FEEDBACK_EMBEDDING_MODEL`、`ECHO_FEEDBACK_EMBEDDING_API_KEY` | 向量模型与独立提供方密钥。 |
| `ECHO_FEEDBACK_EMBEDDING_REVISION`、`ECHO_FEEDBACK_EMBEDDING_DIMENSIONS` | 修订号和该模型支持的维度，须在 1 至 4096 之间。 |
| `ECHO_FEEDBACK_RERANK_URL`、`ECHO_FEEDBACK_RERANK_MODEL`、`ECHO_FEEDBACK_RERANK_API_KEY` | 可选重排，使用 `/rerank` 的 `query`、`documents`、`top_n` 请求和 `results[].index`、`relevance_score` 回包。 |

默认筛选至多 100 组，按每批 16 组编码。归一化向量后按余弦相似度 0.90 贪心分入最多五组，中心取实际表达。每组保留中心与最多两条高赞候选，按可选重排顺序补至最多五条。重排最多并行两组，共享五秒时限。报告 `method.selection` 记录选材量、调用数、修订和降级标志。重排异常沿用原序，向量异常退回关键词。主题提案只能引用已交给模型的原文组，宿主根据组成员生成计数和引文。语义准确性仍需人工复核。

### 可选的多轮分析

`ECHO_FEEDBACK_ANALYSIS` 默认为 `single`，沿用一次归纳。配置 `review` 或 `batch` 后，已授权的留言可能多次传给所选模型。未配置模型时继续使用本地规则。

| 模式 | 选材、证据验证与失败处理 |
|---|---|
| `review` | 先按直读或向量选材，再确认主题与撰写。大材料可补选五条长评及十四条关注点匹配记录，例如“生成反馈报告，重点关注「字幕」”。核验楼内回复的根评论 ID 和正文，每组最多附五条不同回复，附加预算 8192 字节。 |
| `review` 的确认 | 少于 15 个表达时至多两个主题，否则五个。一般代表主题至少两组，直读和独立材料可单组。每个主题从成员中选择一至三个代表。过滤相同标题及互相包含的证据集。允许部分重叠，报告总数按原文 ID 去重。视频时刻须同时落在采样与事件集合，匹配本身不能证明因果。 |
| `review` 的撰写 | 每个确认主题只能写一次，宿主绑定标题、计数、代表。校验中文引号中的观察和建议引文。回复草稿需在主题正文或附带回复中匹配提问或建议原话。互动刷屏使用固定描述，隐藏建议和草稿。 |
| `batch` | 跳过向量和重排，每批至多 80 组、24000 字节估算额度，正文取前 600 字符和两层父评论摘录。快捷问答超过 320 组时按点赞、弹幕频次、播放位置、长度与时间抽样。报告覆盖全部有效表达组。每四个结果归并一层。分类与归并都校验每个输入 ID 恰好出现一次，宿主把子主题 ID 还原到原文。 |

[阶段调度](stages.py)在每次付费请求前持久化预留，回复验收后记录输入指纹、结果及用量。仅 `review` 与 `batch` 的结构或引用出错时允许一次纠正。合计仍受运行时 16 次和 64000 token 上限约束。无效确认、超预算或模型不可用会明确失败。已接受阶段在补权后重新校验，凭证不落库。模型版本或策略变更拒绝续算。付费结果不明时禁止重放，已经发出的请求取消后仍可能计费。

`ECHO_FEEDBACK_REUSE=1` 启用单进程内存复用，默认关闭。最多 128 项，十分钟有效，按人、视频、来源、模型、策略、关注点与阶段输入隔离，并发相同请求只由一个任务计算。命中仍需鉴权和验证。明确要求重算、重排降级或本阶段纠正时绕过复用。缓存到期在下次访问时清理，进程退出即丢失。

### 持久向量和授权预热

| 环境变量 | 说明 |
|---|---|
| `ECHO_FEEDBACK_VECTOR_STORE` | 默认 `off`。选 `sql` 使用宿主数据库的 `feedback_vectors`，跨重启需持久数据库。选 `milvus` 使用 REST v2 强一致 get 和 upsert。 |
| `ECHO_FEEDBACK_MILVUS_URL`、`ECHO_FEEDBACK_MILVUS_TOKEN`、`ECHO_FEEDBACK_MILVUS_COLLECTION`、`ECHO_FEEDBACK_MILVUS_DATABASE` | 仅 Milvus 模式。填写不带路径的 HTTPS 源站、独立 Bearer 凭据与现有集合，库名默认 `default`。本机可用 HTTP。集合需包含字符串主键 `id`、字符串 `scope_key`、`record_id`、`content_version` 和同维度 FloatVector `vector`。发送向量、原文编号和摘要，外部库不接收正文或网站凭证。 |
| `ECHO_FEEDBACK_SCREEN_LIMIT`、`ECHO_FEEDBACK_MAX_EMBEDDING_CALLS` | 报告候选上限 1～2000，默认 100。编码次数上限 1～125，默认 125。按每批 16 条及 32 MiB 向量估算额度进一步收紧。 |
| `ECHO_FEEDBACK_NEIGHBORS=1` | 默认关闭。大材料使用持久向量索引时生效。SQL 在已验证的当前候选向量中精确搜索，Milvus 通过 REST v2 的 search 发送种子向量与来源作用域摘要。 |
| `ECHO_FEEDBACK_VECTOR_PRUNE=1` | 默认关闭。登记本服务新写入的向量版本，下一次完整预热成功时按精确版本清退。Milvus 部署需额外允许 delete。 |
| `ECHO_FEEDBACK_WARM_ENABLED=1`、`ECHO_FEEDBACK_WARM_TOKEN` | 仅业务模式。需启用网站的 `feedback.vector-work.enabled`，配置独立的 32～256 字节服务令牌、嵌入服务与持久向量索引。开启后即便没有用户对话，也会把已领取视频的合格观众留言摘录发给嵌入服务。 |
| `ECHO_FEEDBACK_WARM_POLL_MS`、`ECHO_FEEDBACK_WARM_TIMEOUT`、`ECHO_FEEDBACK_WARM_MAX_CALLS` | 固定延迟毫秒数 1000～60000，默认 5000。单次处理秒数 30～600，默认 600。每个租约的嵌入次数 1～1500，默认 1500。 |

[预热工作进程](warm.py)通过网站 `/internal/agent/vector-work` 的 claim、snapshot、complete 执行。快照回执核验通过才开始编码。已删除视频直接完成，失败与取消尝试报告失败，失联由网站回收租约。只提交领取代次。预热与交互共用[索引](index.py)，同一用户、视频及版本的并发批次串行查缺，避免重复编码。版本键覆盖租户、用户、视频、来源、原文编号、归一化正文、上下文、作者、时间和模型版本。命中须逐条核验并与当前快照求交。SQL 记录来源，五字段 Milvus 命中标记 UNKNOWN。“强制刷新并生成反馈报告”跳过嵌入读取和模型阶段复用，依然保存本轮已验收的阶段与选择，补权时不会重放。

[近邻筛选](vectors.py)最多查询五个中心，共享五秒，单次最多返回 32 条。校验租户、用户、视频、来源和嵌入版本组成的作用域、原文编号、内容版本及主键，并与本轮候选求交。模型端评分和宿主复算的余弦值都须达到 0.90。评论须有相同父链，弹幕须有位置且相差至多 15 秒，不传递合并。异常时退回同样来源约束下的本地贪心分组，标记 `neighbor_degraded` 并跳过模型阶段缓存。权限拒绝和任务取消不会触发这个降级。

清退只覆盖已登记的当前用户、视频、模型修订和索引后端。同一记录新版本不会覆盖其他版本的登记。旧版本在通过回执校验的完整网站快照中消失后才清退。交互查询、导出失败、没有作者编号的删除租约均不会触发清退。远端删除与本地登记不在同一事务，重试仍按同一批精确 ID 执行。旧模型、未登记记录及已删除视频仍需部署方按保留期清理。

## 验证与保留差异

测试在项目目录执行 `python -m pytest -q tests/test_feedback*.py`。单元测试使用本地 SQLite 和 HTTPX 的 MockTransport。另在隔离 MySQL 8.4.2 上完成了[Java 网站快照跨语言复核](../../../scripts/bridgecheck/README.md)，共 24 份快照和 12 份日指标。未连接生产库或线上服务。

- 迁移基线是 EchoFrame `a9fefd4` 的 `BusinessFeedbackSnapshot.write()`、`BusinessDanmakuAnalysis.validateRange()`、`FeedbackOperationController` 和 `ReportController`。本版与 Java 接口保持同样的入口和关键字段，尚未做双环境逐字段对照。默认七天、关键词分类、100 组筛选和贪心分组是本版选择。
- 仅使用单写进程。导出上限为两万条、64 MiB 和每行 256 KiB。解析按行限制缓冲，完整记录先在进程中核验，再按来源分块存入独立 SQL 文档表。读取时复核对象归属、长度、摘要和计数。尚无外部对象存储、跨工作进程租约接管或线上吞吐验证。
- 新增 [阶段测试](../../../tests/test_feedback_v2_stages.py) 和 [向量测试](../../../tests/test_feedback_v2_vectors.py)。参照上游 FeedbackWarmWorker.poll、FeedbackVectorIndex.Reference、MilvusFeedbackVectorIndex.fetchEntries、FeedbackPlanner.validate、FeedbackRerankConfirmation.validate 与 FeedbackReportWriting.validate。HTTPX 模拟响应仅验证协议分支。尚未对接真实 Canal、Milvus、供应商或 Java 服务。
- 保留差异包括向量截断和独立版本键、贪心分桶、批次与运行预算、验证规则及缓存寿命管理。未实现跨进程提案共享、完整语义核验和帧级因果判断。向量、重排和视觉模型用量未纳入主题模型账单。

第三轮[回归测试](../../../tests/test_feedback_v3_retrieval.py)对照 FeedbackClusters.organize、MilvusFeedbackVectorIndex.search 和 delete、FeedbackAnalysisService.rankedHistoricalQuotes 及 FeedbackReportJson.withPictures。当前近邻用于代表材料筛选，保留五中心上限，与原版全量排序有差异。SQL 使用本地合成数据，Milvus、授权和图片边界均用模拟响应，未验证真实服务的性能、索引召回率或截图质量。
