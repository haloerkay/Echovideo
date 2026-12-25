# Python 运行追踪与 Trace Studio

[第九轮](ROUND9.md)增加 `model.finish_reason`。仅保留服务返回的有限类别，不记录自由文本。截断时即使收到形似完整的参数，也会停止本次执行。若有用量回执，已报告的用量仍计入预算。缺少该字段不表示请求成功。

[第八轮](ROUND8.md)可用 `model.expected_tool`、`model.selected_tools`、`model.validation`、`model.issues` 区分当前允许的步骤、模型提案、准入和错误类别。实际执行另看工具跨度，交付另看证据和产物。主机预读技能没有模型调用。字段由 [trace_metrics.model_attributes](../echoagent-python/src/echoagent/trace_metrics.py) 导出，不记录提案参数。

[第七轮补强](ROUND7-INTEGRATION.md)在普通问答的元数据中增加 `responsePlan`，以数字、布尔值及状态记录格式约束和可见长度。条目数需要人工确认。模型评测分开统计分类、工具提案、准入和执行，失败交付的 `tools` 可能为空。请结合工具执行记录判断。

从助手回复进入「查看过程」，可以检查该次运行的模型调用、工具执行、技能和用量。演示服务未配置模型时，询问“查询视频1001昨天的弹幕数”会看到规则查询的完成记录。没有发生模型调用时，用量应保持未提供。

## 页面如何读数据

| 页面关注点 | 源码依据 | Python 处理 |
| --- | --- | --- |
| 调用图与用量 | [页面解析](../EchoVideo/front/src/trace/trace-data.mjs#L80-L145)、[统计侧栏](../EchoVideo/front/src/trace/trace-inspector.mjs#L31-L67) | [telemetry.render](../echoagent-python/src/echoagent/telemetry.py#L91) 提供 `node.type`、`span.type`、`node.status`，将运行、模型和工具状态分开。原生工具调用使用持久化的调用编号去重。成功读取的技能显示已校验的名称 |
| 模型等待时间 | [Java 流式返回](../EchoVideo/agent/src/main/java/com/tianmu/agent/model/deepseek/NativeSseResponse.java#L38)、[Python 模型适配](../echoagent-python/src/echoagent/model.py#L45) | 请求开始到收到首个非空推理片段、文本片段或工具名及参数片段为首段等待时间。该计时不含发送前的数据库写入。非流式请求不估算首段时间 |
| 节点详情 | [页面读取](../EchoVideo/front/src/views/trace/TraceWorkspace.vue#L203-L217)、[Java 详情结构](../EchoVideo/agent/src/main/java/com/tianmu/agent/harness/trace/TraceDetails.java#L74-L100) | [详情回执](../echoagent-python/src/echoagent/telemetry.py#L26-L89) 通过 `detail.output_ref` 引用，响应使用 `state`、`value` 封装。校验运行、节点、方向、字节数和内容摘要。兼容上一版根节点的未封装回执 |
| 历史记录导出 | [Java TraceRecord](../EchoVideo/agent/src/main/java/com/tianmu/agent/harness/trace/TraceRecord.java#L8)、[Python record](../echoagent-python/src/echoagent/telemetry.py#L227) | 保留独立的运行状态和节点结果，工具输出、内容字段提供可查的元数据引用。访问运行记录、分析记录和详情时均重新加载授权范围，跨账号无权读取 |

## 如何理解统计

普通追问的运行属性增加 `chatMode`（选择模式）、`chatPairs`（近期或聚焦的对数）、`chatSummaryPairs`（较早节选的条数）和 `chatBytes`（序列化历史的 UTF-8 字节数）。`COMPACT` 表示即时节选，`STORY` 表示保留一条故事开篇请求，`DIGEST` 和 `DIGEST_REUSED` 分别表示写入或复用已核验的会话节选。这里不计入本轮用户输入、偏好和系统提示词。详见[上下文选择](ROUND7.md#长对话)。

- `MEASURED` 表示记录了原生工具开始与结束。规则路径的 `COMPLETION_ONLY` 来自已有完成事件，时间线按单点显示。零时长仅表示没有独立的起始时间，不能用于计算工具性能。
- [用量统计](../echoagent-python/src/echoagent/trace_metrics.py#L32) 仅累加同时上报输入和输出 token 的调用。只返回总量的调用仍可单独查看，汇总会标为不完整。预算预留量没有参与输入和输出的拆分。缓存命中、未命中数按提供方实际上报显示。
- 模型选中某工具与工具执行成功是两条独立记录。选择记录仅包含清单内的名称。正在运行的调用没有完成回执。单个运行超过 2,000 个节点会拒绝展示，避免截断后按完整结果统计。

## 已知差距

Python 详情仅提供执行元数据，`COMPLETE` 指这份元数据完整。不会返回用户输入、原始提示词、模型原文、推理内容、工具实参或业务正文。没有复刻 Java 可选的原始内容采集和来源保护对象存储，也没有实现 Kafka 投递和 ClickHouse 历史归档。未记录的历史首段时间、技能名、上下文组装明细、提示词版本、压缩分支和反馈阶段依赖关系保持缺失。没有把独立后台工作器的用量归入前台请求。

## 复核

在已安装依赖的 Python 虚拟环境中执行。Node.js 可用时，测试会直接加载仓库中的 Vue 追踪解析、卡片和侧栏模块。无需外部模型密钥。

```sh
cd echoagent-python
python -m pytest -q tests/test_trace_v5.py
```

[测试](../echoagent-python/tests/test_trace_v5.py) 覆盖模拟提供方返回的 3 次模型调用、2 次工具调用、1 次技能读取，也核对详情内容摘要、错误引用、跨账号访问、重启、撤权、流式计时与失败节点状态。该样本用于验证页面与服务的数据契约。
