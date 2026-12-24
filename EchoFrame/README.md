<div align="center">

<a href="https://hanaroku152.github.io/EchoFrame/"><img src="images/readme/echoframe.svg" width="296" alt="EchoFrame"></a>

开源视频社区与创作者 AI 助手。看懂弹幕里的反馈，追踪回答背后的每一步。

[在线体验](https://hanaroku152.github.io/EchoFrame/)　·　[AI 助手](https://hanaroku152.github.io/EchoFrame/#/agent)　·　[Trace Studio](https://hanaroku152.github.io/EchoFrame/#/trace)　·　[系统架构](#系统架构)　·　[快速开始](#快速开始)

</div>

[![EchoFrame 首页，浏览精选视频与分区推荐](images/readme/home.png)](https://hanaroku152.github.io/EchoFrame/)

## 在线体验

[打开播放页](https://hanaroku152.github.io/EchoFrame/#/video/1001)，在视频旁查看助手如何查询弹幕。进入创作者的个人空间，还能浏览同一作者的其他投稿和收藏。

<p align="center">
  <a href="images/readme/watch.png"><img width="54%" src="images/readme/watch.png" alt="播放页与随视频打开的助手"></a>
  <a href="images/readme/profile.png"><img width="44%" src="images/readme/profile.png" alt="个人空间中的投稿与收藏"></a>
</p>

### 创作者助手

**「观众对哪一段有意见？」** 在会话中追问细节，或从反馈报告里的原话和时间点回到视频核对。

<p align="center">
  <a href="images/readme/chat.png"><img width="47%" src="images/readme/chat.png" alt="助手继承上轮视频和日期"></a>
  <a href="images/echoframe-assistant-current.jpg"><img width="51%" src="images/echoframe-assistant-current.jpg" alt="观众反馈报告中的时间点和原话"></a>
</p>

### Trace Studio

从回答下方打开执行记录，查看模型读了哪些上下文、调用了哪些工具，以及首字和后续生成各用了多久。

[![Trace Studio 的执行图、时间线和模型调用详情](images/readme/trace.png)](https://hanaroku152.github.io/EchoFrame/#/trace?traceId=c8f1bf3f81a1b449c0f9b525c43e2c32)

> GitHub Pages 提供 12 段视频和 14 段脱敏问答回放，免登录。自由提问、生成新报告、投稿和互动需要运行完整网站。

## 核心功能

### 🧠 自适应决策与工具调用

> 「刚才查了多少条？」可以复用结果。「那前天呢？」只沿用视频和指标，按新日期重新查询。

- **三路并行识别** — 需要模型理解请求时，同时判断用户意图、情绪和是否需要澄清。情绪识别超时不影响任务继续执行。
- **联合识别** — 用一次模型请求识别主意图、关联任务和缺失信息。服务端校验意图候选和澄清问题，再决定下一步。
- **追问解析** — 先确定用户指的是哪个视频，再判断能否复用结果。复述前重新核对权限、目标和查询凭据，条件不足时向用户澄清。
- **执行预算** — 分别限制工具连续失败次数、模型调用次数和总时长。调用前预留 Token，返回后按实际用量结算。

### 🧩 上下文工程与记忆

> 追问一个概念可能只需要上轮主题，要求逐字复述时则要保留原文。

- **按需选择** — 独立问题跳过历史，追问按需带入主题、示例或原文。无法确认来源时保留可见对话，避免误删依据。
- **动态压缩** — 先为回答留出空间，再按剩余预算精简输入。持久化会话按完整问答对规划历史摘要，遇到轮次缺口就停止。
- **长期记忆** — 跨会话偏好单独管理。即使向量检索命中旧记录，已修改或删除的版本也不能作为当前事实。
- **稳定前缀** — 将固定指令与每轮变化的材料分开组织，增加重复请求命中模型前缀缓存的机会。

### 🎬 视频理解与观众反馈

> 创作者可以从报告里的一个观点，回到观众原话和对应的播放位置。

- **多源取证** — 在授权范围内固定评论和弹幕快照，保留原文、来源与回复关系。视频侧提供采样画面和可选的语音转写。
- **代表材料筛选** — 小批量反馈直接阅读。超出预算时，先聚类和筛选主评论与弹幕，再关联入选评论的回复。
- **报告核验** — 生成报告后核对主题、引用与计数。报告标明采样位置和转写情况，让读者区分观众描述与画面证据。

### 🔍 Trace Studio

> 一次回答慢在哪里？沿着执行时间线，可以把工具等待、模型首字和后续生成分开看。

- **执行链路** — 用 Trace ID 串联任务准备、模型请求、工具调用和结果交付，可切换执行顺序与父子关系。
- **上下文构成** — 选中一次模型请求，查看系统指令、工具定义和会话材料各占多少输入空间。
- **耗时与用量** — 对照首 Token 延迟、后续生成耗时和输入输出 Token 数，定位耗时最长的调用。

### ⚡ 实时弹幕与异步写入

> 房间里的观众可以先看到弹幕，刷新后的回看列表可能稍晚更新。

- **房间广播** — Netty 维护 WebSocket 连接。RocketMQ 接收消息后，房间广播无需等待数据库提交。
- **按视频调度** — 消费端为不同视频分配写入队列，按批次提交，减少热门视频集中写入时的数据库往返。
- **幂等消费** — 写入前按弹幕 ID 核对重复投递。事务提交后，Canal 再将变更同步到 Redis 回看缓存。

### 📦 视频上传与内容检索

> 上传中断可以续传。合并任务超时后，即使旧任务恢复，也不能覆盖新任务的结果。

- **分片续传** — 上传会话绑定用户，记录已完成的分片。重试已完成的合并请求时，直接返回原视频地址。
- **并发合并** — 在短事务内领取租约并递增版本号 `fence`，释放数据库锁后再由 MinIO 合并对象。提交时复查版本与租约。
- **增量索引** — Canal 订阅 MySQL Binlog，异步更新 Elasticsearch 中的视频与用户索引。投稿无需等待索引刷新。

## 系统架构

### 业务后端与数据同步

视频社区和 Agent 分开运行。助手查询视频数据时，仍要通过业务接口校验当前用户的访问范围。

```mermaid
flowchart TB
    UI["Vue 3 视频社区"] --> G["Nginx"]
    G -->|WebSocket| N["Netty 弹幕服务"]
    G -->|HTTP| B["Spring Boot 业务接口"]
    G -->|HTTP / SSE| A["创作者助手"]
    A -->|授权工具| B
    A --> M["模型服务"]
    A --> S[("任务与记忆")]
    N --> Q["RocketMQ"]
    Q --> W["弹幕消费者"]
    W --> DB[("MySQL 业务数据")]
    B --> DB
    B --> O[("MinIO 视频与封面")]
    DB -->|Binlog| C["Canal"]
    C --> R[("Redis 缓存")]
    C --> E[("Elasticsearch 索引")]
```

### 弹幕从发送到回放

同一条弹幕有两条路径。房间里的观众可以先看到它，刷新后能否读到则取决于落库和缓存同步进度。

```mermaid
flowchart TB
    Send["播放器发送弹幕"] --> Check["Netty 校验身份与内容"]
    Check --> MQ["RocketMQ 接收消息"]
    MQ -->|发送确认| Broadcast["按房间批量广播"]
    Broadcast --> Live["在线观众实时看到弹幕"]
    MQ -->|消费消息| Queue["按视频分队列"]
    Queue --> Write["按弹幕 ID 幂等写入"]
    Write -->|成功| DB[("MySQL 弹幕记录")]
    Write -->|失败| Retry["交回消息队列重试"]
    DB -->|Binlog| Canal["Canal 更新播放缓存"]
    Canal --> Replay["后续播放读取弹幕"]
```

### 一次请求如何进入 Agent

常见问题命中 FAQ 时可以直接回答。需要模型识别时，三个分支读取同一份请求快照。情绪识别超时会降级为未知，任务仍可继续。

```mermaid
flowchart TB
    Input["用户消息、页面与会话"] --> Route{"能否直接回答？"}
    Route -->|FAQ 或记忆总览| Direct["直接返回结果"]
    Route -->|否| Resolve["解析视频指代与时间范围"]
    Resolve --> Check{"规则能否确定下一步？"}
    Check -->|可以| Merge["核对条件与权限"]
    Check -->|需要识别| Snapshot["核验权限，固定请求快照"]
    Snapshot --> Intent["意图识别"]
    Snapshot --> Mood["情绪识别"]
    Snapshot --> Clarify["澄清识别"]
    Intent --> Join["汇合识别结果"]
    Mood --> Join
    Clarify --> Join
    Join --> Merge
    Merge -->|缺少条件| Ask["向用户提问，等待补充"]
    Merge -->|条件齐全| Task["组装任务与上下文"]
```

### Agent 如何决定调用工具还是直接回答

“刚才查到多少条？”可以复用上轮已核验的结果。“那前天呢？”改变了日期，需要保留视频编号并重新查询。每轮执行都受轮次、时限和 Token 预算约束。

```mermaid
flowchart TB
    Task["已确认的任务与已有证据"] --> Ready{"证据足够交付？"}
    Ready -->|是| Direct["直接交付已核验结果"]
    Ready -->|否| Budget["检查执行预算"]
    Budget --> Context["选择历史、工具与证据"]
    Context --> Model{"模型决策"}
    Model -->|调用工具| Gate["校验权限与参数"]
    Gate --> Serial["单次或串行执行"]
    Gate -->|可安全并行| Parallel["并行执行"]
    Serial --> Results["按调用顺序回填结果"]
    Parallel --> Results
    Results --> Judge{"完成条件与证据核验"}
    Model -->|回答或澄清| Judge
    Judge -->|通过| Deliver["通过 SSE 交付"]
    Judge -->|还需信息| Budget
    Judge -->|异步任务| Wait["保存进度，等待异步结果"]
    Wait -->|恢复并补入结果| Judge
    Judge -->|拒绝| Stop["终止并记录原因"]
```

同一工具连续失败达到上限后，系统停止派发，将批次中尚未启动的调用标记为未执行。恢复任务时，系统从已保存的调用记录重建失败计数。

### 观众反馈如何变成报告

以“观众对哪一段有意见”为例，评论和弹幕提供原话，视频采样提供画面与时间点。材料超过直接阅读预算时，系统按语义聚类，筛选代表性原话。

```mermaid
flowchart TB
    Request["确认视频与分析范围"] --> Snapshot["冻结反馈快照"]
    Snapshot --> Clean["清洗、去重，保留来源 ID"]
    Clean --> Fit{"能否直接阅读？"}
    Fit -->|能| Direct["直接阅读原始材料"]
    Fit -->|不能| Cluster["按语义聚类"]
    Cluster --> Select["筛选原话与相关回复"]
    Direct --> Topic["确认主题与证据引用"]
    Select --> Topic
    Request -->|需要画面| Video["视频采样与时间点分析"]
    Video -->|画面概览| Topic
    Video -->|时间点与观察结果| Write["撰写报告"]
    Topic --> Write
    Write --> Verify["核对主题、引用与计数"]
    Verify --> Report["网页预览与 HTML 下载"]
```

### 长期记忆如何写入

开启长期记忆后，用户可以明确要求保存偏好，也可以开启自动整理。后台任务在写入前再次确认授权，避免把已经撤回的内容写回记忆。

```mermaid
flowchart TB
    Explicit["用户明确要求保存"] --> Job["保存后台整理任务"]
    Auto["已开启自动整理"] --> Filter{"值得长期保留？"}
    Filter -->|是| Job
    Filter -->|否| End["本轮不写入"]
    Job --> Extract["从原文提取候选事实"]
    Extract --> Check["复核来源、授权与重复项"]
    Check --> DB[("MySQL 保存记忆版本与来源")]
    DB --> Index["异步生成向量索引"]
    Index --> Vector[("保存版本对应的向量")]
```

### 下一轮如何召回记忆

“你记得我什么？”直接读取可用的记忆原文。普通问题只带入相关内容。用户修改或删除记忆后，即使检索命中旧向量，也不能引用旧内容。

```mermaid
flowchart TB
    Request["新一轮请求"] --> Scope{"允许读取哪些记忆？"}
    Scope -->|暂停| Off["不读取记忆"]
    Scope -->|查看记忆| List["分页读取可用原文"]
    Scope -->|需要相关记忆| Plan["确定本轮可见范围"]
    Plan --> Core["核心偏好"]
    Plan --> Words["关键词检索"]
    Plan -->|向量可用| Semantic["语义检索"]
    Words --> Rank["融合排序"]
    Semantic --> Rank
    Rank --> Select["去重并限制条数与字节数"]
    Core --> Select
    Select --> Guard["复核当前版本、来源与权限"]
    Guard --> Context["选中的事实进入模型上下文"]
```

> 图中展示默认三路识别和典型业务路径。Planner、联合识别与自适应路由可按需切换。长期记忆写入与召回需要持久化存储。

## 技术栈

| 层次 | 技术 | 用途 |
| --- | --- | --- |
| Web | Vue 3、Vite | 视频社区、助手工作台与 Trace Studio |
| 服务端 | Java 17、Spring Boot | 业务接口、权限校验与 Agent 运行时 |
| 实时通信 | Netty、WebSocket、SSE | 弹幕广播与回答流式交付 |
| 消息与同步 | RocketMQ、Canal | 弹幕异步消费与数据库变更订阅 |
| 数据与检索 | MySQL、Redis、MinIO、Elasticsearch | 业务记录、回看缓存、媒体存储与全文搜索 |
| 模型与视频 | DeepSeek、FFmpeg、ffprobe | 文本推理、视频采样与媒体信息提取 |

## 快速开始

安装 JDK 17 和 Maven 3.6.3+，即可启动 Agent Demo，无需模型密钥或中间件。

```bash
git clone --depth 1 https://github.com/Hanaroku152/EchoFrame.git
cd EchoFrame
mvn -B -f agent/pom.xml package
java -jar agent/target/operations-agent-0.7.0-SNAPSHOT.jar
```

服务默认监听 `127.0.0.1:8201`。要启动完整视频社区，请参阅[完整网站运行指南](docs/QUICKSTART.md#方式三运行完整网站)。

## 项目文档

| 文档 | 内容 |
| --- | --- |
| [快速开始](docs/QUICKSTART.md) | 环境准备、示例请求与本地运行 |
| [系统架构](docs/ARCHITECTURE.md) | 服务边界、业务流程与数据同步 |
| [Agent 开发指南](agent/README.md) | 决策机制、上下文管理与执行流程 |
| [部署指南](deploy/site/README.md) | 站点部署与环境配置 |

## Star History

<a href="https://www.star-history.com/?repos=Hanaroku152%2FEchoFrame&type=date&legend=top-left">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/chart?repos=Hanaroku152/EchoFrame&type=date&theme=dark&legend=top-left" />
    <img alt="EchoFrame GitHub Star 趋势图" src="https://api.star-history.com/chart?repos=Hanaroku152/EchoFrame&type=date&legend=top-left" />
  </picture>
</a>

## License

代码采用 [MIT License](LICENSE)，第三方组件及素材保留各自权利。参与开发请参阅[贡献指南](CONTRIBUTING.md)。
