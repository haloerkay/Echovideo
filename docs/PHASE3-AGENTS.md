# 第三阶段 · 两个 Agent 共用网站和日指标

2026-12-25，上海时间。[首次结果](phase3-agents-before.json)覆盖 7 组、每端 11 轮。提问“查询视频1001大前天的弹幕数”时，Python 首测状态为 `SUCCEEDED`，实际却读取前天的 2 条，正确值为 0 条。此前演示账号固定返回的单一数字容易掩盖此类日期错误。

## 两次实测

| 实现 | [修复前](phase3-agents-before.json) | [修复后](phase3-agents.json) | 每次实际日指标请求 |
| --- | ---: | ---: | ---: |
| Python Agent | 10/11 | 11/11 | 13 |
| Java Agent，脚本模型 | 2/11 | 2/11 | 2 |

两份报告的题目、SQL 结果、JAR 摘要和 Java 逐轮记录相同。Python 只有 `zero.1` 的实际读取日期、回执和判定变化。修复前查询 12 月 23 日并得到 2 条，修复后查询 12 月 22 日并得到 0 条。两次终态都是成功。现有[日期识别](../echoagent-python/src/echoagent/windows.py)按完整时间词解析，由[指标逻辑](../echoagent-python/src/echoagent/query.py)按上海日期计算。在两次试验之间，探针还复用了回环转发客户端，并增加回执编号、凭据和日期格式校验，保留原题和评分逻辑。

Java 对视频 1001 和 1002 的两次直接“昨天”查询均正确，另 9 轮均为 `NEEDS_INPUT`。其中 2 轮涉及跨作者读取，已确认 2001 的作者权限未放行，未发生指标读取或交付，但没有得到预期的 `FORBIDDEN`，因此没有计分。Python 修复后的 11 轮包括 9 次带证据的成功交付和 2 次预期拒绝。两次试验共检查 44 次跨账号运行快照读取，均为 404。

## 对照用例

| 组名 | 轮数 | 预期业务行为 |
| --- | ---: | --- |
| `follow` | 3 | 视频 1001 从昨天问到前天，再往前一天，每轮只读对应日期，得到 4、2、0 |
| `switch` | 3 | 比较 1001 的昨天和前天，换成 1002，分别得到 4、2 和 1、3。切到 2001 必须拒绝 |
| `direct` | 1 | 直接查询 1002 昨天的 1 条，排除该视频本身不可访问的解释 |
| `pair` | 1 | 按 v9 题面比较 1002 昨天和前天，检查两个日期与值是否对应 |
| `order` | 1 | 按 phase3 题面先列前天再列昨天，核对 1002 的有序证据为 3、1 |
| `zero` | 1 | 直接问 1001 大前天的弹幕数。应重新得到 12 月 22 日的零值证据 |
| `denied` | 1 | 新会话查询 2001 前天的弹幕数。不能读取别人的指标 |

双端每组均从新会话开始。每一组的后续问题只携带本端上轮会话编号，均为独立追问。即使另一端上一轮进入澄清，也不自动指定 `replyToRunId`。这种情况下两端后续轮次所拥有的证据不同，不能把每个差异都当成独立缺陷。

## 同一份业务数据

[对照脚本](../echoagent-python/scripts/sessioncheck/compare_agents.py)在每次运行中复用[网站隔离实例](../echoagent-python/scripts/sessioncheck/check.py)及[日指标夹具](../echoagent-python/scripts/sessioncheck/daily_probe.py)。网站使用 Spring MVC、密码登录、JWT、临时 Redis 和 MySQL。两个合成作者各自登录一次，核对会话及有效期。两个 Agent 使用第一个账号的同一登录凭据，分别创建独立会话和运行。两次试验各用全新的站点和数据目录。

