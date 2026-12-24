# EchoAgent Python 原生工具执行

2026-12-24 · 上游基线 `a9fefd49560f81ecfe11364281d4678161daa8b5`。[冻结清单](../echoagent-python/src/echoagent/baseline.json)列出 21 个工具的输入结构、8 个技能的版本与授权表。这里的覆盖指每个工具有可执行的 Python 路径。真实模型的选择质量、整套 Java 案例、付费供应商和网站权限联调仍待验证。

## 启用与回退

配置模型后，在启动前设置 `ECHO_MODEL_FIRST=1`，明确的业务请求可以通过 LangGraph 让模型选工具。默认关闭。关闭后重启，业务请求走原有领域分支，普通对话保留目录搜索。未配置模型时仍走领域分支。该开关不会开放发布，也不会向模型提供网站令牌。

例如“视频1001昨天和前天的弹幕数分别是多少”。主机按受理时的上海日期确定两个业务日。首轮模型只看到 `read_skill` 和 `ask_clarification`，启用 `video-metrics` 后才看得到 `query_video_metrics`。模型可以同时查两天。返回给模型的回执按调用顺序排列，模型路径保留提问顺序的证据编号，差值按较晚日期减去较早日期计算。少查一天、替换视频、直接编造数字都无法通过交付检查。

