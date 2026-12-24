# 06 · Python 服务详细设计与数据边界

[总方案](README.md) · [接口与工具清单](01-contracts.md) · [分批验收和回退](07-migration.md)

本章先给出源码证据，再定义目标服务。文件名、表结构和代码片段均为建议，不能视为已实现。

## 1. 先选择要复现的运行组合

原版有多组相互独立的条件装配。比较两个实现时要记录代码版本、实际配置、模型及版本、资源版本、业务日期、授权范围和数据来源。涉及密钥只保留配置项名称。

| 层次 | 现状与来源 | 移植约束 |
|---|---|---|
| 基础 | [application.yml 1–35](../../EchoVideo/agent/src/main/resources/application.yml#L1-L35) 默认 demo，服务地址 127.0.0.1:8201，基础配置关闭个人记忆。[DemoAdapters](../../EchoVideo/agent/src/main/java/com/tianmu/agent/demo/DemoAdapters.java#L19-L36) 和 [94–115](../../EchoVideo/agent/src/main/java/com/tianmu/agent/demo/DemoAdapters.java#L94-L115) 按 profile 选择适配器 | 模拟身份、模拟业务与脚本模型应可独立识别。真实依赖出错不得自动切演示数据 |
| 业务 | [BusinessAdapters](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/business/BusinessAdapters.java#L25-L38) 与 [业务配置](../../EchoVideo/agent/src/main/resources/application-business.yml#L1-L3) 对接业务服务。[网站开关](../../EchoVideo/src/main/resources/application.yml#L76-L90) 控制桥和评论值守 | 复用内部 HTTP 契约，网站对业务事实负责。额外检查内容读取、处理、笔记和向量工作开关 |
| 模型 | [deepseek 配置](../../EchoVideo/agent/src/main/resources/application-deepseek.yml#L1-L33) 区分准备、对话、分析、视频与可选转写，覆盖超时。[目录加载](../../EchoVideo/agent/src/main/java/com/tianmu/agent/model/RuntimeModelCatalog.java#L42-L81) 按修订选择，保留有限旧版本，恢复不到指定版本报错 | 建立按职责选模型的适配器，显式版本固定。目录错误拒绝新选择，不让旧任务悄悄换模型 |
| 策略 | [默认上下文与路由](../../EchoVideo/agent/src/main/resources/application.yml#L134-L177) 为 LEGACY、COMPAT 和多项 OFF，adaptive-percent 为 0。[v6 演示](../../EchoVideo/docs/AGENT_EVALUATION.md#L7-L14) 使用 100% 自适应及联合识别 | 准备两份基准配置。记录哪些字段有证据，未知项保持未知。没有历史完整快照时，只能称近似复现 |
| 持久化 | [persistent 配置](../../EchoVideo/agent/src/main/resources/application-persistent.yml#L1-L21) 开启 MySQL，个人记忆和 Redis 默认启用。[StorageConfiguration](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/StorageConfiguration.java#L16-L44) 管理迁移、缓存与仓库。[私有对象后端](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/ObjectStorageConfiguration.java#L9-L24) 支持 MinIO 或文件 | Python 独立数据库和私有对象前缀。开发模式先用内存与临时对象适配器。持久化模式才承诺对应的重启行为 |
| 并发和限额 | [执行池](../../EchoVideo/agent/src/main/resources/application.yml#L124-L133)、[前台限制](../../EchoVideo/agent/src/main/resources/application.yml#L178-L188)、[分析预算](../../EchoVideo/agent/src/main/resources/application.yml#L117-L121) 分开 | 逐任务冻结配置。前台、后台、工具和媒体有独立限额，不把后台额度当成对话可用额度 |
| 可观测性 | [输出及查询参数](../../EchoVideo/agent/src/main/resources/application.yml#L189-L210)、[导出实现](../../EchoVideo/agent/src/main/java/com/tianmu/agent/harness/trace/TraceConfiguration.java#L20-L76) 支持文件、Kafka 和 OTLP 分支 | 先对齐事件和本地记录，再按目标环境对齐远程链路。写出 Trace 和可查询 Trace 需要分别验收 |

## 2. 新服务架构

采用独立 Python 服务，与旧 Java Agent 平行存在。每个任务只走一条路径。待已有行为覆盖后再考虑退役旧服务。以下模块划分为物理代码建议，领域章节中的子图是其内部组件。

```text
echoagent-python/
  pyproject.toml                  # 依赖分组与锁定版本
  src/echoagent/
    app.py                        # lifespan、配置、依赖装配、探针与优雅停机
    api/                          # runs、events、creator、reports、video、memory、traces
    contracts/                    # Pydantic 输入输出、Java 别名、领域错误映射
    access/                       # 身份、作用域、短期凭证引用
    runtime/                      # RunService、调度、预算、取消、等待、终态事务
    graphs/                       # 准备分支、受控循环、完成策略、续接入口
    model/                        # 目录、角色路由、原生工具协议、流式解析、用量
    catalog/                      # 工具注册、技能资源、参数约束、策略快照
    query/                        # FAQ、视频选择、指标绑定、历史和结果读取
    video/                        # 片段、索引、转写、笔记及后台工作
    feedback/                     # 快照、材料、分析、报告与复用
    interaction/                  # 草稿、确认和发布
    memory/                       # 设置、历史引用和作业的外部契约
    adapters/                     # Java HTTP、MySQL、对象、缓存、向量和模型提供方
    telemetry/                    # SSE 之外的 Trace、归档和运行统计
  migrations/                     # Python 独立版本链
  fixtures/                       # 合成业务回包、工具轨迹、旧版本验收样例
  tests/                          # 合约、并发、故障、回归
```

**技术取舍。** 首版用 FastAPI、Pydantic、HTTPX、asyncio、LangGraph 和 SQLAlchemy 异步接口。LangChain 的模型封装须能无损保留供应商的工具 ID、流事件和用量，无法对齐的部分由专用适配器处理。依赖版本在开工时固定并记录，本文未对特定版本组合进行运行验证。

当前目标是复现原功能。首版建议为 Python 开设**独立 MySQL 库**。原版已经把任务幂等、等待和事件顺序落实在数据库约束和事务中。首轮同时换数据库和追求历史行为一致会扩大排错范围。若后续需要统一图检查点平台，再单独验证 PostgreSQL 方案。向量部分先复用原有后端契约，换成另一向量库要另做召回对照。

## 3. 图、调度器和事务各自管什么

```mermaid
flowchart LR
  Client[已有客户端] --> API[FastAPI]
  API --> Admission[校验身份 幂等 创建 Run]
  Admission --> DB[(Python 独立 MySQL)]
  DB --> Exec[有界执行器]
  Exec --> Graph[LangGraph 前台图]
  Graph --> Port[工具与模型端口]
  Port --> Bridge[网站 Java 业务桥]
  Port --> Models[模型适配器]
  Graph --> Decide[完成裁决]
  Decide -->|等待| DB
  DB --> Worker[按操作类型处理等待任务]
  Worker -->|持久化结果并唤醒| Exec
  Worker --> Objects[(私有对象)]
  Decide -->|提交终态和事件| DB
  API --> Events[按序回放及订阅 SSE]
  Events --> DB
```

1. **调度器**选择一个 QUEUED 任务或已获得可回填结果的任务，按持久化状态检查所有权和截止时间。首版一个写进程，进程内有界并发。多个 Web worker 不能各自维护同一批锁、凭证和调度队列。
2. **LangGraph**编排已获准执行的这一次流程。按 [Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api) 组织状态、节点、条件边与结果合并。业务状态保存在仓库，图内只传引用与决策，避免在图状态内持有数据库连接、用户令牌、大块视频或整份反馈原文。
3. **等待恢复**以持久化操作记录为准。第一版前台图保存等待信息后退出，结果落库后由调度器从明确入口继续。局部子图需要多轮暂停时才启用 [Checkpointer](https://docs.langchain.com/oss/python/langgraph/persistence)。检查点的 thread_id 对应任务及操作代次，不能只用 session_id。若采用 [interrupt](https://docs.langchain.com/oss/python/langgraph/interrupts)，恢复会从该节点开头执行，把动作提交和等待拆开，唤醒仍需校验当前任务。
4. **交付事务**独占终态、可见回答、证据引用、事件序号和唯一 DONE。SSE 连接只读事件日志。按 [FastAPI SSE 说明](https://fastapi.tiangolo.com/tutorial/server-sent-events/) 适配 Last-Event-ID 和已有线格式。不要把内部图事件直接转发给客户端，也不要用请求后的普通后台函数承担需重启恢复的作业。

建议接口示意，非可执行实现。

```python
class State(TypedDict):
    run_id: str
    step: int
    attempt: int
    policy_revision: str
    evidence_ids: tuple[str, ...]
    operation_id: str | None
    decision: Literal["continue", "await", "deliver", "clarify", "reject"]

class BusinessPort(Protocol):
    async def authorize(self, principal, video_ids, purpose): ...
    async def metric(self, scope, video_id, date, name): ...
    def feedback_stream(self, scope, request) -> AsyncIterator[bytes]: ...
    async def publish(self, scope, frozen_batch): ...

class ToolHandler(Protocol):
    def preflight(self, task, args, available_ids): ...
    async def execute(self, ctx, args) -> ToolOutcome: ...
```

`ToolOutcome` 用带判别字段的联合类型表示证据、待办、澄清和受控错误。对照 [ToolResult](../../EchoVideo/agent/src/main/java/com/tianmu/agent/core/AgentTypes.java#L163-L179)，待办不得同时返回终态答案和证据。并行节点写入分槽结果，汇合时按原调用顺序重排，拒绝重复槽位。并发任务使用独立事务会话，参考 [SQLAlchemy AsyncSession 并发说明](https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html#using-asyncsession-with-concurrent-tasks)。

### 模型协议和工具目录

- [DeepSeekHarnessModel 41–81](../../EchoVideo/agent/src/main/java/com/tianmu/agent/model/deepseek/DeepSeekHarnessModel.java#L41-L81) 对原生工具批次、类型、唯一调用 ID 和当前可用工具做检查，单批至多四个。Python 的批次上限是接收上限，实际并发由工具隔离属性决定。一次对话可能先流出正文、后决定调工具，需要保留临时正文与最后交付区别。
- [现有 README 195 行](../../EchoVideo/agent/README.md#L195)提到 list_skills。当前 [21 个已登记工具](01-contracts.md)中没有这个名字。[AgentTool](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/AgentTool.java#L13-L19)默认要求技能，显式通用的是 [read_skill](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/ReadSkillTool.java#L10-L16) 和 [ask_clarification](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/AskClarificationTool.java#L10-L15)。[read_history](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/ReadHistoryTool.java#L8-L13) 和 [read_result](../../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/ReadResultTool.java#L12-L19) 仍按技能准入。按实际任务可见集合验收。
- 通过经过版本控制的外部模型输入输出样例核对请求大小、最近消息选择、策略开关、工具回执和流式异常。原内部提示词的实现不在本次分析范围。把模型答案逐字相等作为唯一指标会误判等价性。

## 4. 数据模型与原子边界

原库 [V1](../../EchoVideo/agent/src/main/resources/db/migration/V1__agent_storage.sql#L10-L165) 包含所有者、会话轮次、幂等键、消息顺序、唯一完成事件和对象键等约束。共核到 [36 份 Flyway 脚本](../../EchoVideo/agent/src/main/resources/db/migration)，具体字段必须合并后续迁移来读。以下是目标逻辑表分组，暂不让 Python 对 Java 库执行 DDL。

| 逻辑对象 | 建议关键字段及约束 | 事务边界 |
|---|---|---|
| session / run | tenant、owner、session、turn、run、request_fingerprint、key、status、generation、deadline、policy_revision、model_revision。非空幂等键按租户与用户唯一，轮次按租户与会话唯一 | 锁会话，先查幂等。同键异请求报冲突，同请求返回原 run。新任务与输入及初始事件一并持久化 |
| message / event / clarification | 会话序号与任务事件序号分开。每 run 唯一 DONE，澄清关联来源 run 与补答 | 终态条件更新成功的一方提交。补答创建下一轮，不能把旧 NEEDS_INPUT 改为 RUNNING |
| evidence / artifact / report | owner、来源任务、视频版本、授权范围、内容摘要、对象键、长度、可用状态 | 大对象先写私有临时位置，校验后提交索引与回执。写失败或遗留对象由后台核对，禁止以文件存在来判断任务成功 |
| operation / work / attempt | operation_id、run_id、kind、generation、phase、continuation、work_key、lease、reservation、usage | 提交等待状态与续接内容。工作结果只允许匹配代次和有效占用者写入。远程调用在事务外，未知调用保留记录 |
| feedback_job / preparation / rerank_slot | 保留 [作业和尝试](../../EchoVideo/agent/src/main/resources/db/migration/V8__feedback_analysis_jobs.sql#L6-L53)、[准备](../../EchoVideo/agent/src/main/resources/db/migration/V12__feedback_preparation.sql#L1-L8) 和 [重排槽](../../EchoVideo/agent/src/main/resources/db/migration/V28__feedback_rerank_slots.sql#L1-L8) 的区别 | 选材和计费独立去重，重入时按已有结果决定继续或降级 |
| video_work / notes_job / dependency / call / document | 视频、版本、策略、请求绑定、授权、依赖、预算、质量与覆盖范围。参考 [视频工作](../../EchoVideo/agent/src/main/resources/db/migration/V29__video_content_work.sql#L1-L30)、[笔记](../../EchoVideo/agent/src/main/resources/db/migration/V32__video_notes_foundation.sql#L1-L24)、[文档](../../EchoVideo/agent/src/main/resources/db/migration/V35__notes_document_publication.sql#L1-L7) | 复用、订阅、重试与发布各自检查版本。不同用户不能靠内容相同绕过授权 |
| creator_draft | run、owner、kind、items、basis、state、revision。原版 [V6](../../EchoVideo/agent/src/main/resources/db/migration/V6__creator_drafts.sql#L1-L5) 使用 run 和序列化内容 | 条件更新冻结，出事务调用 Java，原载荷确认，细节见 [05](05-business.md) |
| preferences / memory_refs / jobs | 只定义可观察的设置、版本、引用、可用性和作业状态 | 未对齐之前不迁移旧用户的私有数据。读写、删除、重置、回看分别检查身份与版本 |

**并发与重启。** [Java MySQL 写入者](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MysqlRunRepository.java#L44-L94) 使用专用连接获取并核对锁。Python 若沿用该模式要固定连接，不能让连接池归还后继续把自己当写入者。失锁后停止准入和提交。对照 [原恢复代码](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MysqlRunRepository.java#L502-L516)，旧 RUNNING 不能任意续跑。切换到多实例将需要额外的接管与隔离设计，不在行为复现首版。

## 5. 可观测性与运行验收

1. 记录 run、trace、span、operation、model_revision、工具耗时、队列等待、用量、取消原因和最终错误。保留 [TraceEnvelope 1.1](../../EchoVideo/agent/src/main/java/com/tianmu/agent/harness/trace/TraceEnvelope.java#L8-L19) 兼容输出。文件和 Kafka 走本地暂存与导出，OTLP 为另一条导出路径。
2. [ClickHouse 只读归档查询](../../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/ClickHouseTraceArchive.java#L15-L44) 在端点为空时不可用。文件里有记录不能保证 Trace Studio 在线能查询。[TraceQueryService](../../EchoVideo/agent/src/main/java/com/tianmu/agent/application/TraceQueryService.java#L19-L43) 限 16 个任务和 2000 个 span，并逐任务复验历史权限。[详情](../../EchoVideo/agent/src/main/java/com/tianmu/agent/api/TraceDetailController.java#L19-L34) 另查大小、摘要与来源保护。禁止在日志和例外中输出凭证、私有原文或完整模型请求。
3. 对齐 [存储健康检查](../../EchoVideo/agent/src/main/java/com/tianmu/agent/health/AgentStorageHealthIndicator.java#L10-L32)。数据库、对象存储、尚未落定的终态影响就绪。Trace 与可重建缓存失效不能导致探针不停重启进程。区分网站用来校验真实登录的 Redis 和助手自己的可选缓存。
4. 独立计量模型、媒体、工具、SSE 和等待队列的上限。断开订阅不等于取消任务。关闭服务先停止接新任务，再处理在途写入与待交付事件，最后交还写锁。仅在可控环境用中断、丢回包、归档不可用等案例验收，不需要为阅读文档安装中间件。

### 自测

1. 如果子图显示已完成，但 MySQL 中的 run 已被取消，哪个结果可以展示？为什么？
2. 如果新模型目录改变了修订号，旧任务遇到同名模型时应如何处理？
3. 什么情况下文件中有完整 Trace，而客户端的查询仍然应该失败？