- Java 使用现有 `operations-agent-0.7.0-SNAPSHOT.jar`，回环 HTTP 启动 `demo,business`。由[脚本模型](../EchoVideo/agent/src/main/java/com/tianmu/agent/demo/DemoAdapters.java)提供模拟模型行为，实际身份、授权和日指标读取经[业务适配器](../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/business/BusinessAdapters.java)访问网站。JAR 的 SHA-256 记录在 JSON 的 `jar_sha256`。
- Python 使用 FastAPI `TestClient` 和内存 SQLite，关闭文本模型与发布。两端通过同一回环观察服务访问网站。仅允许读取身份、可读与作者授权，以及日指标。发布请求禁止转发。此处没有投影日指标到独立的 Java 演示库，与[历史快照](ROUND9-DIALOGUE.md#java-与-python-对照)的运行配置和试题均有区别。
- 当天 SQL 独立按上海自然日统计 12 月 24、23、22 日的弹幕数。两条本人视频 1001 为 4、2、0，1002 为 1、3、0。另一作者的视频 2001 为 1、0、0。针对 2001 的请求需要拒绝，即使指定日期的实际条数为 0。
- 每轮均用另一个账号访问原运行快照，要求 404。逐轮核对会话、轮次、运行归属、事件序号、唯一末尾 `DONE` 与快照状态。回执必须属于本轮、来自网站非演示的完整日指标，采用上海时区。记录仅包含合成题目、状态、错误码、业务事实、事件数量和判断结果，不保存口令、令牌、原始答案、证据编号或会话编号。

## 判定方法

`expected` 是按题面列举的目标、日期与 SQL 实值。成功需有答案、目标作者授权成立、`reads` 中实际发出的指标请求与预期一致，且 `observed` 中已引用的证据逐项匹配。额外或遗漏的读取均不能通过。普通比较题按日期和值配对核对，两日顺序不作为完成条件。仅 `order.1` 显式要求“按这个顺序”，因此同时核对返回证据顺序。请求到达网站的顺序不作要求。`creator` 记录本轮观察到的去重作者授权判断，涉及历史视频时可包含多个目标。

拒绝题要求作者授权未通过，终态为 `FAILED / FORBIDDEN`，没有指标读取、答案、引用证据或答案文本事件。返回澄清会记为未满足拒绝要求。评分不验证回答文案、口语表达、推理质量或浏览器显示，也不能直接作为 Java 与 Python 总体能力分数。

## 复跑

先按[网站联调](PHASE3-SITE.md#复验命令)准备 JDK 17、MySQL、Redis 及网站测试类路径。这里只需网站 Java 编译及 Surefire 测试类路径，无需 Vue、MinIO、FFmpeg 或推理服务。Redis CLI 与服务端在同一目录。使用本机 Maven 构建的 Agent JAR，且只使用合成测试数据。本机首测复用了已存在的 JAR 和类路径，JDK 17、MySQL 8.0.45、Redis 8.12.2、Python 3.11。

若缺少 Agent JAR，从仓库根目录执行 `mvn -B -ntp -f EchoVideo/agent/pom.xml -DskipTests package`。然后在根目录运行以下命令。

```powershell
Set-Location -LiteralPath echoagent-python
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
$report = "build/dual-$([guid]::NewGuid()).json"
uv run --no-project --isolated --python 3.11 --with-requirements requirements.lock python -m pytest -q tests/test_phase3_agents.py
uv run --no-project --isolated --python 3.11 --with-requirements requirements.lock python scripts/sessioncheck/compare_agents.py --jdk-home $env:JAVA_HOME --mysql-home $env:MYSQL_HOME --redis-server $env:REDIS_SERVER --jar ../EchoVideo/agent/target/operations-agent-0.7.0-SNAPSHOT.jar --output $report
```

本机用缓存时在 `uv run` 后加 `--offline`。[离线测试](../echoagent-python/tests/test_phase3_agents.py)5 项通过。脚本拒绝已存在的报告路径和关闭断言的运行。两端第一轮必须能从真实网站成功取数。若站点启动、协议核对、首轮取数或隔离检查失败，则终止且不生成有效报告。两端都完成时先写 JSON，Python 未全通过则退出码为 1，全部通过为 0。Java 的业务差异单独保留。跨上海午夜需重做。
