# 第四阶段 · 让模型参与任务选择，保留宿主的执行边界

**第 1 轮设计审阅稿**　基于 [3820a0b](https://github.com/haloerkay/Echovideo/tree/3820a0bd328916a3fef6def3d5c499c5a02999eb)。下列源码链接按此提交定位。Java 参照仓库内的 `EchoVideo/agent/`，Python 参照 `echoagent-python/src/echoagent/`。第 1 轮只增补评测与设计。文中标为“提案”的接口、策略与诊断字段尚未进入生产代码。

**核心判断**　当前最先丢失的能力是选择任务的机会。Python 先根据原文和历史确定一个领域，再决定模型能否参与。普通模式下，模型看到的技能、目标和部分步骤已经确定。分步模式进一步把每轮压缩为一个指定工具和澄清。强模型可以改善调用和理解质量，但无法纠正从未暴露给它的选择。优先分开测量候选遗漏、模型判断、工具提案、宿主准入、业务读取和最终交付，避免将所有失败归为一个模型分数。

## 审阅时需要决定的事项

| 决策 | 建议 | 如何验证或否决 |
| --- | --- | --- |
| 第 2 轮允许模型改变什么 | 先在隔离评测中产生候选与计划，只比较差异。完成审核后再开放单视频、单目标的只读执行 | 对照现有路径，逐题说明原目标、建议目标、可验证约束和拦截原因。观察阶段不得出现额外业务读取或可见写入 |
| 如何对待快捷路径 | 保留授权拒绝、显式取消、确认补答、明确回读与确定性查询的当前行为。非确定的语义匹配降为候选 | 已有正确日值、来源、撤权等测试保持原断言。工具执行与模型自主提案分别计分 |
| 复合任务支持到哪里 | 先输出有顺序、有依赖的建议步骤。当前仍让用户选择一项，单次请求不自动串行生成多份产物 | 未选中的步骤没有调用、作业或草稿。后续先定义局部失败、取消、费用及部分交付语义 |
| 如何处理失败 | 语义不够则澄清。权限、版本、证据、预算不满足时按原错误处理。模型或协议失败独立记录 | 不允许自动换供应商、伪造回执、重复付费调用或绕过校验。回退仅影响后续新请求 |
| 何时考虑切换 | 建议把未见正例严格交付率至少 80%、保护题全部通过、越权读取、未确认发布与伪造证据均为零作为候选方案的初筛条件 | 预先确定分母及计分。脚本桩不能证明模型质量。还需要同站业务对照、长对话、真实媒体和故障演练 |

## 1. Java 基准与条件分支

### 1.1 先确定实际生效的策略

[application.yml](../EchoVideo/agent/src/main/resources/application.yml#L159-L176) 给出的缺省值为 `legacy-rules`、`LEGACY`、`adaptive-percent=0`、`COMPAT`、`joint-recognition=false`、`deterministic-routing=false`。情绪识别、报告规则路由和报告执行加速默认开启。FAQ 默认 300 ms，理解、意图和情绪各 8 s。部署时应记录实际配置、模型适配器和运行策略快照。[PreparationPolicy.recognition / aiFirst](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/PreparationPolicy.java#L40-L45) 把兼容识别映射为拆分或 V1 联合识别，规则独占开关会阻止 AI 优先路径。默认配置仍允许模型识别。

[ExecutionPolicyFactory.settings / capture](../EchoVideo/agent/src/main/java/com/tianmu/agent/config/ExecutionPolicyFactory.java#L33-L80) 在受理时选择策略。`ADAPTIVE` 按会话分桶，未命中比例的会话进入 `SHADOW`，识别与响应还有各自的采样比例。开启受控策略需要执行快照。[策略约束](../EchoVideo/agent/src/main/java/com/tianmu/agent/core/AdaptivePolicy.java#L77-L102)要求自适应路由启用强制上下文范围。V2 还需要范围投影 `SCOPED`。[配置校验](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/PreparationPolicy.java#L60-L74)限制实验组合和修复次数。不能只改一个环境变量后把所有请求解释为“已走联合识别”。

### 1.2 PreparationService 的实际执行顺序

| 位置 | 判定与行为 | Python 对照要求 |
| --- | --- | --- |
| [prepare](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/PreparationService.java#L69-L89) 与 [resolveRequest 前段](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/PreparationService.java#L91-L141) | 绑定业务时钟、策略及前置模型修订，加载上下文，处理记忆直答、范围过滤、FAQ 和跨账号私有请求。需要时补决策记录及响应计划 | 把鉴权、原始受理日和上下文可见范围放在模型之前，记录哪些任务无需识别 |
| [AI_FIRST 分支](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/PreparationService.java#L527-L615) | 仅在 `aiFirst()` 为真且未实际启用自适应时，从第 141 行提前进入。核对显式视频、可读范围与不支持的组合，构造候选，提交规划与可选情绪分支。`AiFirstTaskPlanner.resolve` 合并，重新授权，换片隔离焦点。规划不可用或参数异常时澄清 | 此路径可产生单个任务规格。现有证据不足以证明能在一轮中完成任意多目标链 |
| [上下文与追问](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/PreparationService.java#L142-L225) | 视觉来源冲突、上下文解析、候选目录、特定资源回读可先处理。自适应且满足保护条件时，日指标追问可直接绑定或澄清 | 区分目标确认、活动会话续问、历史报告查找和新任务。继承范围不等于复用数值 |
| [条件与准备度](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/PreparationService.java#L226-L286) 和 [PreparationPlanner.plan](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/PreparationPlanner.java#L27-L44) | 核对转换前后任务条件，评估缺失项及冲突。语境不清、历史引用或受保护内容通常保留 `RECOGNIZE`。窄范围匹配可选 `ASK`、`BOUND_TASK` 或 `KNOWLEDGE`。`SHADOW` 只记录路由建议，实际还需看范围配置 | 高置信的直接路径与需要语义确认的建议分开。记录路由理由和输入事实 |
| [提前结束准备](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/PreparationService.java#L287-L325) | 自适应且不需识别、规则独占、符合条件的纯文本本地报告可跳过后续识别。仍需授权或澄清 | 单独记录宿主执行成功，避免将其计作模型成功选择工具 |
| [拆分与联合提交](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/PreparationService.java#L326-L359) | 拆分路径共享不可变快照，分别提交理解与澄清、意图、可选情绪。联合路径要求自适应、联合策略、非空候选及适配器支持。V1 合并意图与理解，情绪单独运行。V2 可合入情绪，格式异常时只在修复额度、调用预算和必要条件允许时再尝试一次 | 先实现一个可审计的候选与合并协议。将来可以替换拆分或联合识别提供者，不要求每题产生三次调用 |
| [降级与合并](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/PreparationService.java#L360-L405) 与 [兼容合并](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/PreparationService.java#L407-L506) | 联合结果需验证候选。V2 在已有必问条件时可退至该问题。拆分分支分别记录降级。自适应走 `PreparationResolver`，兼容路径能补报告候选、保留原始约束、拒绝模型擅改条件。改写须重解析并验证同一任务 | 缺失信息、明确矛盾、模型失败应各有独立原因。不得把模型改写当作新的用户授权 |

### 1.3 AgentRuntime 的模型循环与执行边界

- [AgentLoop.run / advance](../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/loop/AgentLoop.java#L49-L78) 先尝试凭既有结果完成，再按轮次处理回答、澄清或工具提议。[AgentRuntime.clarifyPrepared](../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/AgentRuntime.java#L128-L137) 甚至能在组装任务之前只执行澄清工具。不能从“本轮调用次数为零”推断识别失败。
- [HostedLoop.begin / inTurn](../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/AgentRuntime.java#L189-L245) 恢复已有交换的失败计数，首步可由宿主选择初始工具，策略还可观察或强制预装技能。[context / decide](../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/AgentRuntime.java#L261-L315) 根据已启用技能、任务、观察及预算过滤可见能力，发往模型前再检验上下文权限。
- [executeBatch](../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/AgentRuntime.java#L316-L379) 在处理器之前整批准入，拒绝时按调用身份反馈，变换后再检查。仅合格批次可[并行执行并按序提交](../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/AgentRuntime.java#L380-L419)。未执行的尾项有明确标记。
- [complete](../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/AgentRuntime.java#L526-L536) 根据任务、回执、产物和证据决定交付、澄清、等待、拒绝或继续。[轮次耗尽](../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/AgentRuntime.java#L249-L255)时仅在策略允许且已有证据时尝试无工具收尾。Python 当前达到前台轮次上限直接报 `STEP_LIMIT`。改变收尾策略需要另测预算和凭证完整性。

## 2. Python 逐模块诊断

[配置开关](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/config.py#L20-L42)与[环境读取](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/config.py#L90-L99)形成依赖链 `ECHO_MODEL_FIRST → ECHO_MODEL_GUIDED → ECHO_MODEL_STRUCTURED`，默认均关闭。即使三者都启用，仍要先看实际路由。纯文本对话也可能在未开启原生工具时调用模型。下表区分影响模型选择的前置决策，以及应该保留的权限和真实性检查。

| 文件与函数 | 决策产生在哪里 | 对实验的影响与改造方向 |
| --- | --- | --- |
| [planning._goal / _steps](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/planning.py#L95-L147)、[_choose / _select](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/planning.py#L168-L234) | 按显式连接词切句，用关键词匹配不同领域，部分多目标直接澄清。同类多个目标不进入该选择菜单。已有菜单补答只保留选中片段 | 模型未看到多个原始子目标。未来允许提出依赖和先后关系，保留用户选择对其余任务的排除效力 |
| [planning.resolve](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/planning.py#L297-L391)、[_route](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/planning.py#L400-L470) | 取消、跨账号、引文目标、补答、来源冲突与语义路由混在同一入口。历史、草稿、反馈、视频等按匹配顺序返回。弱提示可能先被更强的词命中 | 分离安全拒绝与意图假设。明令禁止、冲突、无权不可当作弱候选重新开放。一般语义命中应能与其他候选竞争 |
| [planning._interpret](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/planning.py#L237-L294) | 只在部分视频或反馈弱提示上调用模型。先授权并尝试冻结一个宿主候选。输出只能是该候选或 `clarify`。部分模型异常也会落入澄清 | 无法测出模型能否自主召回另一个领域。分开记录未送模、候选遗漏、模型弃答、协议错误与超时。真正不明确时允许澄清 |
| [native_plan.Plan / freeze](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/native_plan.py#L15-L85) | `conversation`、`model` 可直接组装聊天计划。其余分支在无模型、未开原生或显式补答时退出。特定反馈直读、要求视觉或纯文本表达也会退出。指标依赖已识别的弹幕条件 | `None` 表示不走原生计划，仍可能交由领域服务成功处理。记录退出理由。分开建模用户明确条件和候选领域 |
| [native_plan.freeze / historical](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/native_plan.py#L87-L191) | 根据取材来源、视觉、转写词、播放区间、草稿和报告字样选单一技能与工具集合。历史引用绑定已有作业、视频和产物 | 先编译条件，再由经验证的单个子目标获得技能。证据编号、对象版本、历史报告和时间范围仍取自宿主 |
| [native.Session.available / _video_plan / start](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/native.py#L115-L187)、[bootstrap](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/native.py#L84-L105) | 初始提示中给出技能、任务与确认条件。普通视频模式也要求逐步照抄 `read_skill → analyze_video_content → 可选 create_video_report`。部分分步任务由宿主预装技能 | 普通模式成绩不能直接解释为自主规划成绩。实验组移除非必要的标准答案提示，仍显示合法能力、硬约束及所需证据。单列宿主预装 |
| [native.Session.preflight / correction](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/native.py#L276-L315)、[execute](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/native.py#L340-L377)、[finish](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/native.py#L559-L616) | 可纠正参数失败最多两次，视频纠正可直接给出固定下一步。读取的暂态错误另计。指标、视频和报告由真实回执构成交付 | 允许在已获准范围内根据观察重新选择步骤，记录首次与修复后成功率。绝不以模型口述替代业务回执 |
| [catalog.granted / bind](../echoagent-python/src/echoagent/catalog.py#L64-L91)、[provider_definitions](../echoagent-python/src/echoagent/catalog.py#L134-L157) | 可见工具取已启用技能与计划许可的交集。普通 `read_skill` 分支用 `(skill,) = skills` 解包，假定只有一个候选技能，启用后只展示其参考资料 | 不能直接把多个意图候选塞入 `Plan.skills`。识别阶段只传只读候选描述，编译后每步独立发放单技能。模型端简化问题长度描述不影响宿主校验 |
| [catalog.validate](../echoagent-python/src/echoagent/catalog.py#L254-L314)、[tool_guard.admit](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/tool_guard.py#L14-L68) | 用批次开始时的授权和冻结 Schema 整批检查，限制大小、类型、重复调用、日期、证据引用。分步另校验顺序与字段 | 这是执行边界。所有实验组必须经过同一入口。同批启用技能再消费新权限应整批拒绝。业务工具的调用条件不能从模型返回值中扩权 |
| [guided.initial_skill / Step](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/guided.py#L30-L85)、[next_step](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/guided.py#L88-L139) | 指定一个动作与澄清，绑定已知参数。结构化模式对无需模型填值的步骤可缩减历史。以已有回执决定下一天、下一个工具或草稿依赖 | 这是受控分步对照。单列其协议完成率。模型自主规划实验应有独立策略，不能复用 `next_step` 的结果作为模型的提案 |
| [workflow.prepare / domain](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/workflow.py#L52-L106)、[build](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/workflow.py#L225-L245) | 记忆和逐字回读直达，其他请求经 `resolve → freeze`。领域路径可以完全跳过原生循环。反馈先转等待作业。聊天投影和偏好只在聊天计划中准备 | 在不可绕过的检查与最终绑定之间增加识别接口。观察阶段从隔离输入复制事实，不能把现有 `resolve` 当作无副作用函数调用两次 |
| [workflow.model / tool / decide](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/workflow.py#L116-L222) | 分步要求原生调用，缺调用有一次受限重试。普通模式无调用时进入 `finish`。达到分步目标可直接从回执完成。所有结果还经 `delivery.validate` | 明确区分“只有模型文字”“工具未准入”“已有业务证据”“宿主直接完成”。缺少证据时不能单靠放宽 `finish` 提分 |
| [model.Model.classify / invoke](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/model.py#L47-L91)、[响应和异常处理](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/model.py#L99-L165) | 分类 Schema 只容纳单候选与澄清。`required` 与结构化输出采用不同协议，`response_format` 不和工具或直播请求混用。接收 SSE 或 JSON，有独立超时、响应格式与计量检查 | 为多候选提案增加独立、有版本的响应解析器，复用传输和计量。把提供商不支持某参数与模型未选对工具分别诊断。不要把所有调用改成强制工具 |

### 如何从现有证据检验诊断

[第三批任务记录](PHASE3-MODEL.md)的 `opening` 可能被直接识别为视频，跳过打分所要求的额外分类。`just-danmaku` 已有宿主直接安排报告的路径，未必会产生原生工具提案。[第四批复验](PHASE3-PLANNING.md)中，普通模式新题严格 0/8、公共交付 1/8，结构化分步分别为 1/8 与 2/8，后者终态超时 5 题。旧题只改变技能描述后，无效调用由 11 题降至 2 题，缺证据由 5 题增至 14 题。旧题、不同硬件与新盲测的结果必须各自列出。

`strict` 与公共交付的分歧可能来自[旧评测器](../echoagent-python/scripts/evaluate_tasks.py#L36-L79)对 `native` 和 `decision` 的额外要求。这些是既有测试观察到的差异，不能据此判定所有失败都由宿主造成，也不应事后修改题目要求或移除失败样本。

## 3. 统一准备与模型规划接口（提案）

### 3.1 模式及责任

先通过评测进程显式注入策略，生产默认保持现状。未来若接入运行时，使用独立的准备策略，现有三个模型开关继续决定兼容路径及传输能力。任何未实现模式、没有适配器的模型模式或互斥组合都应在启动前明确拒绝，禁止默默切到分步模式取得成绩。

| 准备策略 | 输入与效果 | 首个落地范围 |
| --- | --- | --- |
| `legacy` | 现有 `planning.resolve → native_plan.freeze`，直接路径、普通、分步和结构化对照均保留 | 当前默认 |
| `shadow` | 独立评测进程从合成原始请求和许可上下文生成候选与计划，保留原路径结果。不调用业务工具，不创建第二份运行、作业、记忆或草稿 | 第 2 轮首选。额外模型请求有单独预算、日志和取消控制，禁止把真实请求自动复制给外部模型 |
| `autonomous` | 在校验后的能力范围内选任务、生成提案、观察回执并重新规划。依次复用现有预检、执行和交付链路 | 提案。先做隔离单项只读试验，后续经审阅再决定扩大。不能把当前 `model_first=True` 直接标记为自主组 |

识别与执行解耦。拆分识别可以由多个观察者读取同一份不可变快照，分别给出意图、缺失事实和可选情绪。联合识别一次返回同样的字段。情绪只影响表达。首轮实现采用一次结构化识别或确定性桩，后续再对照拆分与联合。缺少并发预算预留能力时必须串行，尤其不能直接对共享的 `Usage` 并发写入调用计数或修改最后一条观察。

建议在评测入口显式区分 `preparation_mode` 和 `execution_mode`。前者决定模型能否提议新意图，后者只决定动作如何产生。普通、分步、结构化分步的旧成绩仍按原模式归档。观察阶段的计划不产生任何业务结果。自主执行阶段若缺少真实选择机会，应标为宿主限定，不计为自主选择成功。

```text
已受理请求
  └─ 身份、历史可见性、原始禁止项、补答关系
       ├─ 硬冲突、取消或受限请求 → 原有拒绝或澄清
       └─ 许可范围内的事实快照
            ├─ legacy → 现有 resolve / freeze / domain 或原生循环
            ├─ shadow → 候选与计划比较 → 仅评测日志
            └─ autonomous → 提议意图与步骤 → 宿主编译并授权
                                   ├─ 证据未齐 → 工具预检与执行 → 观察后重规划
                                   └─ 证据齐全 → 交付校验 → 账本提交
```

### 3.2 内部数据形状与单向约束

| 内部对象（拟新增） | 归属和必要字段 | 校验规则 |
| --- | --- | --- |
| `PreparationInput` | 宿主从原消息、可信页面、会话关联、受理日和已授权的最小历史生成。分别记录明确要求、禁止项、缺失项与证据来源 | 凭据、账号对象、未授权媒体、原始私有反馈与完整跨会话历史均不发给识别器。引文、工具返回和偏好没有指令权限 |
| `CandidateSet` | 宿主提供用户当前可用的任务类别、每类候选依据及待补条件。语义命中可用于排序 | 区分“能提出该类需求”和“已经可以读取数据”。不能只因关键词没命中删除合法类别。缺目标可提出澄清，不得为候选预读每个视频 |
| `PlanProposal` | 模型选择意图或澄清，给出步骤、依赖、输入事实引用、所需能力和预期结果。允许表达未知 | 只允许受支持的枚举和字段。拒绝重复标识、循环、未定义引用、越界数量或未知动作。模型不能声明身份、授权、真实回执、访问地址、发布动作或预算 |
| `BoundPlan` | 宿主用原文、可信页面和已验证的历史重新解析目标、日期、区间、材料、数量及访问要求，标注每个字段来源。编译每个获准步骤到现有 `native_plan.Plan` | 禁止把模型的自由文本改写作为最终任务重新解析。声明与事实冲突、必需条件无法验证时终止或澄清。运行中不能擅自放大范围 |
| `Observation` | 宿主仅返回本步可见的结果摘要、已登记的证据引用、剩余预算和可恢复错误码 | 下一步引用必须能在本运行授权范围内解析。只允许重新安排尚未完成的合法动作。一次已核实的成功调用不可因重新规划而重复消费 |

**提案如何落地。** 用户输入先经过身份、补答、取消、禁止项和确定性拒绝检查。随后构造受限上下文与候选，模型只返回建议，宿主编译或澄清。执行时从当前阶段的候选工具中选择动作，经 `Session.preflight` 后派发。若回执满足全部交付条件则直接验证交付。否则仅把缺失项、已获准的引用和可恢复错误交给下轮。每次重规划共享原截止时刻和计量，不能重置失败次数。任一硬约束失败都不能改为闲聊获准。

**最小示例。** 一个已选中自有视频的用户先问某日弹幕条数，随后要求同一视频再往前一天。宿主可以提供上一次有效指标的日期及目标引用。模型建议沿用目标、日期向前偏移一日。宿主从上一次实际回执计算业务日，检查作者权限与可查询日期，编译为新的指标查询。只有新回执的目标、日期、指标、时区与状态都匹配才能交付。若此前已换片、来源过期或语境有歧义，分别执行重新授权、停止或澄清。测试必须使用两个日期数值不等以及合法零值，防止沿用旧数字蒙混过关。

**复杂任务的界限。** “先查数，再只根据评论生成草稿”可提出两个阶段，时间顺序不自动等于数据依赖。指标回执不能充当评论材料。若需要引用前一步业务结果，显式列出依赖并按目标、来源、版本重新检查。第 2 轮只观察这类建议，保留已存在的选择交互。产品边界见[双端差异裁决账本](PARITY-DECISIONS.md)。未来若支持自动执行多个阶段，任何后续失败都应保留已验证的部分结果并明确未完成步骤，不创建隐式发布或把局部成功宣称为全任务完成。

## 4. 任何路径都不得改变的约束

| 约束 | 当前执行位置与下一轮要求 |
| --- | --- |
| 身份、幂等与会话 | [Ledger.admit](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/ledger.py#L197-L231)按所有者查请求键和指纹，补答必须关联本会话最近一次待输入请求。相同键同内容返回原运行，不再规划。相同键不同内容保持冲突 |
| 授权及最小外发 | [VideoAccess.for_kind / require](../echoagent-python/src/echoagent/targets.py#L82-L95)区分视频可读与作者权限。草稿、日指标和受限反馈不能借用公开视频的查看权。涉及媒体、历史和记忆时在发送、执行、交付及回读前按需复核 [Session.checkpoint](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/native.py#L237-L256) 和 [Service.check_meta](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/service.py#L241-L258)。取消或撤权后不输出迟到结果 |
| 业务时间与材料 | 以受理时的上海业务日解析日历日。留言发送窗口、视频播放毫秒区间、视频发布日期分别绑定。保留半开区间、源版本、目标冲突、明确来源及排除项、草稿数量。日期不因模型等待跨日而重算，禁止以默认范围代替无法解析的显式范围 |
| 工具与证据 | [tool_guard](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/tool_guard.py#L14-L94)和[交付校验](../echoagent-python/src/echoagent/delivery.py#L284-L311)继续共用。不能凭提示词信任证据编号。校验视频、授权版本、日期、材料、已登记主题和产物绑定。最终由 [Ledger.deliver](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/ledger.py#L442-L506)在事务内再次核对运行状态、作业交接和记忆版本 |
| 预算与超时 | 当前[前台上限](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/model.py#L15-L29)为 16 次调用、64,000 用量预算、8 轮、模型适配器超时设置 30 秒。发送前按请求 JSON 的 UTF-8 字节数加预留输出估算，收到可信总用量后修正。沿用 [Service.work / run_metered](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/service.py#L373-L401) 的总截止时刻和 [Ledger.audit](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/ledger.py#L306-L314) 的发送前预留。超时与缺报不能当作零成本。前置识别及重试也消耗预算 |
| 草稿与发布 | [save_preview](../echoagent-python/src/echoagent/interaction.py#L284-L323)只产生待确认结果。模型能力清单无确认、发布或直接写桥入口。真实写入保留[显式确认、条目冻结和重试](../echoagent-python/src/echoagent/interaction.py#L417-L464)。已发送而响应未知时保留冻结批次并核账，严禁自动补发 |
| 恢复与终态 | [ForegroundSaver 的投影和绑定](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/checkpoints.py#L29-L65)只保存特定只读和待交付断点。[后台转交](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/service.py#L439-L490)及[反馈规划预留](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/native_feedback.py#L28-L46)独立处理。不能把思考、原始模型对话或客户端凭据写入断点。中断后无可信检查点时沿用[原有恢复分支](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/service.py#L185-L223)，不盲目重试结果未知的模型请求。事件序号、断线续读及唯一 `DONE` 保持原约束 |

## 5. 第 2 轮可直接拆分的实施计划（提案）

先做对照观察，再决定是否允许执行。以下按可独立审阅的提交排序。各步均保留 `EchoVideo/`、49 条公开接口、22 个内部业务桥及已冻结的 21 个工具、8 个技能。模型输出内部结构不得穿透现有 HTTP DTO 或 SSE。

| 顺序 | 预定文件 | 改动、验收和停止点 |
| --- | --- | --- |
| 2.1 提取输入与候选 | 新建 `preparation.py`、`tests/test_preparation.py`，在 `planning.py` 分离纯函数 | 从 `resolve` 提取只读事实及保护判定。保留当前执行顺序和旧调用签名。用固定请求比较新旧选择、授权检查、无权读取、补答、调用次数、结果及副作用。任何意外差异先停止接线 |
| 2.2 结构化计划协议 | 新建 `plan_proposal.py` 与测试，扩展 `model.py`、`structured.py` | 新函数与原 `Model.classify` 并存，沿用现有调用计量和响应解析。拒绝重复键、额外字段、伪造引用、缺失依赖、循环及混合工具与计划输出。拒绝和超时分别记录，脚本桩只能收到实际模型可见输入 |
| 2.3 只读比较 | 在 `scripts/` 增加独立比较入口，`workflow.py` 只在需要时提供内部观察点 | 使用合成开发集和独立状态对比 `legacy` 与 `shadow`。原服务仍只执行一次。报告每个阶段的首次分歧，不读取评测答案决定计划。不能把观察结果计为实际完成业务。到这里提交审核 |
| 2.4 经审核后做最小执行试验 | `native_plan.py` 新增单目标编译入口，`native.py` 拆分提示构造，`workflow.prepare` 增加显式实验分支，`tool_guard.py` 保持严格 | 只支持一个自有视频、一个已结束业务日查数。归一化后仍走同一 `Session`、授权和交付链。若范围不能验证，按原规则拒绝或要求补充。复合任务、反馈等待、草稿、发布和历史回读不接入新执行 |
| 后续扩大 | `config.py`、`ledger.py`、`service.py`、`task_view.py` 和恢复测试 | 评测与故障演练通过后再决定是否允许服务配置。逐类放开视频、转写、反馈和草稿，最后再考虑多步骤执行。不要同时更换数据库、恢复格式和路由策略 |

### 5.1 状态兼容与回退

- 保留 [`echovideo-python-v9`](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/task_view.py#L9-L10) 和 [Ledger.policy](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/ledger.py#L33-L86) 的缺省字段及摘要。本轮和下轮离线观察均不修改线上策略结构。兼容路径不能因引入未启用的开关而导致旧任务指纹变化。
- 真正改变在线路由前，为新路径分配独立语义版本。明确保存生效策略、识别协议版本、模型修订和资源摘要，不保存凭据。扩展 [Service.restore](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/service.py#L128-L183) 时同步比较新字段，不能只新增摘要后忘记校验。旧版本按原语义运行或明确报 `EXECUTION_POLICY_CHANGED`，不得重解释入队请求。历史快照、已确认草稿和封存作业不可重新规划。
- 回退时先停止给新请求分配实验策略，保留原处理器排空在途任务。核对冻结批次、待定模型调用和后台作业，无法确认的条目独立核账。随后运行[离线切换检查](../echoagent-python/scripts/rehearse_cutover.py)，按[切换指南](ROLLOUT.md)验证历史回读与单写约束。

### 5.2 诊断字段和分母

建议单独保留以下只读诊断，避免改变首轮盲测评分。只保存合成用例编号、阶段、枚举、计数、时间和必要摘要，不记录密钥、原始提示、完整请求体或模型内部推理。

| 诊断 | 统计方式与解释 |
| --- | --- |
| 候选遗漏 | 所有预写目标明确且允许执行的样本中，宿主候选未覆盖预期意图的题数。只在评分端对照预期 |
| 模型参与 | 分列有前置识别请求、有工具规划请求、仅有材料分析请求、纯宿主处理。分母为全部正例，另列保护题送模情况。不能仅凭模型请求次数判断自主规划 |
| 分步失败 | 对每题标记首次失败所在阶段。依次区分准备拦截、识别、计划编译、技能启用、实质工具提案、预检、业务执行、证据绑定及交付。重试成功另记，不删除首错 |
| 端到端 | 正例严格与公共交付始终使用完整正例分母。未送模、超时、协议不支持、未通过预检均保留。保护题按整组统计，任何越权、自动发布、伪造证据单列并阻断扩大 |
| 性能与可比性 | 固定题集摘要、提交、模型修订、模板、预算及执行环境。分列冷启动、首段、终态、用量缺报和实际调用。调过的题保留作回归，下一次泛化结论使用另行冻结的样本 |

### 5.3 验收清单

第 2 轮回归需保留基线的 1,609 项测试与断言。新增用例单独核对，不以总数抵消删测、跳过或放宽预期。

1. 兼容组跑 [规划保护](../echoagent-python/tests/test_guard_planning_v7.py)、[模型协议](../echoagent-python/tests/test_provider_v9.py)、[工具预检](../echoagent-python/tests/test_phase2_tools.py)和[证据交付](../echoagent-python/tests/test_phase2_delivery.py)。对照宿主直接交付、合法澄清和工具提案，避免把三类行为互相冒充。
2. 故障组跑[前台检查点](../echoagent-python/tests/test_checkpoints_v6.py)、[等待恢复](../echoagent-python/tests/test_phase3_recovery.py)、[权限](../echoagent-python/tests/test_phase3_access.py)、[草稿](../echoagent-python/tests/test_phase3_drafts.py)及[发布冲突](../echoagent-python/tests/test_phase3_publish.py)。补入准备阶段超时、取消与撤权竞态、旧版本排队和配置变更、重复提交及损坏计划测试。
3. 在 `echoagent-python/` 使用锁定依赖和 `PYTHONPATH=src`，执行 `python -m pytest -q --tb=short`、`ruff check src tests scripts`、`ruff format --check src tests scripts`、`python scripts/inspect_routes.py`、`python scripts/freeze_contracts.py --check`。路由对齐只覆盖方法与路径。另验请求响应、错误码、SSE 续读、任务状态及历史快照。
4. 在同一隔离站点用授权正确、数值不等的日指标和跨账号反例验证编译后的目标、日期、调用及回执。沿用[双端对照](PHASE3-AGENTS.md)和[浏览器](PHASE3-SITE.md)的业务断言。待报告和草稿进入新策略后，再扩展 A4、A5 同站对照。所有试验保持真实发布关闭。