[路由](../echoagent-python/src/echoagent/workflow.py#L48-L96)与[条件提取](../echoagent-python/src/echoagent/native_plan.py#L36)保留 FAQ、显式偏好、澄清回复和已有查数回执的直接处理。视频冲突、暂不支持的时间表达等交给原领域逻辑。自然语言路由仍依赖规则，不保证任意表达都能识别。启用前应确认所选供应商可以接收当前请求及相关业务材料。普通对话的偏好分享仍由独立配置控制。

## 普通对话的历史范围

[dialogue.project](../echoagent-python/src/echoagent/dialogue.py) 只会为明确追问或澄清回复回溯同一用户、同一会话中相邻且有引用关系的普通问答，最多 4 组，序列化后最多 6000 个 UTF-8 字节。最近一组过长时带有节选标记。视频上下文、业务证据和关联个人记忆的记录不作为这种历史传给模型。旧策略的任务按旧窗口恢复。

“请逐字复述上一轮的回答”由 [dialogue.repeat](../echoagent-python/src/echoagent/dialogue.py) 读取符合条件的上轮普通回答。若上轮不符合条件，助手会询问要继续的话题。涉及网站数据的追问仍走业务授权与证据校验。

## 澄清和追问

[条件解析](../echoagent-python/src/echoagent/native_dialog.py#L117)使用当前页和同会话紧邻的可见回合。上轮为 `NEEDS_INPUT` 时，回复需携带原 `sessionId` 和 `replyToRunId`。在演示账号中可依次试以下对话。

- “视频1001” → “比较这两天的弹幕数” → “昨天和前天”。前两轮依次确认动作和两个具体业务日。没有确定日期时不会自行比较。
- “查《小鸭》昨天有多少弹幕” → “第二条，改查前天”。只接受实际展示的候选，选定后再检查权限。替换日期时使用新日期，未改动的“昨天”按发起选择时的上海业务日计算。
- “查我上周发布的视频昨天的弹幕数” → “第一条”。上周限制目录的发布日期，昨天限制留存弹幕日期。标题、发布日期的目录筛选走主机，模型不能重排已冻结的选择。
- “给我灵感”后明确追问“继续说说”。配置模型时，普通聊天仅回传上轮纯对话的有限片段，排除带资源授权、证据或记忆引用的回合。普通澄清可带回上次问题。独立新问题不附带上次对话。请勿在对话中提供凭证。

`ECHO_LIVE_CHAT=1` 与 `ECHO_MODEL_STREAM=1` 同时开启时，无页面上下文、无偏好、无追问的简单问候和少数日常请求可进入无工具实时输出。实时内容可能早于最终校验，遇到终态失败时以失败为准。业务交付使用已核验的证据，普通聊天的虚假发布回执、索密、伪造报告链接等由[文本检查](../echoagent-python/src/echoagent/native_dialog.py#L44)拦截常见表述。规则无法覆盖所有语言变体。

## 工具与约束

| 技能或入口 | 可执行工具 | 主机约束 |
|---|---|---|
| 通用 | `read_skill`、`ask_clarification` | 每次单独调用。参考资料需先启用技能，只允许已声明的名字，按 Unicode 码点分页 |
| resource-discovery | `search_my_videos`、`read_history`、`read_report`、`read_result`、`search_feedback` | 目录候选不扩大权限。历史限制在同会话，报告绑定最近一个匹配的已交付报告。原文检索需用本轮返回的引用 |
| video-metrics | `query_video_metrics` | 只查冻结的已结束日期，最多比较两天。保留零值回执 |
| danmaku-analysis | `query_danmaku` | 默认七天汇总使用固定起止时间，模型不能替换为播放位置 |
| video-content | `analyze_video_content`、`read_video_transcript`、`create_video_report` | 绑定视频、播放区间和可用版本。报告只接受本轮视频证据。转写使用已发布材料 |
| audience-report、comment-analysis、danmaku-analysis | `analyze_feedback`、`analyze_comments`、`analyze_danmaku`、`prepare_feedback_materials`、`generate_feedback_report`、`create_feedback_report` | 复用一份已验证快照，按冻结来源选择。材料、逐来源证据、整份分析分别核对。视频降级仅限已知供应商故障 |
| smart-comment、smart-danmaku | `prepare_comment_draft`、`prepare_danmaku_draft`、`prepare_creator_interactions` | 草稿需本轮同视频证据。基于反馈时再查反馈和逐条主题。兼容入口仅处理纯视频草稿 |

每次调用看到的工具是任务范围和技能授权的交集。普通闲聊只开放本人目录搜索。草稿走[共享预览事务](../echoagent-python/src/echoagent/interaction.py#L185-L215)，[确认接口](../echoagent-python/src/echoagent/interaction.py#L237-L290)独立鉴权，模型工具中没有发送或确认入口。

## 有限纠错

[参数准入](../echoagent-python/src/echoagent/catalog.py#L173)与[失败反馈](../echoagent-python/src/echoagent/native.py#L188-L269)参照原版 [AgentRuntime](../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/AgentRuntime.java#L320-L367) 和 [ToolDispatcher.failureFeedback](../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/ToolDispatcher.java#L178-L186)。

- 参数不符合声明或批中存在重复调用时，整批不执行。按原调用 ID 返回声明字段路径和错误类别，丢弃被拒参数值。模型每轮任务最多修正两次，每次新请求都计入预算。
- 对目录、留存弹幕和汇总查询的明确临时错误或超时，保留成功成员，反馈失败项。模型可以重新提出失败的只读调用，同一组参数第三次失败停止。已经成功的调用被重复提出时以 `NO_PROGRESS` 停止。
- 缺失授权、未知工具、跨轮证据、取消、无效回执和付费结果不确定均不进入纠错。工具启动及结束由服务记录。反馈等待续权时沿用原作业绑定的视频，不重新搜索或按最新列表改选。

## 运行和恢复边界

- [参数检查](../echoagent-python/src/echoagent/catalog.py#L111)根据冻结清单检查嵌套对象、数组、枚举、日期和数值范围，拒绝重复字段、调用 ID 冲突和额外参数。[任务检查](../echoagent-python/src/echoagent/native.py#L134-L186)在整批通过后才提交。每批最多 4 个调用，目录、按日指标和结果分页可并发。评论和弹幕共用快照时按序准备。其他工具单独调用。规划最多 8 轮，仍受服务的模型预算和任务截止时间约束。
- [模型和工具节点](../echoagent-python/src/echoagent/workflow.py#L114-L163)在调用前后核对任务状态及实时权限。成功读操作按原 ID 与顺序返回，直接交付型工具结束循环。查询、历史和报告由主机根据证据生成最终内容。取消后不再调度下一批，已在执行的远程调用仍可能计费。
- [反馈等待任务](../echoagent-python/src/echoagent/native_feedback.py#L102)在 `WAITING_OPERATION` 内执行。授权过期且没有未决付费调用时，允许用户续权。续权后从已保存的领域步骤与快照继续，累计规划与分析用量。原生规划上下文只存在本轮内存中，不持久化模型的工具对话。进程崩溃时无法确认结果的调用停止，避免猜测成功或重复付费。
- 技能名称、资源名与授权范围对照 [ReadSkillTool](../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/ReadSkillTool.java#L26-L48)。本地使用[简短中文指引](../echoagent-python/src/echoagent/catalog.py#L15-L42)，不复制上游内部提示词。批处理参考 [ToolBatchExecutor](../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/ToolBatchExecutor.java#L40-L75)，报告引用参考 [CreateFeedbackReportTool](../EchoVideo/agent/src/main/java/com/tianmu/agent/tool/builtin/CreateFeedbackReportTool.java#L21-L67)。当前未实现 Java 全套策略热加载、任意历史分析 UUID 复用或跨进程重放模型批次。历史检索与当前反馈分析仍有不同的可用工具范围。

## 离线复核

在 `echoagent-python/` 执行下列命令。测试使用内存数据库、演示素材和 HTTPX 模拟模型。没有外部发布、正式数据或真实模型调用。

```sh
.venv/bin/python -m pytest -q tests/test_native_v3_dialog.py tests/test_native_tools.py tests/test_model_memory.py tests/test_business.py tests/test_feedback_workflow.py
```

[原生路径](../echoagent-python/tests/test_native_tools.py)和[对话与纠错](../echoagent-python/tests/test_native_v3_dialog.py)覆盖整批拒绝、日期与视频绑定、候选选择、历史可见性、虚假回执、来源绑定、报告回读、草稿预览、取消和补授权恢复。测试数量与上游场景数独立统计。
