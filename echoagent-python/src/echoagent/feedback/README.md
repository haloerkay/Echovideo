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
| 证据回读 | “在刚才的报告里搜索‘字幕’”在历史快照正文做字面检索。“C:1 原文”按来源和原文编号取回原话。 |

| 方法与路径，省略 `/api/agent/runs/{runId}` | 用途 |
|---|---|
| `GET /analysis` | 获取阶段、截止时间、工作量和主题模型用量。未返回供应商用量时按预算预留估算。 |
| `POST /analysis/resume` | 在 `WAITING_OPERATION` 与 `WAITING_AUTH` 同时成立、操作编号匹配且未过期时，使用新授权继续。已有持久化结果时复用，费用结果不明时禁止重发。 |
| `GET /reports/{artifactId}` | 鉴权后返回无脚本 HTML，包含 CSP、no-store、nosniff。亦可读取视频模块生成的 HTML。 |
| `GET /reports/{artifactId}/json` | 核对报告、任务和证据关系后回填原文池。仅反馈报告支持此格式。 |

## 模型和数据流

未配置对话模型时，使用明确标识的关键词规则。设置根服务的 `ECHO_MODEL_URL`、`ECHO_MODEL_NAME`、`ECHO_MODEL_TOKEN` 后，提交的反馈分析可将用户留言发给该模型。小材料按来源、归一化正文、父评论上下文和 15 秒播放桶合并。直读预算为 32,768 字节，计入 4,096 字节固定开销、每组序列化长度及 48 字节额外开销。超出预算且未配置向量服务时，按规则归类并标记 `DIRECT_BUDGET_EXCEEDED`。

### 可选的大材料提供方

仅在主题模型已启用、材料超出直读预算且设置完整时调用。下表中的 URL 是完整端点。生产地址仅接受 HTTPS，本机 localhost 或 127.0.0.1 可用 HTTP。不会跟随重定向。密钥由运行环境提供，禁止提交仓库。配置前需确认所选服务可以处理观众留言。向量、重排只接收正文前 300 个字符，主题模型可见原文编号、内容与统计字段，直读路径亦含父评论。不会把登录令牌或原始用户编号作为输入字段。

| 环境变量 | 含义 |
|---|---|
| `ECHO_FEEDBACK_EMBEDDING_URL` | OpenAI 兼容的 `/embeddings` 接口。 |
| `ECHO_FEEDBACK_EMBEDDING_MODEL`、`ECHO_FEEDBACK_EMBEDDING_API_KEY` | 向量模型与独立提供方密钥。 |
| `ECHO_FEEDBACK_EMBEDDING_REVISION`、`ECHO_FEEDBACK_EMBEDDING_DIMENSIONS` | 修订号和该模型支持的维度，须在 1 至 4096 之间。 |
| `ECHO_FEEDBACK_RERANK_URL`、`ECHO_FEEDBACK_RERANK_MODEL`、`ECHO_FEEDBACK_RERANK_API_KEY` | 可选重排，使用 `/rerank` 的 `query`、`documents`、`top_n` 请求和 `results[].index`、`relevance_score` 回包。 |

本版先筛选至多 100 组，按每批 20 组编码。归一化向量后按余弦相似度 0.90 贪心分入最多五组，中心取实际表达。每组保留中心与最多两条高赞候选，按可选重排顺序补至最多五条。重排最多并行两组，共享五秒时限。报告 `method.selection` 记录选材量、调用数、修订和降级标志。重排异常沿用原序，向量异常退回关键词。主题提案只能引用已交给模型的原文组，宿主根据组成员生成计数和引文。语义准确性仍需人工复核。

## 验证与保留差异

测试在项目目录执行 `python -m pytest -q tests/test_feedback*.py`。测试使用本地 SQLite 和 HTTPX 的 MockTransport，没有请求外部模型或网站，也没有验证生产 MySQL 与线上时延。

- 迁移基线是 EchoFrame `a9fefd4` 的 `BusinessFeedbackSnapshot.write()`、`BusinessDanmakuAnalysis.validateRange()`、`FeedbackOperationController` 和 `ReportController`。本版与 Java 接口保持同样的入口和关键字段，尚未做双环境逐字段对照。默认七天、关键词分类、100 组筛选和贪心分组是本版选择。
- 仅使用单写进程。导出上限为两万条、64 MiB 和每行 256 KiB。解析按行限制缓冲，完整记录先在进程中核验，再按来源分块存入独立 SQL 文档表。读取时复核对象归属、长度、摘要和计数。尚无外部对象存储、跨工作进程租约接管或线上吞吐验证。
- 主题归纳是单次结构化请求。暂未接入 Java 的分层归并、多轮代表复核、Milvus、Canal 后台预热、向量复用和旧报告导入。只对已交付的新快照提供检索。向量、重排和视觉模型用量未纳入主题模型账单。视频采样概览和反馈证据分别展示，暂不生成帧级因果结论。
