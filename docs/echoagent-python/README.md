# EchoAgent 现有架构与 Python 等价重构方案

**建议保留 EchoVideo 网站 Java 后端，另建一个 Python Agent 服务，分能力替换原 Java Agent。** 第一版保持原有的作者助手定位。先用“查昨天的弹幕数 → 那前天呢”证明权限、跨轮上下文和业务调用都正确，再用“评论和弹幕共同反映了什么，给出原文”检验异步任务、模型分析和交付。涉及真正发评论、发弹幕的功能放到最后切换。

2026-12-24 · 原始设计基线。当前进展请查看[实现记录](../../README.md)。基线为本地 EchoVideo `a9fefd49560f81ecfe11364281d4678161daa8b5`。对照[上游截至本次检索的差异](https://api.github.com/repositories/1147068003/compare/a9fefd49560f81ecfe11364281d4678161daa8b5...7553b0c1294e68cf2fa5e96f2fbe606f61a458a0)，`agent/` 和 Java 网站 `agentbridge/` 两个目录未见差异。网站其他代码有变化，本文的行号以本地版本为准。

## 怎么读这份方案

| 阅读目的 | 章节 | 拿来做什么 |
|---|---|---|
| 确定范围 | [01 · 全量接口、工具和技能清单](01-contracts.md) | 逐项核对 49 个 Agent HTTP 端点、22 个网站桥接端点、21 个工具、8 个技能，含源码链接 |
| 理解原有运行时 | [02 · 请求、执行、等待与恢复](02-runtime.md) | 理解模型决策、工具并行、收尾裁决、预算、取消、SSE、失败边界 |
| 复现视频相关能力 | [03 · 视频、转写与全片笔记](03-video.md) | 区分片段理解、分段索引、转写引用、长任务与收费不确定性 |
| 复现核心分析产品 | [04 · 评论、弹幕与反馈报告](04-feedback.md) | 从原始快照、材料分流、代表选取，一直追到有据可查的 JSON 和 HTML |
| 复现创作者操作 | [05 · 权限、查数、历史、记忆接口与发布](05-business.md) | 确定凭证、目标继承、统计口径、草稿确认与幂等责任 |
| 决定怎么写 Python | [06 · 目标架构和数据设计](06-python.md) | 选技术栈、划模块、设计图和事务边界、存储、模型接入与可观测性 |
| 决定先做什么和怎么验收 | [07 · 分批实施、对照场景和回退](07-migration.md) | 包含第一条 HTTP 契约、原有 24 个场景的逐项预期、额外故障用例、切换与回退 |

**范围说明。** 清单按本版控制器和工具资源静态盘点，覆盖各配置组合的并集。涉及 Prompt 和长期记忆时，只说明外部行为、开关、权限、任务及数据边界，遵守工作区的阅读限制。没有展开前端、内部提示词和记忆算法，没有搭环境、运行服务、调用付费模型或执行验收。文中的 Python 文件、接口示意和迁移步骤都是待实施设计。完整替换仍需逐项验证 DTO、权限、异常、产物和历史数据。

## 一、业务问题决定重构边界

创作者问“昨天这条视频的弹幕有多少”，网站要先确认他有权看哪条视频，程序要固定“昨天”的业务日期。接着问“大家都在吐槽哪里”，需要区分当前视频、统计区间、评论原文和画面证据。若最后说“发一条澄清”，系统还要分清草稿、确认与真正写入。三个请求可以出现在同一会话里，正确性的判断标准各不相同。

| 目标 | 必须保留的可验证行为 | 只比最终文本容易漏掉什么 |
|---|---|---|
| 查数与追问 | 作者范围、目标视频、日期、指标和数据来源 | 两天恰巧都是 128，错误复用旧答案仍能答对数字 |
| 内容理解 | 取材时间范围、视频版本、引用身份、授权与可用性 | 回答听起来合理，引用已属于旧版本或已不可读 |
| 反馈报告 | 冻结评论与弹幕来源、保留依据、登记报告、支持回读 | 生成了总结，却没有作者能打开的报告或无法追到原文 |
| 创作发布 | 先出草稿，用户确认后按固定内容和标识交给网站 | 丢回包后换标识重试，可能发生重复发布 |
| 长任务与重连 | 区分用户补答、等待工具、事件重放和重启恢复 | 断线时重新发模型请求，任务重复计费或重复产生副作用 |

## 二、原有 Java 架构

原项目已经把网站业务与 Agent 分成两个服务。需要替换的核心位于 `EchoVideo/agent/`。网站通过[业务桥](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/AgentBridgeController.java#L20-L58)提供身份、资源和业务数据，继续负责对业务写入的最终约束。网站内独立运行的[评论值守](../../EchoVideo/src/main/java/com/orangecode/tianmu/application/CommentWatchWorker.java#L38-L49)保留原位。下图概括主要路径，实际装配见[配置对照](06-python.md#L7-L19)。

```mermaid
flowchart TD
  Client[创作者客户端] --> API[Agent HTTP 接口]
  API --> Run[RunService 受理与幂等]
  Run --> Prep[准备任务与选择路线]
  Prep -->|直接回答或 FAQ| Delivery[交付校验及终态提交]
  Prep -->|澄清或进入循环| Loop[AgentLoop 和执行宿主]
  Loop --> Model[模型适配器]
  Model -->|回答或工具调用提议| Loop
  Loop --> Tools[技能和工具准入]
  Tools --> Site[Java 网站业务桥]
  Tools --> Work[视频与反馈后台操作]
  Tools -->|证据或待办| Judge[完成裁决]
  Loop --> Judge
  Judge -->|继续| Loop
  Judge -->|可交付或需补答| Delivery
  Judge -->|需异步结果| Wait[持久化等待信息]
  Work -->|回填| Wait
  Wait -->|原任务恢复| Loop
  Delivery --> Store[(任务 会话 事件 产物)]
  API -->|查询或订阅| Store
  API -->|用户确认草稿| Site
```

图中省略鉴权细节和独立的索引、笔记、记忆作业。存储框表示逻辑职责，实际有内存和持久化配置。参见[作者助手执行循环](../../EchoVideo/docs/ARCHITECTURE.md#L122-L172)、[分析链路](../../EchoVideo/docs/ARCHITECTURE.md#L174-L206)和[初始任务表结构](../../EchoVideo/agent/src/main/resources/db/migration/V1__agent_storage.sql#L33-L130)。

## 三、先亲眼读五处源码

| 阅读顺序 | 在源码里找什么 | 对 Python 重构的影响 |
|---|---|---|
| 1. [AgentController 18–65](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/AgentController.java#L18-L65) | 接受任务后返回 202，事件、取消、证据各有入口 | FastAPI 要保留任务式协议，断开订阅后任务仍受原有规则管理 |
| 2. [RequestOrchestrator 33–81](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/RequestOrchestrator.java#L33-L81) | 普通请求与恢复请求各从哪里进入 | 图应有准备和恢复两个入口，已固定的任务不能在恢复时悄悄重选资源 |
| 3. [ToolRegistry 52–81](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/ToolRegistry.java#L52-L81) | 当前任务能看到哪些工具，执行时再查哪些条件 | 仅把 21 个函数一次性绑定给模型会改变产品行为和权限边界 |
| 4. [CompletionEvaluator 9–33](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/spi/CompletionEvaluator.java#L9-L33) | 结合工具记录、证据与产物回执做出五类决定 | 用独立策略产出 Continue、Await、Deliver、Clarify、Reject，图按决定分流 |
| 5. [MysqlRunRepository 502–516](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MysqlRunRepository.java#L502-L516) | 进程重启时，哪些状态收回，哪些任务失败 | 原版会把符合条件的中断 RUNNING 记为 FAILED / RUNNER_LOST。不能把所有节点都自动重放 |

## 四、技术选择与取舍

**保留一个作者助手，按任务拆工作流。** 用 FastAPI 和 Pydantic 对齐对外契约，HTTPX 调用 Java 业务桥。LangGraph 表达路由、循环和条件分支。执行器和领域代码负责预算、授权、工具参数、结果校验、任务所有权和终态提交。一次简单查数无需引入多个相互委派的 Agent。复杂报告可以在同一系统内拥有独立的分析流程和数据结构。

**保持单一的任务事实来源。** 首版 Python 进程内有界并发，持久化模式采用独立 MySQL 库和私有对象空间。与旧 Java Agent 隔离写入。任务恢复遵循[原有操作分发规则](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/OperationRegistry.java#L8-L27)。LangGraph 检查点只在确有暂停需求的局部流程引入。代价是仍需自己实现不少运行时约束，也暂时没有多副本并行接管任务的承诺。详见[数据模型和事务设计](06-python.md)。

**借鉴 AegisOps 的职责划分。** 它将[调查流程](https://github.com/emma-sue/AegisOps/blob/211e0fddf193218ebcb31eb0f518591a2d60f127/services/agent-service/ops_agent/workflow.py#L167-L182)和[受限工具调查](https://github.com/emma-sue/AegisOps/blob/211e0fddf193218ebcb31eb0f518591a2d60f127/services/agent-service/ops_agent/investigator.py#L119-L163)分层，并让[Java 服务检查最终结果](https://github.com/emma-sue/AegisOps/blob/211e0fddf193218ebcb31eb0f518591a2d60f127/services/ops-api/src/main/java/dev/enterprise/ops/RunService.java#L427-L453)。在这里，Python 检查分析证据与任务交付，Java 网站验证业务授权和实际发布。运维场景的节点顺序、数据结构和固定角色没有必要搬来。结构检查也不能证明总结语义正确，报告还需抽样对照原文。

**先冻结配置，再谈等价。** [默认策略](../../EchoVideo/agent/src/main/resources/application.yml#L134-L177)与[上游演示](../../EchoVideo/docs/AGENT_EVALUATION.md#L5-L14)不同。第一轮按可控业务样本做确定性对照，再分别接真实业务和模型。不能把演示数据、上游运行结果或未绑定的场景计作本人通过。

## 五、设计自测

1. 如果“昨天”和“前天”的数字一样，如何仅凭两次请求的记录判断追问逻辑是否正确？
2. 补充视频名、等待两路反馈材料和浏览器重新连接，哪一种需要新的 runId？其余两种各自依靠什么定位？
3. 后台分析已经扣费，回填后尚未交付时进程退出。哪些事实可以证明，哪些不能据此自动重试？
4. Python 已收到发布超时，Java 可能已经写入。此时怎么回退，才能保留原稿、原发布标识和可核对的结果？
5. 如果换掉 LangGraph，哪些模块的实现需要重写，哪些业务规则和验收条件必须原样保留？

建议先读第 2、4、5 处源码，再用自己的话复述一次反馈报告在重启前后的状态变化。
