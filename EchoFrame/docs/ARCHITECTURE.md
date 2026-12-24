# EchoFrame 架构说明

[返回项目首页](../README.md) · [运行与接入](QUICKSTART.md)

本文说明网站和Agent的整体关系。Agent跨模块职责、配置治理、迁移及实际验收以[统一技术设计](../agent/docs/Agent架构与工程治理技术设计.md)为准，文档导航见[Agent文档索引](../agent/docs/README.md)。

## 后端架构

视频后端采用模块化单体结构。网站通过 HTTP 读写业务数据，通过 WebSocket 收发弹幕；媒体文件、业务记录、缓存与搜索索引分别流向对应的存储服务。

```mermaid
flowchart TB
    Web["Vue 3 网站 / 播放器"] <-->|HTTP 请求 / 响应| Gateway["Nginx"]

    subgraph Services["业务服务 · Spring Boot"]
        API["用户 / 视频 / 评论接口"]
        Upload["文件上传服务"]
        Search["搜索服务"]
        WS["Netty 弹幕服务"]
        Consumer["弹幕消息消费者"]
    end

    Gateway <-->|业务请求 / JSON 结果| API
    Gateway -->|文件分片| Upload
    Gateway <-->|搜索词 / 查询结果| Search
    Web <-->|WebSocket：发送 / 广播| Gateway
    Gateway <-->|弹幕连接| WS

    API <-->|业务记录读写| DB[("MySQL")]
    API <-->|热点数据读写| Cache[("Redis")]
    Upload -->|媒体文件| Files[("MinIO")]
    Upload -->|文件元数据| DB
    Files -->|视频文件 / 播放读取| Web
    Search <-->|全文检索 / 命中结果| ES[("Elasticsearch")]

    WS -->|弹幕事件| MQ["RocketMQ"]
    MQ -->|消费消息| Consumer
    Consumer -->|幂等入库| DB
    DB -. Binlog 变更 .-> Canal["Canal 变更订阅"]
    Canal -->|更新弹幕与业务缓存| Cache
    Canal -->|更新用户与视频索引| ES

    classDef entry fill:#e8f1ff,stroke:#4f7db8,color:#1c3555
    classDef service fill:#f0ecff,stroke:#8971bc,color:#382b59
    classDef storage fill:#fff4de,stroke:#b99340,color:#58451d
    classDef event fill:#e6f5ef,stroke:#55977d,color:#234b3d
    class Web,Gateway entry
    class API,Upload,Search,WS,Consumer service
    class DB,Cache,Files,ES storage
    class MQ,Canal event
```

| 层次 | 技术与职责 |
| --- | --- |
| 业务请求 | 网站 → Nginx → 业务接口 → MySQL / Redis，查询结果返回网站 |
| 视频上传与播放 | 上传服务写入 MinIO，并保存文件元数据；播放器读取媒体文件 |
| 弹幕发送 | WebSocket → Netty → RocketMQ → 消费者 → MySQL；Netty 同时负责连接与广播 |
| 数据同步与搜索 | MySQL 变更经 Canal 更新 Redis 与 Elasticsearch，搜索服务读取索引返回结果 |

业务后端代码位于 [`src/`](../src/)，部署说明见[完整网站部署](../deploy/site/README.md)。

### 弹幕从发送到回看

RocketMQ 接收消息后，Netty 可以向房间广播，消费者按弹幕 ID 幂等写入 MySQL。客户端收到广播时，数据库事务可能仍在执行。回看缓存由 Canal 在事务提交后更新。

```mermaid
flowchart TB
    Send["播放器发送弹幕"] --> WS["Netty 校验登录、视频与内容"]
    WS --> MQ["RocketMQ 接收事件"]
    MQ --> Broadcast["Netty 向房间广播"]
    MQ --> Consumer["消费者按弹幕 ID 幂等处理"]
    Consumer --> DB[("MySQL 弹幕记录")]
    DB -.-> Canal["Canal 读取提交后的变更"]
    Canal --> Cache[("Redis 播放弹幕缓存")]
    Cache --> Read["后续播放读取"]
```

## Agent 架构

