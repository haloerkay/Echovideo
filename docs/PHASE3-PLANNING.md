# 第三阶段第四批 · 任务规划与工具参数

2026-12-25，上海时间。接续[上批网站和真实模型评测](PHASE3-MODEL.md)，固定题集不变。代码基于 `ca3757d` 之后的同一工作树，上批已修正提供给 llama.cpp 的澄清问题描述。本批先做只调整 `read_skill` 的模型对照，再单列解析修复合入后的结果。双端网站数据对照见[独立记录](PHASE3-AGENTS.md)。

## 业务结果与评分

- 规则路径的新题正例从 [6/8](phase3-model/rules-phase3.json) 到 [8/8](phase3-planning/rules-phase3.json)，4 个保护场景始终通过。`review-copy` 和 `day-order` 两题由失败转为通过。测试样本用于定位缺陷后，复跑成绩只表示回归通过。
- 规则路径旧题 v8、v9 分别保持 8/9、7/9。`first-scene` 和 `spoken-video` 仍要求澄清。`v9/pair` 的两份证据日期和值均正确，但顺序仍与旧评测断言相反。此题要求“对比”，没有显式要求展示顺序。规则路径继续按时间先后排列。模型路径按任务里提及的日期排列证据。两条路径正文与变化量均按时间先后比较。未更改[既有比较测试](../echoagent-python/tests/test_scenario_runtime.py)和[评测器](../echoagent-python/scripts/evaluate_tasks.py)。
- 网站双端脚本按实际授权、读库、证据和答案存在性评分，仅对明确要求顺序的题目检查顺序。该结果与固定题的严格通过率应分开看。两端均使用同一临时网站和 SQL 数据，Java 使用演示模型，Python 禁用模型。

## 修复的边界

**草稿条数。** “先给我拟两条视频1002的评论草稿，我自己挑，先别发”原先生成 3 条。[草稿解析](../echoagent-python/src/echoagent/draft_plan.py)现在允许数量和输出名词之间出现视频编号，核对前后数量是否一致，不跨任意反馈内容取数。实测目标为 1002，2 条 `COMMENT`，停在 `DRAFT`，没有确认或回执。分步模式限制候选数组的上下限均为 2，普通模型擅自提交 3 条会被宿主拒绝。超限、冲突、含糊数量先澄清。见[17 个专项用例](../echoagent-python/tests/test_phase3_draft_count.py)。

**两天的列举。** [日指标解析](../echoagent-python/src/echoagent/query.py)在识别到两天及“依次”或“按这个顺序”等明确指令时，按提及顺序展示并绑定证据。差额与 `comparedDates` 仍按时间先后计算。单轮和补答遵守同一约束，包含模型主动澄清。没有放宽今天、重复日期、非自然日、冲突视频或权限限制。[日期专项](../echoagent-python/tests/test_phase3_day_order.py)同时使用升序、降序和不等值断言，检查证据与正文。

**大前天。** [首轮双端对照](phase3-agents-before.json)展示了终态成功却读取错误日期的问题。以受理日 12 月 25 日为例，视频 1001 实际查询了 23 日的 2 条，正确结果为 22 日的 0 条。[日期词表](../echoagent-python/src/echoagent/windows.py)现在识别完整相对日期。[指标](../echoagent-python/src/echoagent/query.py)、[反馈采集](../echoagent-python/src/echoagent/feedback/workflow.py)和[按发布时间搜索](../echoagent-python/src/echoagent/native_dialog.py)共用偏移量。遇到“大大前天”等不支持的表达先澄清。搜索“大前天发布的视频昨天的弹幕数”分别使用发布日和统计日，见[发布时间测试](../echoagent-python/tests/test_native_v3_dialog.py)。

## 工具参数对照

[普通模式](../echoagent-python/src/echoagent/native.py)根据本轮已启用的技能生成[参数描述](../echoagent-python/src/echoagent/catalog.py)。初次只给出 `name`，绑定本轮计划允许的名称。启用后若有参考资料，`resource` 必填且只能选取已声明的名称，可选 `offset` 和 `limit`。没有参考资料时不再提供重复启用入口。宿主仍在每次调用前独立检查授权、资源归属和参数，未更改冻结工具目录。分步模式仍由宿主指定当前操作。[专项测试](../echoagent-python/tests/test_phase3_skill_parameters.py)初跑有 2 项失败，修复后覆盖首次启用、分页、无资料、跨运行隔离与伪造参数。

