# 第九轮后第二阶段 · Agent 架构收敛

本轮基于 [0bdaf3f](https://github.com/haloerkay/Echovideo/tree/0bdaf3f925b863fbee781ce30f3c87bf428942c1)。范围为 Python 助手的任务解析、工具执行、结果交付和恢复。Java 业务服务仍决定资源权限与业务事实，Vue 仍使用原有 API 和 SSE。运行版本保持 `echovideo-python-v9`，未新增模型依赖或修改默认发布开关。

## 用一个请求看清边界

用户说“给视频 1001 第 2 秒到第 6 秒写一条弹幕草稿”。页面如果指向 1002，先澄清。目标一致后，必须具有创作者权限。分析区间为 `[2000, 6000)` 毫秒，模型提出 5999 毫秒可以进入草稿流程，6000 毫秒被拒绝。即使分析器交回一份结构完整的 3～7 秒材料，也不能用它生成这份预览。预览成功后仍需用户另行确认发送。

```mermaid
flowchart TD
    U[请求与页面上下文] --> P[解析目标、日期、来源和播放区间]
    P -->|需要补答| C[澄清]
    P -->|规则执行| R[领域处理器]
    P -->|启用模型且可规划| M[按任务限制可用工具]
    M --> G[整批检查授权、参数和引用]
    G -->|通过| R
    G -->|可纠正且还有预算| M
    R -->|还需工具| M
    R --> V[核对任务范围与返回材料]
    C --> D[校验交付结构]
    V --> D
    D --> A[复核权限和媒体版本]
    A -->|有私有报告| B[暂存并核对正文，再复核权限]
    B --> L[账本事务]
    A -->|无需暂存| L
    L --> E[答案、证据、可见产物和终态事件]
```

图中省略了各领域读取前的鉴权和后台任务调度。工具检查只覆盖模型提出的调用。规则路径直接使用已解析的领域条件。模型可以要求澄清或选择允许的下一步，不能自行扩展视频、日期、反馈来源或发布权限。

## 五处职责分工

| 需要回答的问题 | 统一规则和源码入口 | 保留的差异 |
| --- | --- | --- |
| 用户选中了什么 | [targets.resolve](../echoagent-python/src/echoagent/targets.py#L52) 区分显式编号、页面和可选的历史回指。[MetricScope](../echoagent-python/src/echoagent/query.py#L375) 记录自然日、比较或采集窗口。[Playback.parse](../echoagent-python/src/echoagent/video/playback.py#L84) 区分显式区间和播放器游标。 | 反馈采集时间和视频时间轴各自解析。只有明确允许的分支可以沿用历史。引文、补答和候选列表仍有各自的语义检查。 |
| 需要谁的权限 | [VideoAccess](../echoagent-python/src/echoagent/targets.py#L72) 区分可读和创作者权限。[Service.check_meta](../echoagent-python/src/echoagent/service.py#L241) 检查视频、记忆和历史依赖。 | 视频分析与转写允许可读权限，指标、反馈和草稿要求创作者权限。原有媒体版本和转写身份复核继续执行。不会缓存一次成功的鉴权结论。 |
| 允许执行哪一批工具 | [native_plan.freeze](../echoagent-python/src/echoagent/native_plan.py#L39) 给出计划。[tool_guard.admit](../echoagent-python/src/echoagent/tool_guard.py#L14) 在分发前检查整批名称、授权、字段、范围及证据引用。 | 普通模式和分步模式共用检查，分步模式还限制顺序。工具会话持有计划副本。整批预检能阻止无效提案触发首个工具，不能回滚已经发生的外部调用。 |
| 返回材料能否用于这次交付 | [constraints](../echoagent-python/src/echoagent/constraints.py#L16) 将结果与原请求比较。[delivery.validate](../echoagent-python/src/echoagent/delivery.py#L284) 校验答案、证据、历史来源和产物引用。[validate_draft](../echoagent-python/src/echoagent/delivery.py#L314) 在提交事务中核对草稿。 | 当前播放点问答允许复用较早的已观看片段，组合材料必须连续覆盖到目标终点。明确指定的范围必须精确匹配。无有效反馈时可以只交付回执。 |
| 中断后从哪里继续 | [Service.execute](../echoagent-python/src/echoagent/service.py#L424) 管理前台与后台容量。[workflow.build](../echoagent-python/src/echoagent/workflow.py#L225) 管理图分支。[Ledger.transition](../echoagent-python/src/echoagent/ledger.py#L364) 和 [Ledger.deliver](../echoagent-python/src/echoagent/ledger.py#L442) 管理持久状态与交付。 | 前台断点和反馈作业使用不同的恢复记录。后台执行期间释放前台槽位，进入处理和返回前台时都需重新通过账本状态检查。 |

## 中断与提交

| 中断位置 | 可以继续的内容 | 必须拒绝的情况 |
| --- | --- | --- |
| 前台只读任务已解析 | [project](../echoagent-python/src/echoagent/checkpoints.py#L50) 只为查数和历史读取保存必要分支与请求输入。恢复时沿用原受理时间和已选条件。 | 指纹不符，或试图从未提交的工具批次恢复。模型对话、访问凭证和整个工具会话不写入图检查点。 |
| 前台已有候选答案 | [verify_decision](../echoagent-python/src/echoagent/checkpoints.py#L75) 在提交事务中核对检查点，按图的规则附上记忆引用，再与待交付答案比较。 | 即使另一份答案自身结构合法，正文、证据或元数据与检查点不同也不能交付。 |
| 反馈任务尚在处理 | [persist](../echoagent-python/src/echoagent/feedback/stores.py#L68) 检查上一版作业、序号、请求、证据编号和数据模式。视频游标可等到续权后再按授权片长计算。 | 任务已取消、写入版本过旧、同一版本试图改写来源，或付费调用结果未知时，不能直接重做。 |
| 反馈结果已保存 | [resume_delivery](../echoagent-python/src/echoagent/feedback/recovery.py#L138) 读取已保存结果和用量。[verify_handoff](../echoagent-python/src/echoagent/feedback/stores.py#L167) 核对本次作业、回执、结果和用量。 | 结果被替换、归属或用量有冲突时不发布。历史报告引用原作业，不为本轮伪造一份新作业。 |
| 私有报告已上传，事务尚未提交 | [verify_staged](../echoagent-python/src/echoagent/objects.py#L25) 核对文件头、正文长度和摘要。事务成功后才让报告可见。 | 内容被换掉、版本变更或权限撤销时，不产生可见报告。未提交的私有文件保留回收标记。 |

**代价与边界**　前台提交时新增一次事务内检查点读取和内容比对。私有报告需要在本地重新编码核验，未额外读取远端对象。校验能识别目标、时间、来源与引用错配，无法单独证明自然语言总结准确。大报告的事务耗时、真实模型效果和多实例并发需要另行测量。

## 验证记录

2026-12-25 在 Python 3.11 环境运行了全部 80 个测试文件。按文件名排序后轮流分成三组，分别通过 510、583、330 项，共 **1,423 项通过**，其中本阶段新增 78 项。三组文件互不重叠，未把单独复跑计入总数。Ruff 静态检查、格式检查和 `pip check` 均通过。

| 用例集 | 验证内容 |
| --- | --- |
| [查数](../echoagent-python/tests/test_phase2_metrics.py) | 规则、普通模型、分步模型的日期与比较，待补答窗口，历史回指和目标冲突。 |
| [工具](../echoagent-python/tests/test_phase2_tools.py) | 未确认的分析重点、草稿半开区间、反馈主题和批次第二项错误。 |
| [范围与恢复](../echoagent-python/tests/test_phase2_scope.py) | 正确格式的错误视频、日期和片段，篡改反馈来源或已保存正文，错配授权，以及暂存文件与待交付报告不符。 |
| [交付](../echoagent-python/tests/test_phase2_delivery.py) | 指标归属、证据编号、转写租户、草稿引用、报告双向引用与无有效反馈时的降级。 |

[本地演示脚本](../echoagent-python/scripts/smoke.py#L39)通过回环 HTTP 和 SSE 验证了查数追问、两日比较、日期缺失与目标冲突时的澄清、反馈报告生成与回读、视频片段分析、草稿预览和跨账号隔离。接口检查与基准的 49 条路由一致。离线切换与回滚检查通过。以上结果不代表 Java 和 Python 的每个业务分支均已等价。

在 `echoagent-python/` 已配置开发依赖的环境中可复验。

```sh
python -m pytest -q tests/test_phase2_*.py
python -m pytest -q
ruff check src tests scripts
ruff format --check src tests scripts
python -m pip check
PYTHONPATH=src python scripts/inspect_routes.py
PYTHONPATH=src python scripts/smoke.py
PYTHONPATH=src python scripts/rehearse_cutover.py
```

本轮使用演示数据、受控模型响应和本地持久化测试，未连接线上模型或生产服务，未进行浏览器和完整 Java 网站联调。上线前应先排空旧任务，再用新任务复验。历史报告保持原样，不对已交付内容做追溯改写。