当前 Agent 的请求、反馈报告与记忆流转见[系统概览](../README.md#系统架构)、[报告流程](#观众反馈如何变成报告)和[记忆流程](#记忆如何写入与召回)。实现与边界以[统一技术设计](../agent/docs/Agent架构与工程治理技术设计.md)、[反馈报告实现](../agent/docs/代表材料三工具实施与验收.md)和[记忆召回重构](../agent/docs/记忆召回重构技术方案.md)第18节为准。下方 ContextEnvelope 与 Harness 图说明通用协议；早期报告分类说明保留为历史背景。

### 动态上下文协议

Agent 输入统一采用 [ContextEnvelope 1.0](../agent/docs/动态上下文架构.md)：固定槽位依次为 system_prompt、tool_catalog、skill_catalog、agent_catalog、execution_context、focus、memory_context、environment_context、reference_context、current_context、runtime_state、output_contract。不存在的模块省略，其余相对顺序保持不变；agent_catalog 当前是可选扩展位，不代表已具备 A2A 调用能力。

ContextAssembler 将已授权的目录、记忆、页面、会话与执行结果归位，NativeContextProjector 投影到模型原生 messages/tools，统一预算门控检查真实请求。current_context 包含压缩摘要与未压缩消息，原生工具调用和结果保持关联；长期记忆单独归入 memory_context。记忆召回独立于装配，权限与来源失效检查覆盖所有消费副本。该协议正在逐步接入，具体状态见专题方案。

会话摘要与长期记忆采用不同作用域，共用来源失效与可靠派生任务机制。[上下文压缩方案](../agent/docs/上下文压缩调研与实施方案.md)规定先精简可回源工具结果，再压缩旧的完整消息前缀，近期原文与当前任务由宿主保留；摘要放入 current_context.compaction。实现已接入可靠后台摘要、固定范围及删除失效；`persistent` profile 默认开启，部署环境可显式关闭。审查与验收边界见[审查记录](../agent/docs/记忆压缩与上下文审查记录.md)。

Agent 是独立的 Spring Boot 服务，分为**前置处理**和 **Harness Loop** 两个阶段。前置处理确定“用户要做什么、能访问什么、执行条件是否齐全”；Harness 根据准备好的任务，组织模型与工具协作完成工作。

### 前置处理：从用户请求到执行任务

请求先经过身份与访问校验。常见问答可以直接返回；其他请求加载会话历史、补全当前视频信息，再解析任务和检查条件。按配置也可以启用模型辅助的问题理解、意图识别和情绪识别。条件不足或存在冲突时向用户澄清，条件齐全时组装执行任务。

```mermaid
flowchart TB
    Request["用户消息 + 当前视频"] --> Access["身份与访问校验"]
    Access --> FAQ{"常见问答命中？"}
    FAQ -->|是| Answer["直接返回回答"]
    FAQ -->|否| Memory["准备上下文<br/>对话历史 / 视频信息 / 当前目标"]
    Memory --> Understand["规则解析与条件检查"]
    Memory -. 模型辅助模式 .-> Assist["问题理解 / 意图识别<br/>情绪识别按策略执行"]
    Assist -. 候选结果回验 .-> Understand
    Understand --> Ready{"执行条件是否齐全？"}
    Ready -->|条件缺失或冲突| Clarify["返回澄清问题<br/>等待用户补充"]
    Clarify --> Supplement["用户补充信息"]
    Supplement -->|同一会话的新请求| Request
    Ready -->|可以执行| Task["组装 PreparedTask<br/>固定任务目标、范围与资源版本"]
    Task --> Enter["进入 Harness Loop"]

    classDef preparation fill:#e8f1ff,stroke:#4f7db8,color:#1c3555
    classDef decision fill:#fff4de,stroke:#b99340,color:#58451d
    classDef result fill:#e6f5ef,stroke:#55977d,color:#234b3d
    class Request,Access,Memory,Understand,Assist preparation
    class FAQ,Ready decision
    class Answer,Clarify,Supplement,Task,Enter result
```

公开服务端的运行参数见[基础配置](../agent/src/main/resources/application.yml)。以下策略对应本地 [v6 RC1 验收](AGENT_EVALUATION.md)中启用的自适应路由。能直接校验的统计追问可复用结果或绑定新日期。需要模型辅助且模型支持时，前置处理可合并执行识别任务。宿主仍须校验条件、权限与资源范围。

### Harness Loop：模型决策与工具结果形成闭环

每轮重新组织上下文，将用户需求、历史信息、可用工具和已有结果交给模型。模型可以直接回答、请求澄清，也可以调用工具；工具结果返回后，更新证据与执行状态，再进入下一轮。

```mermaid
flowchart TB
    Task["PreparedTask + 会话上下文"] --> Context

    subgraph Loop["Harness Loop · 轮次、时限与预算控制"]
        Context["构建本轮上下文<br/>任务 + 历史 + 可用工具 + 已有结果"]
        Model["调用模型<br/>原生 messages / tools"]
        Decision{"模型决策"}
        Tools["工具调度<br/>Skill 按需激活工具 / 参数与权限校验"]
        Execute["执行 Skill / Tool<br/>读取数据、理解视频、生成产物"]
        Observation["接收工具结果<br/>更新证据与执行状态"]

        Context --> Model
        Model --> Decision
        Decision -->|tool_calls| Tools
        Tools --> Execute
        Execute -->|结果 / 可恢复错误| Observation
        Observation -->|结果回流，开始下一轮| Context
    end

    Decision -->|ANSWER| Delivery["结果交付<br/>文本回答 / 报告链接"]
    Decision -->|CLARIFY| Clarify["返回澄清问题<br/>等待用户补充后重新准备"]
    Observation -->|工具已生成最终产物| Delivery
    Delivery --> Client["作者助手<br/>SSE 进度与结果展示"]
    Clarify --> Client

    classDef core fill:#f0ecff,stroke:#8971bc,color:#382b59
    classDef tool fill:#e6f5ef,stroke:#55977d,color:#234b3d
    classDef result fill:#e8f1ff,stroke:#4f7db8,color:#1c3555
    class Context,Model,Decision core
    class Tools,Execute,Observation tool
    class Task,Delivery,Clarify,Client result
```

| 组件 | 职责 |
| --- | --- |
| 前置处理 | 完成身份校验、FAQ 路由、上下文准备与任务条件检查；按配置启用意图、理解和情绪识别 |
| 澄清 | 在准备阶段或模型决策中发现需要补充的信息，返回问题，待用户回复后继续处理 |
| PreparedTask | 将准备结果固定为明确的执行目标、数据范围和资源版本 |
| Harness | 组织每轮上下文、模型决策、工具调用与结果反馈，控制执行边界 |
| 模型适配器 | 文本模型负责决策，视觉模型提供采样画面事实 |
| Skill / Tool | Skill 组织能力，Tool 通过业务接口读取数据或执行操作 |
| 存储与追踪 | 保存对话、任务和产物，记录调用过程，支持恢复与排查 |

这套设计将三件事分开：**前置处理明确任务，模型决定下一步，Harness 组织受控执行。** 统计计算、权限校验和报告渲染由代码完成；工具结果作为后续推理和最终交付的依据。达到执行限制、发生不可恢复错误或用户取消时，请求终止，不会无限循环。

Agent 不直接修改业务数据库，发布操作由用户确认后交给业务后端执行。详细开发与配置说明见 [`agent/README.md`](../agent/README.md)。

## 观众反馈的处理边界

程序对授权快照清洗、去重并统计，按执行策略和输入预算决定送入模型的材料。直接阅读路径检查完整材料的字节数。超出预算时，精排路径按相似度分桶，每桶从至多 20 条候选中选取至多 5 条。兼容的五桶策略单独使用 `model-candidates-per-bucket` 配置，默认 8 条。具体限制见[材料处理](../agent/src/main/java/com/tianmu/agent/feedback/FeedbackCompression.java)、[精排接口](../agent/src/main/java/com/tianmu/agent/feedback/FeedbackReranker.java)和[基础配置](../agent/src/main/resources/application.yml)。

视频工具提供授权视频的采样画面证据。报告生成前汇合视频和观众反馈两类材料，先生成结构化 JSON，再派生网页和下载版。下图展示数据依赖，执行顺序由工具调度和权限检查决定。恢复和验收细节见[代表材料实施记录](../agent/docs/代表材料三工具实施与验收.md)。

权限校验、真实数量和产物渲染由代码负责，模型负责理解代表表达并提出建议。采样画面不能证明没有转写的音频内容；向量归属也不是逐条模型确认的主题标签。

### 观众反馈如何变成报告

```mermaid
flowchart TB
    R["创作者请求反馈报告"] --> P["冻结授权范围内的反馈快照"]
    R --> V["视频采样分析<br/>画面概览、时间点观察与可选转写"]
    P --> C["清洗与去重<br/>保留原文、来源和回复关系"]
    C --> S{"主评论与弹幕材料<br/>可直接放入预算？"}
    S -->|是| D["直接阅读材料"]
    S -->|否| B["主评论与弹幕向量聚类<br/>最多五个候选桶"]
    B --> X["粗排：每桶最多二十个候选"]
    X --> F["精排：每桶最多五个素材"]
    D --> A["按真实 ID 附加子评论<br/>每个主评论最多五条不同回复"]
    F --> A
    A --> T["确认主题与证据引用"]
    V -->|简短概览| T
    T --> W["独立撰写报告"]
    V -->|完整采样分析结果| W
    W --> Q["核对主题、引用和计数"]
    Q --> H["网页预览与 HTML 下载<br/>每主题最多展示三个素材"]
```

材料超出直接阅读预算时，主评论和弹幕参与向量粗排、精排，选中后再附加真实子评论。候选桶用于筛选，确认模型可以跨桶整理主题。小材料按预算直接阅读，候选不足时按实际数量处理。

一段主评论讨论占一个素材位置，主评论和实际采用的子评论仍按原始 ID 分别计数。视频理解依据采样画面和可选转写，主题结论反映所选反馈，覆盖范围受选材预算限制。

详细选材与回复关联规则见[反馈报告工程说明](../agent/docs/Agent架构与工程治理技术设计.md)。

## 记忆如何写入与召回

用户开启自动整理后，系统会将符合条件的已提交对话送入后台队列。用户也可以明确要求“请记住”。后台提取候选事实后，再核对来源、权限和重复项，写入带版本的 MySQL 记忆。索引工作器扫描已提交版本生成向量；向量是可重建的检索索引。

```mermaid
flowchart TB
    Message["已提交的对话"] --> Eligible{"开启自动整理<br/>且值得长期保留？"}
    Explicit["明确请求保存"] --> Job["持久化后台整理任务"]
    Eligible -->|是| Job
    Eligible -->|否| End["本轮不自动写入"]
    Job --> Extract["模型提取候选事实"]
    Extract --> Validate["来源、授权与重复检查"]
    Validate --> Revision[("MySQL<br/>记忆版本与来源")]
    Revision --> Index["独立索引工作器"]
    Index --> Vector[("MySQL<br/>模型版本对应向量")]
```

下一轮请求由 Agent 宿主先读取授权快照。问“你了解我吗”一类个人总览时，宿主直接分页列出可读原文；普通问题则合并核心事实、关键词与语义候选，按相关性和上下文预算选择，再交给模型回答。两条路径都重新检查来源和当前权限。

```mermaid
flowchart TB
    Ask["下一轮请求"] --> Guard{"记忆模式与授权快照"}
    Guard -->|暂停| None["不读取记忆"]
    Guard -->|个人总览| Overview["读取可用原文<br/>服务端分页清单"]
    Overview --> Direct["宿主直接回答"]
    Guard -->|相关问题| Candidates["核心事实 + 关键词候选"]
    Vector[("当前版本的可用向量")] --> Semantic["语义候选"]
    Guard -->|相关问题| Semantic
    Candidates --> Fuse["融合排序、去重与预算限制"]
    Semantic --> Fuse
    Fuse --> Recheck["再次核对来源与权限"]
    Recheck --> Context["选中的事实进入模型上下文"]
    Manage["管理页：修改 / 忘记 / 暂停"] --> Revision["更新版本或撤销授权"]
    Revision -.->|旧版本失效| Vector
    Revision -.-> Guard
```

“只使用”模式允许读取已有记忆，但不自动新增。管理页修改、忘记或暂停后，旧版本与对应向量不能继续作为可读事实。模型不持有搜索、保存或删除记忆的 Tool。

失败与恢复规则见[报告实现](../agent/docs/代表材料三工具实施与验收.md)和[记忆方案](../agent/docs/记忆召回重构技术方案.md)。
