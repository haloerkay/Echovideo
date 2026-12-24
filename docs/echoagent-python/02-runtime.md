# 02　一次请求怎样结束，哪里能恢复

基线为 EchoVideo `a9fefd4`。前四节来自 Java 源码静态阅读。第五节是 Python 复现设计，验收用例尚未执行。

## 一、先分清三个容易混淆的动作

假设用户发来“帮我分析这条视频的评论和弹幕，生成报告”。视频不明确时，系统可能要求用户补充。两路材料还在准备时，系统也要等。此时如果浏览器断线，系统还要支持重新订阅。把这三件事都实现成挂起同一个协程，重启后就无法判断该向谁要结果，也容易重复发起付费调用。

| 用户看到的情形 | 原系统如何处理 | 复现时保留的标识 |
| --- | --- | --- |
| 需要补答 | `NEEDS_INPUT` 已终结，补答是同会话下一次请求 | 原 `sessionId`、`replyToRunId`，新 `runId` |
| 等待异步工具 | `WAITING_OPERATION` 仍在进行，后台结果替换占位记录 | 原 `runId`、操作标识、调用位置 |
| SSE 断线 | 关闭订阅，重连后从游标继续读 | 原 `runId`、`Last-Event-ID` |

对照 [终态定义](../../EchoVideo/agent/src/main/java/com/tianmu/agent/core/AgentTypes.java#L224-L226)、[澄清消费](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MysqlRunRepository.java#L193-L216)、[待办回填](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/RunState.java#L181-L205) 和 [订阅生命周期](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/SseEventStreams.java#L61-L102)。

## 二、一次请求的主路径

```mermaid
sequenceDiagram
    participant C as 客户端
    participant R as RunService
    participant S as 任务仓库
    participant H as RequestOrchestrator
    participant L as AgentLoop 与宿主
    participant O as 后台操作
    C->>R: 提交消息和可选幂等键
    R->>S: 创建或取回任务
    opt 新任务
        R->>H: 交给有界执行池
    end
    R-->>C: 202 和当前快照
    C->>S: 经授权的 SSE 订阅按序读事件
    H->>H: 启动并准备请求
    alt DIRECT 或 FAQ
        H->>S: 专用交付校验后提交
    else CLARIFY
        H->>L: 仅执行澄清工具
        L->>S: 裁决并交付澄清
    else HARNESS
        H->>L: 绑定已准备任务并先检查能否完成
        loop 仍需下一轮且未超预算
            L->>L: 宿主首步或模型决策
            L->>L: 可选工具调用，按序记录后裁决
        end
        alt 需要后台结果
            L->>S: 保存 WAITING_OPERATION 和续执行数据
            O->>S: 核验同一操作，回填后保存 RUNNING
            O->>H: 重新调度 resume
            H->>L: 验证原任务，从裁决处继续
        else 可交付
            L->>S: 预留响应，校验后提交
        end
    end
    S-->>C: 终态事件，随后 DONE
```

图中省略拒绝、超时和取消。202 只说明受理成功，工作线程可能在响应发出前就已推进状态。相同请求复用已有任务时，也会返回 202。参见 [AgentController](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/AgentController.java#L38-L59)。

## 三、先读这五处入口

| 顺序 | 建议亲眼读的行段 | 读完要能回答 |
| --- | --- | --- |
| 1 | [RunService.create，58–99](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/RunService.java#L58-L99) | 哪一步之后才会创建执行工作？队列满为何仍有任务记录？ |
| 2 | [RequestOrchestrator.execute 与 resume，33–81](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/RequestOrchestrator.java#L33-L81) | 哪些路由不进入模型循环？恢复跳过了什么？ |
| 3 | [AgentLoop.run，49–78](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/loop/AgentLoop.java#L49-L78) | 为什么刚进入循环就先试一次完成裁决？ |
| 4 | [AgentRuntime.executeBatch，370–420](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/AgentRuntime.java#L370-L420) | 哪个线程提交并行结果？未执行的尾部如何配对？ |
| 5 | [RunState.waitFor 与 completeOperations，169–205](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/RunState.java#L169-L205) | 续执行数据何时清空？落盘失败怎样退回原状态？ |

### 受理与准备

[默认内存仓库](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MemoryRunRepository.java#L15-L48) 在创建时清理创建已逾一小时的终态任务，保留记录达 200 时拒绝创建。部分澄清补答会返回 `STORAGE_REQUIRED`，详见[支持范围](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MemoryRunRepository.java#L49-L90)。[persistent 配置](../../EchoVideo/agent/src/main/resources/application-persistent.yml#L4-L8) 选用 MySQL，通过专用连接取得[每库单写锁](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MysqlRunRepository.java#L47-L55)，[写前检查锁归属](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MysqlRunRepository.java#L83-L93)。[会话代次和当前任务](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MysqlRunRepository.java#L134-L138) 进一步阻止旧执行者写入。

- **幂等边界**　可选键限定于租户和用户。[数据库唯一键](../../EchoVideo/agent/src/main/resources/db/migration/V1__agent_storage.sql#L74-L79) 配合[重复请求判断](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MysqlRunRepository.java#L150-L157)。[指纹](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MysqlRunRepository.java#L180-L187) 取模型 ID 前缀、规范化消息、请求传入的会话及补答 ID、可选页面上下文。同键不同指纹报 `IDEMPOTENCY_CONFLICT`。内存版仅在重试显式传入会话时比较会话 ID。两种模式都可能在查重前先碰到容量限制。
- **会话竞争**　[创建事务](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MysqlRunRepository.java#L217-L244) 将前一个未完成任务以 `SUPERSEDED` 结束，递增会话代次，保存新任务、用户消息和首个事件，并消费本次补答对应的澄清。已消费或过期的澄清不能另起第二次补答。
- **分流**　[准备阶段](../../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/PreparationService.java#L91-L154) 可以直接返回宿主回执，FAQ 命中跳过后续识别，跨账号私有查询进入澄清。普通路径可[拆分并发识别或联合识别](../../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/PreparationService.java#L325-L405)，也有[规划器分支](../../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/PreparationService.java#L527-L609)。默认开关见[基础配置](../../EchoVideo/agent/src/main/resources/application.yml#L159-L176)。分支按实际完成时间判断超时，[授权和策略错误继续抛出](../../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/PreparationService.java#L865-L888)。
- **冻结**　新任务[默认开启快照](../../EchoVideo/agent/src/main/resources/application.yml#L30-L32)，受理时[采集执行策略](../../EchoVideo/agent/src/main/java/com/tianmu/agent/config/ExecutionPolicyFactory.java#L55-L80)。走 HARNESS 时才[绑定任务](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/TaskAssembler.java#L71-L105)，确定业务条件、资源版本、工具范围、有效轮次及截止时间。恢复校验版本和决策，旧记录缺少快照时按[兼容读取](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/control/RunPolicies.java#L9-L23)处理。

### 工具与预算

[宿主](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/AgentRuntime.java#L188-L258) 从历史调用恢复连续失败数，先记步数再执行首步工具或请求模型。因而一次工具首步可消耗一轮而不消耗主循环模型调用。模型可提出回答、澄清或调用工具，澄清也要执行工具。

1. **单调用**　[校验次序](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/ToolDispatcher.java#L276-L323) 为任务允许范围、技能与注册表准入、规范化、Schema、业务预检、处理器、结果核对。只有执行前的指定拒绝能给模型纠参机会。[纠参最多两次](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/AgentRuntime.java#L494-L524)，还受同名工具连续失败上限约束。重复成功调用通常触发 `NO_PROGRESS`，[部分资源检索转澄清](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/BusinessTaskExecutionPolicy.java#L32-L38)。
2. **批调用**　[每批 2～4 项](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/ToolDispatcher.java#L124-L152)，校验可批处理、重复参数及挂起组。对可纠正的整批拒绝，须有相同原生组 ID 和唯一调用 ID，逐项回填失败，整组只计一次纠参，[不执行处理器](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/AgentRuntime.java#L316-L368)。通过后，Hook 变换不能更换身份，须复核工具可见性和准入。
3. **并行**　全部成员都满足[并行条件](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/ToolDispatcher.java#L188-L202)才并发，默认每任务 [2 路](../../EchoVideo/agent/src/main/resources/application.yml#L41-L44)。[分支隔离证据](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/ToolDispatcher.java#L261-L274)，[执行器按索引收集](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/ToolBatchExecutor.java#L30-L79)，协调者按原序提交。按[可能最早触发连续失败的位置](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/AgentRuntime.java#L56-L94)切片。达到上限后，未派发项记 `handler_executed=false`，不计为成功或新失败。
4. **完成**　[业务裁决](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/BusinessCompletionEvaluator.java#L27-L68) 返回继续、等待、交付、澄清或拒绝。多个不同待办，或待办与回答提案并存，均被拒绝。报告、草稿有[专属条件](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/BusinessCompletionEvaluator.java#L75-L110)，[交付层](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/DeliveryService.java#L115-L152) 再核证据、来源和产物。轮次耗尽时，未开启收尾或没有证据则报 `STEP_LIMIT`。否则[预留响应并禁用工具收尾](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/AgentRuntime.java#L529-L555)，特定模型错误可用证据生成兜底提案，仍需裁决。

| 控制项 | 基础配置与实际含义 |
| --- | --- |
| 轮次与调用 | [6 轮、16 次调用、同名连续失败上限 3](../../EchoVideo/agent/src/main/resources/application.yml#L177-L188)。[三类分析任务](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/AnalysisExecutionPolicy.java#L52-L55) 轮次取 `max(配置轮数, min(32, 调用上限 - 1))`，基础值为 15。准备、主循环、工具内外部调用共享[前台调用额度](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/RunState.java#L248-L264)，后台模型计入总数并按独立账本约束。 |
| Token | [预占和结算](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/control/ModelBudget.java#L36-L58) 以 64000 为基础上限，每次先扣 `max(8192, 估算值)`。收到完整合法用量才换成实耗。用量未知保留预占，实际超支会失败。 |
| 时间 | 基础请求、模型、普通工具、收尾分别为 30、5、5、3 秒。[DeepSeek 配置](../../EchoVideo/agent/src/main/resources/application-deepseek.yml#L29-L33) 将请求、模型、收尾改为 120、30、15 秒，普通工具仍为 5 秒。反馈任务另有[一小时窗口](../../EchoVideo/agent/src/main/resources/application.yml#L115-L121)，从受理时间起算，恢复不重置。[适配器等待](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/control/LoopControl.java#L78-L115) 同时受排队时间和剩余总时长约束。 |

## 四、故障时以什么为准

### 等待与进程重启

[调度器](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/OperationDispatcher.java#L8-L13) 默认每 500 毫秒按[唯一处理器](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/OperationRegistry.java#L12-L28)分组。已有两组操作登记。

- [材料协调器](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/FeedbackPreparationCoordinator.java#L27-L63) 接管 `feedback-sources`、`feedback-materials`。活跃的本地 RUNNING 可提前准备已冻结的材料，须到等待状态才能回填。多来源必须全部就绪。
- [分析协调器](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/FeedbackOperationCoordinator.java#L31-L87) 接管 `feedback-analysis`、`feedback-report`、`representative-report`，推进工作、汇总计费、检查孤儿任务。READY 后[绑定证据并交回结果](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/FeedbackOperationCoordinator.java#L88-L128)。

进入等待前已有配对的工具调用。续执行数据含操作、技能、调用及结果、工具顺序、预算和策略摘要等。[按原位置替换](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/ExecutionState.java#L83-L95) 要求结果数量及工具名完整匹配，不能再带待办或终态提案。保存失败时还原本地记录。保存成功则清除续执行数据，转回 RUNNING 后[再次投递](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/RunService.java#L100-L110)。

| MySQL 模式崩溃点 | 重启后的处理 |
| --- | --- |
| 已持久化 QUEUED，尚未启动 | 接管并重投有效任务 |
| 已保存 WAITING_OPERATION | 装载仍属当前会话的有效等待任务，校验原策略、模型和预算后交给已有处理器 |
| 开始执行后尚未持久化等待，或结果回填已保存 RUNNING，尚未调度成功 | 开放有效会话内的 RUNNING 置为 `FAILED / RUNNER_LOST`，不重放付费调用 |
| 已提交终态，客户端未获响应 | 用原幂等键和相同请求取回任务，查询快照或续读保留期内的事件 |

依据为[启动扫描](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MysqlRunRepository.java#L502-L517)、[状态重建](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MysqlRunRepository.java#L257-L269) 和[维护任务](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/RunService.java#L140-L175)。[批次账本](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/ToolBatchLedger.java#L20-L40) 还会校验参数摘要，只允许读取同一任务、步数及索引下已成功且无待办的并行结果。由此不能推出工具副作用只执行一次。

### 取消、交付和事件

[取得响应预留](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/control/TurnControl.java#L15-L32) 后仍可能被取消。[用户取消](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/RunService.java#L111-L137) 定位实际工作对象，[超时监控](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/control/LoopControl.java#L38-L62) 先发停止信号，再由独立执行池写终态。[失败或取消意图](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/RunState.java#L358-L381) 保留在进程内，存储异常时[退避重试提交](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/RunState.java#L412-L437)。成功、澄清的[发布路径](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/RunState.java#L324-L356) 不创建自动重试成功的意图。提交结果不明先读权威记录。

[MySQL 终态事务](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MysqlRunRepository.java#L293-L357) 锁会话再锁任务，已有终态则直接采用。成功或澄清写可见历史，失败与取消不写可见回答。快照、终态事件、唯一 [DONE 标记](../../EchoVideo/agent/src/main/resources/db/migration/V1__agent_storage.sql#L125-L137)、会话更新、审计和 outbox 同事务提交。

SSE 每条消息以序号作 id，事件名取类型，data 为[完整事件对象](../../EchoVideo/agent/src/main/java/com/tianmu/agent/core/AgentTypes.java#L206-L210)。除 PROGRESS，还有[模型选择](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/RunState.java#L32-L36)、[产物就绪](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/ReportArtifacts.java#L32-L37)、[文本分段](../../EchoVideo/agent/src/main/java/com/tianmu/agent/harness/RuntimeHarness.java#L80-L97)。回答候选可不发 TEXT_END，文本片段不能当成已批准答案。MySQL 在[序号达到 510 后](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MysqlRunRepository.java#L367-L386)停止追加普通事件，终态仍追加两条。终态类型按[发布分支](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/RunState.java#L333-L349)取 ANSWER、CLARIFICATION、ERROR 或 ABORT，随后写 DONE。事件默认[保留 7 天](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/StorageRuntimeProperties.java#L8-L15)，过期[返回 410](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/ApiExceptionHandler.java#L22-L28)。内存模式[没有该截断逻辑](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/events/InMemoryRunEventStore.java#L13-L30)。

## 五、Python 等价移植建议

FastAPI 只负责身份、请求和 SSE。首版采用单写进程，由应用生命周期管理有界队列、后台轮询和超时监控。LangGraph 只编排一次活跃执行，MySQL 或内存仓库保存原有状态。切换写入者前停止旧实例，回滚同样执行，禁止两个版本同时处理同一库。

```mermaid
flowchart TD
    A[加载任务] -->|QUEUED| P[启动与准备]
    A -->|已回填的本地恢复请求| V[复核任务及策略]
    P -->|DIRECT 或 FAQ| D[专用交付]
    P -->|CLARIFY| Q[澄清工具]
    P -->|HARNESS| B[绑定任务和窗口]
    V --> E{完成裁决}
    B --> E
    Q --> E
    E -->|继续| T{还有轮次}
    T -->|是| M[计步并决策]
    M -->|回答| E
    M -->|工具或澄清| X[校验和执行]
    X -->|可纠正错误| T
    X -->|不可恢复异常| H
    X -->|按序记录结果| E
    T -->|达到上限且可收尾| F[预留响应并禁工具收尾]
    T -->|达到上限且无法收尾| Z[STEP_LIMIT]
    Z --> K
    F -->|沿用预留，禁止继续循环| E
    E -->|等待| W[保存 WAITING_OPERATION 后结束本次图]
    W -. 后台操作完成并成功回填 .-> A
    E -->|交付或澄清| R[预留响应与交付校验]
    E -->|拒绝| H[按原错误映射处理]
    H --> K[提交终态]
    R --> K
    D --> K
    U[取消或超时信号] --> K
```

图中进入收尾后，若裁决仍要求继续，按 `INVALID_ANSWER` 退出。错误映射沿用 [RequestOrchestrator.recover](../../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/RequestOrchestrator.java#L83-L109)，区分报告澄清、权限失败和普通失败。

**接口划分**　图状态仅传 `run_id`、入口、当轮提案和分支选择。通过依赖注入提供任务仓库、模型、工具注册表、完成策略和交付服务。将一次运行的锁、取消信号、预算和有序交换记录放在宿主。恢复时由原待办数据重建，禁止从图历史任取 RUNNING 节点重跑。

```python
# 伪代码。每个仓库方法拥有自己的事务，网络调用在事务外。
class RunStore(Protocol):
    async def create(self, owner, request, key) -> Created: ...
    async def suspend(self, run, continuation) -> None: ...
    async def save_resumed(self, run, expected_op) -> None: ...
    async def finish(self, run, proposal, reservation) -> Snapshot: ...
    async def after(self, owner, run_id, cursor) -> EventPage: ...

async def on_ready(run, expected_op, results):
    async with run.lock:
        await run.checkpoint()
        if not run.waiting_for(expected_op):
            return
        candidate = run.replace_pending_copy(expected_op, results)
        await store.save_resumed(candidate, expected_op)
        run.adopt(candidate)
    try:
        queue.put_nowait((run.id, "resume"))
    except QueueFull:
        await run.fail("QUEUE_FULL")
```

**实现顺序**　先用固定模型与工具回执跑通四路准备、事件和终态，再接批量调用与预算，最后接 MySQL 等待恢复。按[执行池配置](../../EchoVideo/agent/src/main/resources/application.yml#L124-L133)隔离模型、视频、工具与发送任务。阻塞调用的并发名额随真正的工作线程退出释放，不能随等待方超时提前释放。SSE 在[64 个订阅、60 秒超时](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/SseEventStreams.java#L21-L39)之内独立发送，先验证游标再发响应头，注册监听后补读，退出发送循环前再查一次尾序号，避免丢唤醒。

### 对照验收矩阵

固定时钟、权限、模型决策和工具结果，比较 Java 与 Python 的快照、事件序列、调用次数及持久记录。下表是预期结果，未运行测试或真实模型。

| 注入场景 | 应观察到的结果 |
| --- | --- |
| 同键重传，随后换消息 | 同一任务只投递一次，改消息返回 409 |
| 同会话新请求抢先提交，旧响应晚到 | 旧任务 ABORT、DONE，停止原因 SUPERSEDED，不覆盖新任务 |
| 已结束的澄清补答两次，第二次换键 | 第一次新建任务，第二次返回 CLARIFICATION_CONFLICT |
| 同组两个工具之一参数非法 | 两个调用均有失败结果，处理器调用 0 次，纠参计 1 次 |
| 两分支逆序完成，或同名连续失败到上限 | 按原序提交，超限后未执行的尾部有跳过标记 |
| Token 用量缺失、收尾仍请求工具 | 保留预占，收尾不执行工具，证据兜底仍经裁决 |
| 挂起前、挂起后、回填后分别杀进程 | 对有效 MySQL 记录依次观察 RUNNER_LOST、恢复等待、RUNNER_LOST |
| 取消与结果竞态、提交回包丢失 | 采用数据库已有终态，终态事件仅一组，DONE 仅一条 |
| SSE 断开重连，游标在第 510 条 | 仅重发之后的事件，断线不取消执行，事件过期改读快照 |

## 六、源码自测

先读第三节五处，再尝试脱稿回答。

1. 恢复后的报告已有合格回执。在哪一行可以省掉一次模型请求？如果回执失效会如何？
2. 两个材料工具共享一个操作 ID，为什么只返回一个结果不能继续？若第二次交付晚到呢？
3. 用户取消成功、适配器仍在运行、SSE 已断开，这三个状态能否同时成立？并发容量应在何时释放？
4. 结果回填后进程立刻退出。为什么有工具账本和模型快照，仍不能保证安全重放？

[返回总方案](README.md)
