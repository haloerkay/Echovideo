# 05 · 作者权限、多轮查数、历史与草稿发布

[总方案](README.md) · [接口清单](01-contracts.md) · [执行内核](02-runtime.md)

## 1. 为什么先复现查数，最后迁移发布

查数只有一个返回值，也可能出现权限、资源、时间、证据四种错配。原版[演示会话 A 与 B](../../EchoFrame/docs/AGENT_EVALUATION.md#L16-L27)中两个相邻日期的值恰好都是 128。若只比较回答，错误复用也能通过。发布相反，回复看起来是失败，业务端却可能已经成功。迁移需要核对每次操作的依据和真实写入结果。

## 2. Java 版的分工

```mermaid
sequenceDiagram
  participant U as 创作者
  participant H as Agent 服务
  participant B as Java 业务服务
  participant D as Agent 存储
  U->>H: 问视频昨天的弹幕数
  H->>B: 核实身份与资源权限
  H->>B: 查询指定视频和自然日
  B-->>H: 数值 口径 时区 截止点
  H->>D: 登记证据并交付
  U->>H: 追问
  H->>D: 取前一轮并检查证据
  alt 只复述且当前授权有效
    H->>D: 为本轮登记依据
  else 问另一个已结束的日期
    H->>B: 沿用视频重新查询
  else 条件不完整
    H-->>U: 澄清
  end
```

### 五处必读源码

1. [BusinessAuthentication.authenticate 19–35](../../EchoFrame/src/main/java/com/orangecode/tianmu/agentbridge/BusinessAuthentication.java#L19-L35) 校验登录、Redis 在线值与账号状态。[BusinessCredentials 7–31](../../EchoFrame/agent/src/main/java/com/tianmu/agent/adapters/business/BusinessCredentials.java#L7-L31) 只在进程内存存原始凭证，引用有效期 600 秒，最多 1024 项。重启后持久化的引用不能独自恢复授权。
2. [BusinessMetrics 116–159](../../EchoFrame/src/main/java/com/orangecode/tianmu/agentbridge/BusinessMetrics.java#L116-L159) 区分公开视频可读与作者权限。统计口径是上海时区最近 30 个已结束自然日中、目前仍保留且按创建时间落在该日的弹幕。实时广播次数、删除前的历史总数、播放时间段内弹幕数均不能代替它。无权限不能伪装成 0。
3. [MetricFollowUp 28–100](../../EchoFrame/agent/src/main/java/com/tianmu/agent/application/MetricFollowUp.java#L28-L100) 复用前检查同会话、恰为前一轮、成功且有单份证据、视频与当前页面匹配、范围仍有效、指标内容完整。沿用已核查数值时为新任务登记证据。明确输入日期会走日期约束分支。
4. [CreatorDraftPreparation 25–64](../../EchoFrame/agent/src/main/java/com/tianmu/agent/interaction/CreatorDraftPreparation.java#L25-L64) 校验视频证据、目标类型、适用的反馈证据与主题。弹幕时间要落在已分析片段的左闭右开区间。草稿条目 ID 由服务生成，不能由模型指定。
5. [CreatorPublicationService.confirm 24–55](../../EchoFrame/agent/src/main/java/com/tianmu/agent/interaction/CreatorPublicationService.java#L24-L55) 与 [CreatorPublication.publish 24–64](../../EchoFrame/src/main/java/com/orangecode/tianmu/agentbridge/CreatorPublication.java#L24-L64) 分别处理已选内容冻结和业务事务。用户确认、业务提交、助手记录发布成功分属不同时间点。

## 3. 容易漏掉的既有能力

| 能力 | 源码事实 | Python 处理建议 |
|---|---|---|
| 快速问答 | [ClasspathFaqPort 13–43](../../EchoFrame/agent/src/main/java/com/tianmu/agent/faq/ClasspathFaqPort.java#L13-L43) 做精确匹配，演示目录有租户范围。[BusinessAdapters 25–34](../../EchoFrame/agent/src/main/java/com/tianmu/agent/adapters/business/BusinessAdapters.java#L25-L34) 装载业务目录 | 每个环境独立资源，版本、问题唯一性启动时校验。保留命中分支，禁止靠 FAQ 返回实时业务数据 |
| 查找视频 | [BusinessMetrics 24–63](../../EchoFrame/src/main/java/com/orangecode/tianmu/agentbridge/BusinessMetrics.java#L24-L63) 限制当前作者、筛选条件和游标。[SearchMyVideosTool 18–36](../../EchoFrame/agent/src/main/java/com/tianmu/agent/tool/builtin/SearchMyVideosTool.java#L18-L36) 返回 candidate_only | 保留查询参数、顺序、页耗尽语义与多候选澄清。候选不能扩大冻结权限 |
| 页面上下文 | [能力标记](../../EchoFrame/agent/src/main/java/com/tianmu/agent/api/AssistantCapabilitiesController.java#L7-L28)、[作者入口](../../EchoFrame/agent/src/main/java/com/tianmu/agent/api/CreatorAccessController.java#L33-L50)、[可读页面](../../EchoFrame/src/main/java/com/orangecode/tianmu/agentbridge/BusinessMetrics.java#L83-L100) 各有判断 | 不把所有用户都限制为作者，也不让普通观看者分析他人私有反馈。页面标题和选中视频来自请求，不能作为身份或事实 |
| 同会话检索 | [HistoryQueryService 35–77](../../EchoFrame/agent/src/main/java/com/tianmu/agent/application/HistoryQueryService.java#L35-L77) 限制可见下界和当前轮，使用排他游标、关键词和文本截断，工具每次 1–10 条 | 工具搜索与会话历史 HTTP 接口分别实现，不共享未经限制的全历史查询。下一页不能重复或跳过剩余匹配 |
| 旧报告、原文引用 | [HistoricalReportReader 20–42](../../EchoFrame/agent/src/main/java/com/tianmu/agent/application/HistoricalReportReader.java#L20-L42) 关联旧任务、产物、人员、视频、来源和请求区间，[71–117](../../EchoFrame/agent/src/main/java/com/tianmu/agent/application/HistoricalReportReader.java#L71-L117) 处理引用 | 校验后才返回节选，保留原始 ID 和范围。来源失去权限时不能从旧报告旁路拿原文 |
| 个人记忆 | [管理控制器 19–54](../../EchoFrame/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java#L19-L54)、[快照及后台任务 55–75](../../EchoFrame/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java#L55-L75)、[增删改查 77–108](../../EchoFrame/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java#L77-L108) 是有开关的独立能力 | 与短期会话和图检查点分开。以账号、作用域和版本隔离，兼容设置、自动学习开关、主题、历史使用记录、作业重试及重置。新建版本参数为 0，更新复验新旧作用域，写入口遵循幂等键契约 |

依照工作区边界，本方案把内部提示词与长期记忆算法视为待对齐的黑盒。个人记忆迁移按可观察行为验收。记录某条偏好后跨会话能否正确使用、关闭自动学习是否影响后续写入、更新后的作用域能否阻断旧授权、删除后历史引用如何降级、后台重试是否发生额外写入，都要分别比较。未通过前保留旧服务承接相应账号，不宣称算法等价。

## 4. Python 查数执行设计

建议定义 `IdentityClient`、`VideoDirectory`、`MetricClient`、`EvidenceStore` 和 `HistoryReader`。参考 [Java 远程调用 160–229](../../EchoFrame/agent/src/main/java/com/tianmu/agent/adapters/business/BusinessAdapters.java#L160-L229) 与 [231–279](../../EchoFrame/agent/src/main/java/com/tianmu/agent/adapters/business/BusinessAdapters.java#L231-L279)。Java 继续计算库内数值，Python 负责绑定和展示。每次工具调用都检查当前任务的资源范围。

```text
bind_metric(turn, scope, previous):
    对显式目标、页面提示与前轮证据做一致性校验
    缺少可靠目标、出现冲突或日期越界 → 澄清
    资源无权 → 拒绝，禁止转为模型猜测
    只要求复述并通过前轮检查 → 登记本轮证据，保留原观测时间
    明确给出新日期 → 请求 Java metrics，验证回包中的日期、资源、口径
    依赖失败 → 返回受控错误，不把超时转换成零值
```

上面是建议的分支约束。Python 不必重新实现业务 SQL。保留 `tenant/user/session/run/turn`、声明的日期、证据来源、统计时间和时区。业务日期按本轮约定固定，避免跨午夜重试把“昨天”解释成不同日期。原始令牌不得写入图状态或追踪记录。

## 5. 草稿与真正的写入

```mermaid
stateDiagram-v2
  [*] --> DRAFT: 用户可预览
  DRAFT --> PUBLISHING: 确认并条件更新
  PUBLISHING --> PUBLISHED: 业务端确认成功
  PUBLISHING --> PUBLISHING: 超时或回包丢失 保留原文
  PUBLISHING --> DRAFT: 原版特定拒绝分支
  PUBLISHED --> PUBLISHED: 相同内容重复确认
```

- [草稿约束 6–34](../../EchoFrame/agent/src/main/java/com/tianmu/agent/interaction/CreatorDraft.java#L6-L34) 包含 1–10 个唯一条目，ID 为字符串形式的正长整数。评论不带播放时间，长度上限 500。弹幕上限 80，播放时间非负且小于一小时。文本须核对首尾空白、控制字符和归一化重复。Java 业务端额外校验视频时长。
- [确认接口 20–37](../../EchoFrame/agent/src/main/java/com/tianmu/agent/api/CreatorDraftController.java#L20-L37) 只处理成功任务。首次可以选择已有 ID 并编辑内容。[冻结逻辑](../../EchoFrame/agent/src/main/java/com/tianmu/agent/interaction/CreatorPublicationService.java#L24-L55) 要求开始发送后再次提交的有序条目完全相同。旧工具 [prepare_creator_interactions](../../EchoFrame/agent/src/main/java/com/tianmu/agent/tool/builtin/PrepareCreatorInteractionsTool.java#L8-L15) 与两种新工具均需识别。
- [远程提交及错误翻译](../../EchoFrame/agent/src/main/java/com/tianmu/agent/adapters/business/BusinessAdapters.java#L103-L109) 和 [130–157](../../EchoFrame/agent/src/main/java/com/tianmu/agent/adapters/business/BusinessAdapters.java#L130-L157) 明确区分肯定成功、领域拒绝和未知。Java 助手对 INVALID_DRAFT、FORBIDDEN、UNAUTHORIZED、AUTH_CONTEXT_EXPIRED 尝试退回可编辑。不能把全部网络异常都走退回路径。
- [业务发布控制器](../../EchoFrame/src/main/java/com/orangecode/tianmu/agentbridge/CreatorPublicationController.java#L10-L21) 的成功回执是 published。评论按已有 ID 和内容检查，弹幕委托已有入库服务。此处不会回复到某一条父评论，子回复是网站[评论值守](../../EchoFrame/src/main/java/com/orangecode/tianmu/application/CommentWatch.java#L769-L798)的另一条链路。

**移植建议。** 以事务内条件更新冻结条目，再出事务调用 Java，响应后另开短事务确认。用稳定 ID 和规范化有序载荷处理重复确认，禁止在 LangGraph 重放时生成新条目代替旧条目。原始交付状态、确认状态和业务事实必须分表述。若一次回包丢失后第二次因权限失效被拒，第二次拒绝本身不能证明第一次没发生。该混合时序单列为风险用例。更保守的处理是继续保留未决状态并人工核对，这属于需要单独批准的行为变化，不能在兼容版本里悄悄改掉。

## 6. 验收与自测

| 组合 | 比较证据 |
|---|---|
| 两个日期同值，先复述再换日 | 前轮证据 ID 与新登记、查询日期、工具次数，不能只比较数字 |
| 公开可读但非作者，或发起后退出登录 | 只允许授权操作，不能因为历史查询命中过就返回旧内容 |
| 旧报告被用于另一视频 | 要么拒绝、要么正确澄清，不能复用不相关原文 |
| 先确认部分条目，再换顺序或换文重提 | 原冻结载荷、冲突结果、业务请求次数 |
| 提交后断线，以原条目重试 | 逐个核对稳定 ID、内容与业务表记录，禁止新旧服务同时发送 |
| 个人记忆从视频 A 转到 B、更新版本冲突、删除后查历史 | 复验两侧可见性，检查不可用记录是否仍泄露正文 |

1. 两个日期都是 128，怎样识别一次查错日期但答案相同的复现？
2. 视频仍可公开播放时，为什么读取历史反馈可能需要拒绝？
3. 业务已写入，助手仍是 PUBLISHING。另一个进程应当如何判断能否编辑并再次发送？