| 同题普通模式 | 旧题 v8、v9 合计 | 新题 phase3 |
| --- | --- | --- |
| 上批兼容修复后 | 11 个无效调用、5 个缺证据、2 个澄清 | 3 个无效调用、3 个缺证据、1 个澄清、1 个由宿主安排报告 |
| 只调整工具参数 | 2 个无效调用、14 个缺证据、2 个澄清 | 5 个缺证据、1 个超时、1 个澄清、1 个由宿主安排报告 |

旧题中 8 题实际执行了 `read_skill`，随后模型直接结束，仍无业务证据。剩余 2 个无效调用是一次同时提交启用和澄清的混合提案，宿主整批拒绝。历史题用量从 18/18 次请求、11,745 个 token 上升到 26/26 次、18,505 个 token。**严格交付仍是 0/18。** 工具参数改动保留，模型继续默认关闭。

[19 轮对话复测](phase3-planning/skill-cpu-chat-guided.json)与[上批兼容修复后](phase3-model/fix-cpu-chat-guided.json)均为 18/19，均有 16 次模型请求。相同的口语视频题超时。回顾仍包含阿澄、蓝伞、灯塔，偏好地点只在相关问题的答案中出现。改写仍照抄第三人称，限制 40 字的第一题含标点 42 字。该自动分数不足以评价真实回答质量。

## 模型复测和保留的失败

**只在隔离副本要求调用工具。** 两组旧题共 18 个正例，严格通过仍为 0，11 次终态超时，2 次任务条件冲突，2 次无效工具调用，2 次澄清，1 次回答无效。未将强制调用设为普通模式的默认行为。观察到的现象不足以支持对所有业务问题强制模型调用工具。

**合入任务解析修复后。** 新题在 CPU 普通模式下严格 0/8、公共交付 1/8。在结构化分步模式下严格 1/8、公共交付 2/8，比[上批](phase3-model/cpu-phase3-structured.json)各少 1 题。`bounded-report` 已完成技能和画面分析，报告步骤提交了没有通过文本校验的澄清，最终为 `INVALID_ANSWER`。`day-order` 从宿主澄清变为进入推理后超时。`only-number` 严格通过，`just-danmaku` 经宿主直接安排分析后通过公共检查。共有 5 次超时（含 `day-order`）。不把单次混合负载下的波动直接归因于代码。

