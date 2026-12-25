# 第八轮业务结果对照

本轮重点检查两个容易被成功状态掩盖的问题。不同日期能否查到不同数字，选择同名视频或回看旧报告后能否继续约束在同一视频、窗口和来源内。以下实验仅使用合成数据和隔离实例。所有比例分别计数，不据此推算整个 Agent 的复刻率。

## 本轮代码变化

- [时间绑定](../echoagent-python/src/echoagent/windows.py#L73)支持中文月日、同月省略、跨年、短横线和斜线月日、点分日期区间、本周已结束的指定星期。“本周一共”按本周统计。单日查询仍要求最近 30 天内已经结束的自然日，区间使用上海时间左闭右开。未解析的日期、模糊时间、钟点残片和冲突范围会触发澄清。原版参照为 [TaskTimeText](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/TaskTimeText.java#L275)。
- [排除来源](../echoagent-python/src/echoagent/feedback/scope.py#L71)会一起去掉被排除来源的日期修饰词，包括带时分的区间。“所有来源”“评论弹幕全部一起看”沿用默认七天，“不限时间”“全部历史”才显式请求全历史。与[明确标注的播放区间](../echoagent-python/src/echoagent/video/playback.py#L35)共存时，播放秒数不参与采集日期解析。
- [选片补答](../echoagent-python/src/echoagent/native_dialog.py#L147)在候选澄清时记录上海时间，按首次提问的时间绑定单一相对区间。选片时明确改查短日期会覆盖原来的单日或滚动窗口，不改新任务的运行期限。[指标补答](../echoagent-python/src/echoagent/query.py#L415)遇到与待补答视频冲突的页面时先澄清。
- [历史回读](../echoagent-python/src/echoagent/history.py#L41)先按用户明确指定或页面给出的视频筛选，再找本会话可检索范围内最近的成功结果。选中后仍通过 [authorized_source](../echoagent-python/src/echoagent/history.py#L184) 校验权限和证据依赖。不会在权限失败后自动回退到其他报告。

## 实验边界

1. [日历对照](../echoagent-python/scripts/compare_snapshot.py#L71)在固定的 2026-01-08 业务日编译仓库内未改动的 Java 时间解析类，比较 18 个样例的单日、首尾日期或拒绝结果。未识别和主动拒绝分开记录。
2. [日指标](../echoagent-python/scripts/compare_snapshot.py#L128)使用全新的 MySQL。如实读取 [BusinessMetrics.query](../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/BusinessMetrics.java#L132) 的两个日期值，并投影到 Java Agent 只读的 [demo_video_metric](../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/business/DemoMysqlBusinessQueryAdapter.java#L42)。Java Agent 使用 demo,persistent 配置，Python 使用业务桥，双方的身份、存储、数据来源标记本就不同。每轮校验会话轮次、SSE 连续性、唯一 DONE、终态、证据归属及自然日、视频、指标、值、时区、完整性。澄清轮要求没有指标证据。
3. [区间和报告](../echoagent-python/scripts/compare_snapshot.py#L213)以网站 Java 的 [BusinessDanmakuAnalysis.query](../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/BusinessDanmakuAnalysis.java#L34) 和 [BusinessFeedbackSnapshot.export](../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/BusinessFeedbackSnapshot.java#L29) 为基准。Java JDBC 读库，桥接测试程序仅提供回环 HTTP 和合成认证，Python 通过实际应用路由取证。这个实验不衡量 Java Agent 的报告措辞、语义聚类或模型效果。

## 2026-12-25 运行结果

[同一组业务数据的逐轮记录](round8-snapshot.json)使用 Corretto 17.0.21.1、MySQL 8.4.2 和本地 Java Agent 0.7.0-SNAPSHOT 包。当天上海时间 12 月 24 日为昨天，12 月 23 日为前天。

| 检查项 | 结果 | 解释 |
| --- | --- | --- |
| 固定日期短语 | 18/18 一致 | 7 个单日、7 个区间、4 个拒绝 |
| 6 组会话、12 轮业务预期 | Python 12/12，Java Agent 7/12 | 10 轮有日指标，另 2 轮预期澄清。两端都满足这 2 轮澄清 |
| 12 月 24 日自然日区间 | 12/12 桶逐位置相等 | 视频 1001 共 4 条、2 位发送者。第 0、1、11 桶分别为 2、1、1，其余为 0 |
| 报告及历史回读 | 3/3 来源组合通过 | 仅评论 5 行，仅弹幕 4 行，两者合计 9 行。逐组核对原文 ID、计数、历史运行、证据、报告引用、时间戳和截止日 |
| 合法零值 | 视频 1004 为 0 | 独立于 12 轮会话，网站 JDBC 日指标与 Python 回执一致 |

两个非零日值揭示了同一数字的演示夹具容易遗漏的差异。Java Agent 在补全视频编号后追问 12 月 23 日，仍返回 12 月 24 日的 4 条。更正无效日期后追问昨天，仍返回 12 月 23 日的 2 条。Python 分别返回 2 条和 4 条。另 3 个分歧是 Java Agent 对“那前天呢”和“12/23”要求澄清，以及对“12-24”返回成功却没有日指标证据。日历类给出相同结果不保证整个对话运行链路相同。

[原有 8 组 35 轮独立 demo 对照](round8-turns.json)沿用原脚本与断言。Python 按独立预期通过 35/35。以下各项与第七轮补强记录一致。

| 比较维度 | 两端一致 |
| --- | --- |
| 终态、错误码和交付形式 | 30/35 |
| 是否显式补答 | 34/35 |
| 至少一端给出任务类型 | 10/31 |
| 两端均有可比较的业务回执 | 8/11 |
| 至少一端有领域工具 | 9/16 |
| 包含内部工具的完整名称列表 | 0/33 |

[逐轮回执](round8-turns.json)中五个终态差异如下。每个序号只在所属对话组内有效。最后两轮相互依赖，不能当成两次独立的准确率测试。

| 对话和轮次 | 用户要求 | Java Agent | Python |
| --- | --- | --- | --- |
| metric 2 | 那前天呢？ | 请求补充 | 给出日指标 |
| sources 2 | 分析这条视频昨天的弹幕 | 请求补充 | 返回分析 |
| sources 4 | 查看上次报告 | 请求补充 | 给出历史回读结果 |
| choose 1 | 查数后只按评论写一条弹幕草稿 | INVALID_EVIDENCE | 请用户选择一项 |
| choose 2 | 第二项 | 请求补充 | 按已选任务提供草稿 |

35 轮中还有 4 轮只有 Python 有回执，其中一次历史回读在旧脚本中没有对应的可比较结构。双方都有业务回执的 3 个分歧包括上述两次日期错位及一次未指定报告日期时的默认窗口。后者由 Java demo 从 1970 年开始采集，Python 维持默认最近七天。工具列表刻画内部调用方式，不单独作为业务成败依据。这些差异及未接入真实模型、未使用线上数据的限制仍然存在。

[新增专项测试](../echoagent-python/tests/test_parity_v8.py)共 93 项，与原有窗口、播放、治理、草稿、来源、历史、业务、原生工具、对话及保留集等 11 个测试文件合跑 366 项全部通过。专项还验证了同一会话拥有多条不同视频报告时按目标回读，以及排除带日期区间的来源时不会反向切换为只导出该来源。

## 复核方法

已在本次独立环境实跑。复核脚本不接受现有数据库地址、服务地址或账号。完整运行需要 JDK 17、MySQL 8.4 的服务端与客户端、[编译桥接探针所列依赖](../echoagent-python/scripts/bridgecheck/check.py#L25)、按仓库源码打包的 Java Agent 和已安装本项目依赖的 Python 环境。以下示例在仓库根目录执行，环境变量均指向本机安装目录，输出路径需为新文件。

```sh
mvn -B -ntp -f EchoVideo/agent/pom.xml -DskipTests package
cd echoagent-python
python scripts/compare_snapshot.py --jdk-home "$JAVA_HOME" --calendar-only --output calendar-check.json
python scripts/compare_snapshot.py --jdk-home "$JAVA_HOME" --mysql-home "$MYSQL_HOME" \
  --maven-repo "$HOME/.m2/repository" \
  --jar ../EchoVideo/agent/target/operations-agent-0.7.0-SNAPSHOT.jar --output snapshot-check.json
python -m pytest -q tests/test_parity_v8.py
```

`compare_snapshot.py` 在本地新建临时数据库和两个回环 Java 服务。隔离数据目录随退出清理。跨上海零点时脚本拒绝混合两天结果。不能将静态材料中的日期当作下次运行的固定日期。原 35 轮对照沿用[第七轮的独立 demo 命令](ROUND7.md#L91)，使用新目录和新输出文件。
