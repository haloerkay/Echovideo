# EchoAgent Python 服务

**0.9.0** · [架构与交付检查](../docs/PHASE2.md) · [第九轮对照与复验命令](../docs/ROUND9.md) · [双端对照](../docs/DIALOGUE_EVAL.md)。新受理使用 `echovideo-python-v9`。旧数据升级前先核对执行策略和历史授权。

使用 FastAPI、LangGraph、HTTPX、SQLAlchemy。启动和试用见[仓库入口](../README.md)。服务默认采用单写进程和内存 SQL，适合本机对照。使用文件库可复现重启时的状态变化。

[第六轮迁移验收](../docs/ROUND6.md) · [中断实验](../docs/CRASHCHECK.md) · [发布与重试](../docs/PUBLISH.md) · [功能差距](../docs/PARITY.md) · [Trace Studio](../docs/TRACE.md) · [离线评测](../docs/EVALUATION.md) · [账号分流与回退](../docs/ROLLOUT.md)

## 配置

配置由进程环境变量提供。服务不自动加载 .env。不要将真实凭证写入代码、测试夹具、日志或 Git。

| 变量 | 默认与说明 |
|---|---|
| ECHO_MODE | 默认 demo。切换到 business 时必须同时提供 Java 网站地址 |
| ECHO_BRIDGE_URL | Java 网站的受信服务前缀。适配器自动补全 /internal/agent。使用真实业务时需要网站启用相应能力和有效用户令牌 |
| ECHO_DATABASE | 默认为内存 SQLite。文件示例 `sqlite+aiosqlite:///./echo.db`。MySQL 示例 `mysql+asyncmy://USER:PASSWORD@HOST:3306/echoagent_python?charset=utf8mb4`。使用独立数据库，不要指向网站或旧助手库 |
| ECHO_MODEL_URL、ECHO_MODEL_NAME、ECHO_MODEL_TOKEN | 三项同时设置，地址以服务前缀为准，例如 https://provider.example/v1。会向服务商发起 chat/completions 请求。可能产生费用。未配置时使用确定性业务分支 |
| ECHO_MODEL_CATALOG | 本地 JSON 文件，格式见 [models.example.json](../EchoVideo/agent/models.example.json)。与单模型三项互斥。只在本地受信目录配置。新任务读取最新版本，旧任务按已选版本继续，无法复原时停止 |
| ECHO_MODEL_GUIDED | 默认 0。设为 1 需要同时启用 ECHO_MODEL_FIRST。对可冻结条件的任务分步提供工具，每步仍要校验模型提案。[范围、失败与回退](../docs/NATIVE.md) |
| ECHO_MODEL_STRUCTURED | 默认 0。需同时启用 FIRST、GUIDED，且服务支持 `response_format.json_schema`。限制口语意图和反馈主题提案。分步模式下，固定参数的步骤缩短上下文并请求单次工具调用，宿主继续校验。[本地体验](../docs/START.md#接入本机模型) |
| ECHO_MODEL_FIRST、ECHO_MODEL_STREAM | 分别设为 1 后启用[原生工具](../docs/NATIVE.md)与提供商 SSE。模型优先模式下，部分口语请求会多一次计费的意图判断，详见[第七轮](../docs/ROUND7.md)。默认仅在最终文本通过检查后向浏览器提交分段事件 |
| ECHO_LIVE_CHAT | 默认 0。与 ECHO_MODEL_STREAM 同时打开后，符合条件的简短日常对话实时输出。中途失败时用户可能已看到部分文字，最终结果以 ANSWER 和 DONE 为准 |
| ECHO_MODEL_DISCOVERY | 设为 1 才查询默认提供商的 /models。成功缓存十分钟，失败返回空列表并缓存三十秒。发现的参数不覆盖预算 |
| ECHO_MEMORY_ENABLED、ECHO_MEMORY_AUTO_EXTRACT | 记忆接口默认启用，可设为 0。新账号的自动提取默认关闭。详细差异见[复核记录](../docs/MEMORY.md) |
| ECHO_CHAT_SUMMARIES | 默认 0。设为 1 且账号允许保存时，长会话可保存一份带原轮次的节选，最多回看 64 轮。仅用于同一会话。见[持久化摘要](../docs/ROUND7.md#持久化摘要) |
| ECHO_MEMORY_BACKGROUND | 默认 0。设为 1 时已同意自动提取的账号改为后台处理合格的回答风格偏好，主动保存仍同步提交。[队列和重启行为](../docs/MEMORY.md#后台自动整理) |
| ECHO_MEMORY_EMBEDDING_PORT、ECHO_MEMORY_EMBEDDING_MODEL | 默认未配置。两项同时提供并启用 ECHO_MODEL_PREFERENCES 后，可向指定的本机回环服务提交合格的普通问题和最多 12 条本人偏好。只连接只供本机使用、不会转发数据的服务。见[语义筛选](../docs/MEMORY.md#可选的本地语义筛选) |
| ECHO_MEMORY_EMBEDDING_VERIFY_TOPIC | 默认 0。配置本机嵌入模型后，可设为 1 要求完整问题与提取出的主题指向同一个候选。保留默认阈值，先看[独立验证结果](../docs/ROUND8-RECALL.md)。 |
| ECHO_MEMORY_EMBEDDING_MIN_COSINE | 默认 0.90，允许 0.5 至 1，须按嵌入模型独立验证。第一名与第二名仍需相差至少 0.05。[本机样本](../docs/ROUND7-RECALL.md)显示过低时会带入无关个人偏好 |
| ECHO_TRACE_DIR、ECHO_OTLP_URL | 私有 JSONL 目录或受信 OTLP HTTP JSON 完整端点，可同时配置。默认不导出。任务与模型跨度仅保留运行标识、结果和用量等元数据。发送端会重试，接收端要去重 |
| ECHO_ARTIFACT_DIR | 私有目录，保存报告正文。默认存 SQL。已有外部对象的库须保持原存储绑定 |
| ECHO_S3_BUCKET | 与文件目录互斥。需预建私有桶，并配置 ECHO_S3_URL、ECHO_S3_ACCESS_KEY、ECHO_S3_SECRET_KEY。端点使用 HTTPS 或本机回环 HTTP。删除会话后后台回收，有独立的未提交对象宽限期 |
| ECHO_MODEL_PREFERENCES | 默认为 0。设为 1 后，普通模型对话最多携带四条当前可用的本人用户级偏好。该开关不影响视频与反馈处理 |
| ECHO_MODEL_SCOPED_PREFERENCES | 默认 0。另需打开 ECHO_MODEL_PREFERENCES，允许本轮明确点名的主题和当前有权访问的视频偏好参与普通对话。详见[个人记忆](../docs/MEMORY.md) |
| ECHO_VIDEO_REUSE | 默认 0。播放点提问可按授权和来源版本复用已经分析的区间，见[视频说明](src/echoagent/video/README.md) |
| ECHO_FEEDBACK_REQUIRE_VISUAL | 默认 0。设为 1 时，没有可用画面的反馈报告先询问用户是否接受仅基于留言的分析。确认有效期为 24 小时。见[报告流程](src/echoagent/feedback/README.md) |
| ECHO_FEEDBACK_NEIGHBORS、ECHO_FEEDBACK_VECTOR_PRUNE | 均默认 0。分别允许持久向量近邻查询、完整授权预热后清退过期版本。详见[反馈说明](src/echoagent/feedback/README.md) |
| ECHO_ALLOW_PUBLISH | 默认为 0。真实业务发布还要求授权通过、预览成功和用户单独确认。只在可核对写入结果的隔离环境启用 |

本机 MySQL 8.4 可通过私有 Unix 套接字连接，例如 `mysql+asyncmy://USER:PASSWORD@localhost/echoagent_python?charset=utf8mb4&unix_socket=/path/to/mysql.sock`。首次认证时，未配置 TLS 的 TCP 连接可能被驱动拒绝并返回 2061。使用受保护的套接字，或按部署要求配置经验证的 TLS 连接。不要为了通过测试降低认证要求。

模型调用可能包含任务文本或用户授权材料。启用前需核对数据处理权限和预算。生产环境使用受信任的内网或 TLS，配置独立密钥。其他可选服务见[反馈配置](src/echoagent/feedback/README.md)和[视频配置](src/echoagent/video/README.md)。

## 代码导读

| 入口 | 职责 |
|---|---|
| [rollout.py](src/echoagent/rollout.py) | 独立的可选分流网关和离线账号管理命令 |
| [app.py](src/echoagent/app.py) | HTTP 受理、错误映射、SSE 游标、产物、会话与 Trace |
| [ledger.py](src/echoagent/ledger.py) 和 [store.py](src/echoagent/store.py) | 会话内单活、请求指纹、终态和事件事务、数据库写入锁 |
| [service.py](src/echoagent/service.py) | 进程生命周期、权限复验、过期任务与等待恢复 |
| [checkpoints.py](src/echoagent/checkpoints.py) | 单个运行的最新可恢复步骤、数据摘要与 LangGraph 续跑 |
| [workflow.py](src/echoagent/workflow.py) 和 [model.py](src/echoagent/model.py) | 图分流、模型工具提案、批次校验、预算和交付 |
| [planning.py](src/echoagent/planning.py) 和 [native_plan.py](src/echoagent/native_plan.py) | 意图判断、独立任务选择、模型候选限制与工具条件冻结 |
| [dialogue.py](src/echoagent/dialogue.py) 和 [chat_window.py](src/echoagent/chat_window.py) | 普通问答的关联链、历史选择、逐字复述与字节预算。见[多轮对照及限制](../docs/ROUND7.md#多轮对照) |
| [feedback/scope.py](src/echoagent/feedback/scope.py) 和 [draft_plan.py](src/echoagent/draft_plan.py) | 反馈材料、画面、草稿类型与取材时间 |
| [business.py](src/echoagent/business.py) 和 [query.py](src/echoagent/query.py) | 业务桥、受权范围、上海日期、指标与多轮证据 |
| [history.py](src/echoagent/history.py) 和 [memory.py](src/echoagent/memory.py) | 授权后的历史与报告回读、手动偏好、设置和版本 |
| [memory_learning.py](src/echoagent/memory_learning.py)、[memory_sources.py](src/echoagent/memory_sources.py) 和 [memory_recall.py](src/echoagent/memory_recall.py) | 个人声明、相邻轮确认、来源与版本更新、普通对话中的偏好筛选 |
| [chat_digest.py](src/echoagent/chat_digest.py)、[memory_queue.py](src/echoagent/memory_queue.py) 和 [memory_semantic.py](src/echoagent/memory_semantic.py) | 持久化节选、自动整理作业、可选的回环向量服务 |
| [feedback/](src/echoagent/feedback/) 和 [video/](src/echoagent/video/) | 快照分析、原文追踪、视频内容、转写与笔记 |
| [interaction.py](src/echoagent/interaction.py) | 草稿选中、冻结、逐次确认、未知结果保护 |

## 运行注意事项

- 初次启动在指定空库中创建 `echo_documents_v1`。当前 schema 未导入旧版 Java 表。持久库绑定网站地址摘要或演示身份，禁止混用。单写者模式下仅开一个 Uvicorn worker。SQLite 文件库使用独立锁文件，MySQL 使用连接级写锁。数据库连接失效后停止接受该连接的事务。
- 普通请求预算为 120 秒，最多 200 个活动任务，前台并行 4，反馈并行 4。SSE 最多 64 个订阅，单次订阅 60 秒，断开后携带 Last-Event-ID 重新连接。模型分支最多 8 轮工具决策，文本适配器每个工作上下文限制 16 次请求和 64000 计量单位。缺失用量时按 UTF-8 请求字节数加模型输出上限估算，单模型默认为 3072。多模态、向量和重排分别管理，尚无统一计费账本。
- 业务模式重启后，原账号可在截止时间内用原请求体和原 Idempotency-Key 再次提交。已持久化的前台只读步骤或待交付结果也可由该账号重新订阅 SSE 唤醒。单独读取运行详情不会启动任务。没有安全检查点的中断运行会停止。
- NEEDS_INPUT 已经结束。用户补答带上原 sessionId 和 replyToRunId，在 24 小时内新建一轮。WAITING_OPERATION 保存原任务。需要重新授权时由原账号调用分析恢复接口。不会把原始网站令牌放进 SQL 账本。
- 在允许保存时，主动保存独立于自动提取。向 `POST /api/agent/runs` 提交 `{"message":"请记住我的偏好"}`，收到 `NEEDS_INPUT` 后用原 `sessionId` 和该轮 `runId` 作为 `replyToRunId`，补答“先举例”。在补答的 `GET /api/agent/runs/{id}/memory-jobs` 查看结果。删除最近一次有效声明的来源会话也会删除对应的提取条目，管理页手工保存的条目保留。见[个人记忆](../docs/MEMORY.md#第七轮增量)。
- 发生待核对的发布时，先查 Java 网站业务回执和原条目。原 ID、原文、原顺序与弹幕时间必须保持一致。禁止把整笔操作转到另一版本重新投递。服务不会自动发帖。