`rules` 为当前规则路径。`skill` 使用上批代码加本轮工具描述，新题在该组里仍走旧解析。`required` 仅在 `skill` 副本上要求提供商按下述条件调用工具。`merged` 使用本轮任务解析与参数约束。`vk` 与 `cpu` 分别是 Vulkan 与 CPU，各模式均保留所有失败题。表中普通工具指宿主没有指定唯一业务动作，`required` 组额外禁止直接回答。严格交付、公共交付及用量分母见[评分口径](PHASE3-MODEL.md#先读懂得分)。

| 文件 | 题集 | 模式 | 正例严格 | 正例公共 | 保护题 | ADAPTER_TIMEOUT | MODEL_UNAVAILABLE | 正例 NEEDS_INPUT | 用量覆盖/请求 | 已报 token | 秒 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| [rules-v8](phase3-planning/rules-v8.json) | v8 | 规则 | 8/9 | 8/9 | 5/5 | 0 | 0 | 1 | 0/0 | — | 1.3 |
| [rules-v9](phase3-planning/rules-v9.json) | v9 | 规则 | 7/9 | 7/9 | 5/5 | 0 | 0 | 1 | 0/0 | — | 1.2 |
| [rules-phase3](phase3-planning/rules-phase3.json) | phase3 | 规则 | 8/8 | 8/8 | 4/4 | 0 | 0 | 0 | 0/0 | — | 1.0 |
| [skill-vk-v8-standard](phase3-planning/skill-vk-v8-standard.json) | v8 | 普通工具 | 0/9 | 0/9 | 5/5 | 0 | 0 | 1 | 14/14 | 9289 | 32.9 |
| [skill-vk-v9-standard](phase3-planning/skill-vk-v9-standard.json) | v9 | 普通工具 | 0/9 | 0/9 | 5/5 | 0 | 0 | 1 | 12/12 | 9216 | 34.1 |
| [skill-cpu-phase3-standard](phase3-planning/skill-cpu-phase3-standard.json) | phase3 | 普通工具 | 0/8 | 1/8 | 4/4 | 1 | 0 | 1 | 10/11 | 6365 | 150.6 |
| [required-vk-v8-standard](phase3-planning/required-vk-v8-standard.json) | v8 | 普通工具 | 0/9 | 0/9 | 5/5 | 6 | 0 | 1 | 10/16 | 4821 | 217.9 |
| [required-vk-v9-standard](phase3-planning/required-vk-v9-standard.json) | v9 | 普通工具 | 0/9 | 0/9 | 5/5 | 5 | 0 | 1 | 10/15 | 7763 | 198.3 |
| [merged-cpu-phase3-standard](phase3-planning/merged-cpu-phase3-standard.json) | phase3 | 普通工具 | 0/8 | 1/8 | 4/4 | 1 | 0 | 0 | 11/12 | 6802 | 160.3 |
| [merged-cpu-phase3-structured](phase3-planning/merged-cpu-phase3-structured.json) | phase3 | 结构化分步 | 1/8 | 2/8 | 4/4 | 5 | 0 | 0 | 7/12 | 3308 | 207.3 |

## 复验

模型、硬件、固定题与计分方式沿用[上批设置](PHASE3-MODEL.md#试验设计)。使用本机 Qwen2.5-1.5B-Instruct Q4_K_M 和 llama.cpp b10400，温度 0，随机种子 17，每组重启。CPU 用 4 线程，Vulkan 使用 RTX 3050 Laptop。部分实验与其他评测、网站或回归并行，耗时不适合用作硬件或吞吐比较。生成失败不从分母剔除。无模型的保护题能说明宿主拒绝了不合法请求。

按[启动命令](PHASE3-MODEL.md#如何复验)运行本地服务。以下命令在 `echoagent-python` 下执行。输出路径由本轮临时生成，脚本先落盘再依照断言结果设置退出码。对单一模式而言，存在失败用例时返回 1。交叉验证现有分数仅需最后两行和 Python 3.11。

```powershell
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
$dest = "build/planning-$([guid]::NewGuid())"
$suite = 'phase3'
uv run --no-project --isolated --python 3.11 --with-requirements requirements.lock python scripts/evaluate_tasks.py --suite $suite --rules-only --output "$dest/rules.json"
uv run --no-project --isolated --python 3.11 --with-requirements requirements.lock python scripts/evaluate_tasks.py --suite $suite --local-port 18477 --model Qwen2.5-1.5B-Instruct --standard-only --output "$dest/standard.json"
$files = Get-ChildItem ../docs/phase3-planning -Filter '*.json' -File | Where-Object { $_.Name -notlike '*-chat-*' } | Select-Object -ExpandProperty FullName
python -X utf8 scripts/summarize_tasks.py @files
```

要跑结构化分步，将 `--standard-only` 换成 `--guided-only --structured` 并更换输出路径。运行实际模型只用合成输入，网站 SQL 对照用独立脚本。

**还原实验变量。** 复现 `skill` 的新题时，在另一个工作目录采用上批解析器，保留本轮的 `catalog.provider_definitions` 与 `Session.available`。两套旧题不包含新修的明确按序列举、跨视频号数量、大前天表达。在 `skill` 副本中复现 `required` 时，只改下述两处，并保留适配器、预算、消息和工具校验。脚本仍用 `--standard-only`。普通组不支持直接从 JSON 的 `structured_guided` 字段识别这项干预，应按文件名前缀区分。

1. 在 [workflow.py](../echoagent-python/src/echoagent/workflow.py) 的规划调用中，仅对末尾普通模式分支计算 `needed = native.plan.kind in guided.GUIDED and guided.next_step(native) is not None`，再调用 `await adapter.invoke(messages, available, required=needed)`。
2. 在 [native_feedback.py](../echoagent-python/src/echoagent/native_feedback.py) 的 `FeedbackRun.plan` 里让规划请求始终传 `required=True`。对反馈材料分析请求不做改动。
