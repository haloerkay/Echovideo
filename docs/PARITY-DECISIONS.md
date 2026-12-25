# 第 1 轮 · Java 与 Python 行为差异裁决账本

基线为 `3820a0b` 中的[逐轮记录](main-turns.json)，运行代码为 `933f92c`，受理日为上海时间 2026-12-25。Java 使用 `demo` 脚本模型，Python 使用内存演示与规则路径。两端独立保留各自会话。下文为本轮提交审核的建议口径，不改变生产行为、原始分数或旧题。

## 先区分两个分母

[对照程序](../echoagent-python/scripts/compare_turns.py#L236-L264)把状态、错误码和结束原因作为一个三元组比较。8 个会话中 **30/35** 轮相同，5 轮不同。只有两端都返回非空且可识别的回执才比较业务字段，**8/11** 轮相同，3 轮不同。其余 24 轮没有可比回执，不能算成回执相同或错误。三处回执差异都出现在两端终态相同的轮次。后续的 `choose/2` 依赖 `choose/1`，这 8 条记录不能当成 8 个独立缺陷。

每项只给一个主分类。判定先看用户的显式约束、权限与可独立核对的业务事实，再看路径是否一致。

| 主分类 | 裁决条件 | 本批记录 |
| --- | --- | --- |
| `PYTHON_BUG` | Python 违反已确定的业务约束。必须补失败测试并修正 | 0。限这 8 项，不能外推至整个 Agent |
| `JAVA_LEGACY_BUG` | Java 在本次受测配置与明确业务事实冲突。保留 Python 的正确行为 | R1、R2 |
| `POLICY_DECISION` | 第 2 轮批准的产品策略差异，复验时保留两端原始记录 | T4、R3 |
| `ENHANCEMENT` | Python 在条件明确且有授权时多完成一步。保留能力，并验证其限制 | T1、T2、T3、T5 |

## 五处终态差异

### T1 · [metric/2](main-turns.json#L57-L99) · `ENHANCEMENT`

上一轮查 1001 昨天的弹幕数，本轮问“那前天呢？”。Java 进入 `NEEDS_INPUT`，再次索要视频及日期。Python 调用 `query_video_metrics`，成功返回 1001 在 12 月 23 日的日值。

**裁决与复验。** 保留单一目标的省略追问。只继承经复核的目标和指标，本轮明确日期覆盖前值。按[单日条件](../echoagent-python/src/echoagent/query.py#L451)和[同站读数](PHASE3-AGENTS.md)检查昨天 4 条、前天 2 条，后者必须有本轮读取与证据。冲突目标先澄清，撤权后不得读数。演示数据两天都是 128，只看数字不足以判定。

### T2 · [sources/2](main-turns.json#L683-L726) · `ENHANCEMENT`

上一轮分析 1001 昨天的评论，本轮改问“分析这条视频昨天的弹幕”。Java 请求补充。Python 解析“这条视频”，调用 `analyze_feedback` 和 `read_result`，交付反馈回执。

**裁决与复验。** 保留明确换来源。根据[上轮视频校验](../echoagent-python/src/echoagent/query.py#L159)复核唯一目标与权限。断言视频 1001、采集区间为上海时间 12 月 24 日零点至 25 日零点、来源集合严格等于 `[DANMAKU]`。不得混入上一轮评论。补充页面换片、来源矛盾及撤权反例，验证实际业务请求和交付材料。

### T3 · [sources/4](main-turns.json#L783-L818) · `ENHANCEMENT`

上一轮已交付只含评论的反馈报告，本轮问“查看上次报告”。Java 请求补充，Python 仅调用 `read_report` 并成功。对照脚本对这种[未归一化的回执](../echoagent-python/scripts/compare_turns.py#L66-L80)记录 `[null]`，单凭成功状态不能证明读对了报告。

**裁决与复验。** 允许在当前会话回读最近匹配报告，按[原请求与来源授权](../echoagent-python/src/echoagent/history.py#L365)逐项验证原运行、证据、产物 ID、版本和时间窗口。不得生成新报告或沿用本次默认日期。用[报告专项](../echoagent-python/tests/test_phase3_reports.py)检查反馈与视频报告交错、原回执损坏及撤权。失效时不能静默替换成其他报告。

### T4 · [choose/1](main-turns.json#L819-L850) · `POLICY_DECISION`

请求先查 1001 昨天的弹幕数，再只根据昨天的评论写一条弹幕草稿。Java 进入 `creator.draft` 后以 `FAILED / INVALID_EVIDENCE / ERROR` 结束。Python 在[拆分与选择](../echoagent-python/src/echoagent/planning.py#L119-L177)时返回 `NEEDS_INPUT`，列出两项，未调用工具。该记录无法证明 Java 已能顺序执行两项任务，也不能认定 Python 已完成用户的全部要求。

**第 2 轮已批准。** 现有模式固定为每次只选一个独立目标。复验首轮必须无取材、无草稿、无发布，补答只能执行获选目标。离线 `PlanProposal` 可描述有序步骤和依赖，在线仍不自动串行。引入执行开关前须定义各步依赖、取消、计费及部分失败的展示。查数结果不得替代评论依据，生成草稿始终不包含发布授权。见[独立任务选择测试](../echoagent-python/tests/test_guard_planning_v7.py#L100)。

### T5 · [choose/2](main-turns.json#L851-L901) · `ENHANCEMENT`

用户回复“第二项”。[脚本](../echoagent-python/scripts/compare_turns.py#L83-L90)只有在前一轮要求补答时才传 `replyToRunId`。Java 上轮失败，本轮没有绑定选择，因而进入澄清。Python 已提供选项，本轮显式关联后成功调用 `prepare_danmaku_draft`。这也是显式补答方式唯一不一致的轮次。

**裁决与复验。** 保留[按序号选任务](../echoagent-python/src/echoagent/planning.py#L196)，只在同账号、同会话、正确待补答运行下生效。期望 1001 昨日反馈来源仅为 `COMMENT`，输出恰好 1 条 `DANMAKU`、状态 `DRAFT`，不执行首项日指标，不调用发布桥。该记录还含 `[0,31000)` 毫秒片段回执，[现行草稿约束](../echoagent-python/src/echoagent/draft_plan.py#L55-L83)要求视频依据。显式禁止读画面时须先澄清。条数、主题绑定、落点和未发布需由[预览专项](PHASE3-DRAFTS.md)及同站测试另行验证，35 轮记录未存草稿正文和发布桥计数。

## 三处业务回执差异

### R1 · [clarify/3](main-turns.json#L291-L344) · `JAVA_LEGACY_BUG`

“昨天有多少条弹幕？”补答“视频1001”后，用户明确问“那2026-12-23呢？”。两端都成功，Java 回执仍是 12 月 24 日，Python 为 12 月 23 日。按显式日期裁决，Python 保持 23 日。复验应见 24 日的 4 条变为 23 日的 2 条，应使用本轮新回执。

### R2 · [correct/3](main-turns.json#L430-L483) · `JAVA_LEGACY_BUG`

先问不存在的 2025-02-30，经补答改成 2026-12-23，再问“那昨天呢？”。两端都成功，Java 沿用 23 日，Python 根据本轮上海受理日改为 24 日。保留 Python 处理。复验应见 23 日的 2 条变为 24 日的 4 条，不能复用原补答日期。

R1、R2 的演示值均为 128。独立的[第八轮 JDBC 非等值复验](ROUND8-PARITY.md#L18-L30)复现两个方向的日期偏移。应同时断言视频、日期、指标、数值、时区和完成标志。归因限已复现的 Java 路径，尚不能认定所有生产模型均有该问题。

### R3 · [sources/3](main-turns.json#L727-L782) · `POLICY_DECISION`

“给视频1001出观众反馈报告，只看评论，排除弹幕”没有指定日期。两端均以 `TOOL_DELIVERY` 成功，来源都只有 `COMMENT`。真正的差异是默认采集范围。两端请求先后受理，截止时间相差 24 秒，不能只比较时间字符串。

| 实现 | 本次实际窗口，上海时间，左闭右开 | 原因 |
| --- | --- | --- |
| Java | 1970-01-01 00:00:00 至 2026-12-25 22:57:58 | [原版规则](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/DanmakuReportTask.java#L52)及 [AI First 规划](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/AiFirstTaskPlanner.java#L326)对缺省时间使用[全量起点](../EchoVideo/agent/src/main/java/com/tianmu/agent/core/DanmakuTypes.java#L11-L20) |
| Python | 2026-12-18 22:58:22 至 2026-12-25 22:58:22 | [新分析窗口](../echoagent-python/src/echoagent/feedback/workflow.py#L108-L155)默认从受理时刻向前滚动七天。历史查询不自动套用此默认值 |

**第 2 轮已批准。** 保留 Python 当前七天默认值，以上海时区的受理时刻为终点，左闭右开。新分析的答案和报告须展示实际范围，历史回读沿用原始窗口。显式区间都优先，无法解析的日期不能降级到默认范围。复验时冻结同一受理时刻，设置七天边界前、边界上和截止时刻三条评论，分别核查载入行、回执窗口、引用和历史回读。R3 计为获批差异，保留原始不一致计数。见[范围展示测试](../echoagent-python/tests/test_window_display.py)。

## 复核与剩余缺口

在仓库根目录，使用未关闭断言的 Python 3 运行下列只读检查，可从既有记录还原分母和差异键。此检查只用于审查归档。后续新版本应按上述业务预期逐项裁决，不能强制新结果继续保留这 8 个差异。

```python
from pathlib import Path
import json

rows = json.loads(Path("docs/main-turns.json").read_bytes())
def key(r):
    return (r["case"], r["turn"])

def comparable(r):
    return all(r[t]["receipts"] and None not in r[t]["receipts"] for t in ("java", "python"))

def mismatches(items, field):
    return [key(r) for r in items if r["java"][field] != r["python"][field]]

assert len(rows) == len(set(map(key, rows))) == 35
assert len({r["case"] for r in rows}) == 8
assert mismatches(rows, "result") == [
    ("metric", 2), ("sources", 2), ("sources", 4), ("choose", 1), ("choose", 2)
]
assert mismatches(rows, "reply") == [("choose", 2)]
pairs = list(filter(comparable, rows))
assert len(pairs) == 11
assert mismatches(pairs, "receipts") == [("clarify", 3), ("correct", 3), ("sources", 3)]
print("8 sessions, 35 turns, 5 terminal differences, 3 scope differences in 11 pairs")
```

- **复跑配置。** 参见[两端复跑步骤](PARITY.md#复跑多轮对照)。每次新建输出，记录提交、日期、模型及开关。历史档案保持原样。Java 脚本、Python 规则和后续同一真实模型的结果分列。
- **同站 A4 与 A5。** [第 4 轮同站复核](PHASE4-AUTONOMOUS-R4.md)已覆盖报告和预览。继续验证 Java 代表性分析管线的 JSON 回读，以及生产配置下的媒体版本隔离。
- **兼容性验收。** 逐项登记接口字段、SSE 及恢复语义。历史数据切换、在途任务、单写者保护和回退按[迁移清单](echoagent-python/07-migration.md)另验。以上 8 项裁决不证明 M6 可上线。

## 第 4 轮补充裁决（已批准）

以下决定独立于上面的 35 轮账本，不改变其分母。

| 范围 | 归类 | 处理口径与复核证据 |
| --- | --- | --- |
| A5 媒体换版 | `JAVA_LEGACY_BUG` | [同站预览补测](phase3-planning/blind-v1/site-a5-tools-round4.json)中，Java 使用 `demo,business,deepseek`、规则准备与回环协议桩。换版后原运行、证据和草稿预览共 10 个端点均返回 200，Python 均返回 409。旧草稿依赖旧画面，继续拒绝跨版本回读。此分类限于已复现的配置。 |
| 视频级评论未指定位置 | `POLICY_DECISION` | 仅在没有位置约束时允许 `opening_frame=True` 读取 0 ms 首帧，标明依据，片段、整片和音轨读取均为 0。明确位置和模糊位置仍分别核验与澄清。 |
| `feedback-07` 文字来源与画面 | `POLICY_DECISION` | “仅看评论，结合画面”排除弹幕，同时允许核验过的画面。“不看画面”或“仅文字”与“结合画面”同时出现时必须先澄清。第 5 轮仅登记此决定，保留冻结题集、第四轮评分及现有执行逻辑，后续分别增加两类测试。 |
