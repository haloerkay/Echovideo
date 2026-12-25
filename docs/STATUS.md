# 第二轮迁移验收

> 以下为 0.2.0 的历史记录。当前进度、复核方法和仍存在的差距见[工程交接](../HANDOFF.md)和[功能对照](PARITY.md)。

2026-12-24 · 0.2.0 · [本机启动](START.md) · [第一轮设计](echoagent-python/README.md)

[EchoVideo/](../EchoVideo/) 包含完整 Java 业务、原版 Agent、Vue 前端、部署与素材。导入时的 Git 树为 `1d996d2c7c1f63a1eb0ec78cbc9eccfa1c08dcc1`，与上游 `a9fefd49560f81ecfe11364281d4678161daa8b5` 的 1,673 个文件逐项一致。普通克隆即可获取。Python 服务与原实现分目录，按启动方式选择，互不自动转发请求。

**判断**　可以从 Vue 页面使用 Python 服务做本地演示，也可以开始隔离站点联调。当前证据不足以认定完整生产等价或下线原版。

## 各阶段交付

| 阶段 | 已实现和验证 | 仍有限制 |
|---|---|---|
| M0 合同与界面 | [路由检查](../echoagent-python/scripts/inspect_routes.py)核对 49 组 HTTP 方法与路径。原版 Vue 正式构建与 Pages 构建成功。Chrome 分别渲染首页、个人助手和 Trace 页 | 路径参数名按结构归一化。所有开关组合、返回字段和错误文案尚未逐项验证 |
| M1 查询与历史 | [查数](../echoagent-python/src/echoagent/query.py)支持明确的两天对比、改查日期、页面视频、前轮证据复述和零值。缺少两个明确日期时先澄清。回读会复验身份和视频版本 | 业务意图依赖规则。上海时区七天窗口与原 demo 全量窗口不同 |
| M2 模型与运行时 | [LangGraph 原生工具](NATIVE.md)支持 21 个工具、8 个技能按任务限权。模型目录原子切换、任务版本固定、可选发现与流式提供方、预算、Trace 记录和可重试导出 | 模型优先默认关闭。仅在最终内容验证通过后分段交付。工具规划不跨进程重播。策略快照只记录 Python 实际支持的子集 |
| M3 观众反馈 | [反馈工作流](../echoagent-python/src/echoagent/feedback/README.md)支持 NDJSON 校验、原文反查、播放位置分布、样本偏差提示、按片段给出有引用的建议、主题复核、分批归纳、向量复用与预热、空快照简报和 HTML/JSON 回读 | 语义质量和真实提供商计费未测。Milvus 适配限向量读写，未提供 ANN 在线检索或删除 |
| M4 视频和个人设置 | [视频](../echoagent-python/src/echoagent/video/README.md)支持后台转写、分阶段权限复验、可选音画并行、笔记复核与修订、同模型单独仲裁。[记忆](MEMORY.md)对照原版持久化接口，涵盖主题、分页、版本、设置、重置和作业 | 无真实 ASR、视觉或百炼验收。未实现跨区间复用、缩略图及原版长期记忆全部行为。聊天偏好外发与自动提取默认关闭 |
| M5 发布 | [真实 Java 服务与临时 MySQL 写入验证](../echoagent-python/scripts/writecheck/README.md)覆盖评论、弹幕、重复请求、冲突回滚、超时和撤权。预览与确认分离，模型没有发布工具 | 真实发布默认关闭。未连接正式网站，未验证 JWT、Redis 或真实消息队列。回包未知后又遭拒绝仍冻结原稿 |
| M6 切换 | [离线演练](../echoagent-python/scripts/rehearse_cutover.py)检查冻结、排空、对账和回退顺序 | 未导入旧版历史和在途任务，未实际切换流量。未完成生产压测和真实故障演练 |

## 双跑记录

原版 Agent 使用 JDK 17 和 `demo` profile，Python 使用 `Settings()`，均为 `demo-alice`。运行[对照脚本](../echoagent-python/scripts/compare_demo.py)时使用全新的本机演示实例，不要提供业务服务地址。

```sh
# 终端一，在仓库根目录
cd EchoVideo
sh mvnw -B -Dmaven.test.skip=true -f agent/pom.xml package
java -jar agent/target/operations-agent-0.7.0-SNAPSHOT.jar --server.address=127.0.0.1 --server.port=18121 --spring.profiles.active=demo
# 终端二，在仓库根目录，使用已安装 Python 服务的环境
cd echoagent-python
python scripts/compare_demo.py --demo-port 18121 --verbose
```

7 个 GET 请求中有 5 个状态码与 JSON 完全一致。视频列表的 1001 时长为原版 31 秒、Python 75 秒，后者用于跨区间演示。非本人视频的访问检查均为 403，错误文案不同。

| 创建任务的输入 | Java 演示 | Python 演示 |
|---|---|---|
| FAQ、昨天查数、明确日历日期查数、页面上下文查数 | 成功 | 成功。后三项视频编号、日期、指标、值、时区、完整性逐项相同 |
| 视频编号缺失、非本人视频 | 澄清、拒绝 | 澄清、拒绝。失败任务不交付答案 |
| 当前视频未指定日期 | 成功，起点显示 1970 年 | 成功，采用[场景草案](../EchoVideo/agent/eval/scenarios.json)要求的受理时刻前七天 |
| 同会话追问“那前天呢？”与独立提问“查询视频1001前天的弹幕数” | 均要求澄清 | 均重新查询前天。前者仅在上轮授权与回执绑定通过时接续 |
| 给视频1001做一份观众反馈报告 | 缺少画面时要求澄清 | 交付带来源标识的模拟评论与弹幕报告 |

每组分别检查事件序号连续、唯一 DONE 和最终状态一致。10 组中有 7 组的终态、错误码和结束原因三项相同。没有把这项比例外推为功能完成率。比较脚本显示字段集合、事件类型集合和答案文案的差异，不比较每个嵌套值，也不要求 SSE 帧数相同。

## 可复验记录

- Python 3.11 全量回归通过 206 项，含[上游七个工程用例](../echoagent-python/tests/test_engineering_cases.py)、[场景输入和状态竞争](../echoagent-python/tests/test_scenario_runtime.py)、[播放位置与反馈场景](../echoagent-python/tests/test_scenario_feedback.py)、[模型与存储故障](../echoagent-python/tests/test_runtime_v2.py)。原版 24 个场景仍是草案，未开展完整模型评分。原版 Vue 在 Node 24 上通过 195 项测试，两个 Java 工程均打包成功，构建时跳过 Java 单测。
- 静态预览核对了 24 个视频文件的字节数与 SHA-256，12 个展示文件的 Range 请求返回 206。交互演示使用标准 Vue 构建，实测浏览器连续完成昨天查数、追问前天、生成报告。输入由 Python 实际处理，账号和数据为演示样本。
- [MySQL 检查](../echoagent-python/scripts/check_mysql.py)在 8.4.2 仅开放本地 socket 的全新临时库中跑通。包含第二写者拒绝、12 路同键请求收敛、重启后事件和报告一致、跨用户拒绝和删除。脚本须显式设置 `ECHO_CHECK_DATABASE`，只接受名称以 `echo_test_` 开头的空测试库。
- [读侧探针](../echoagent-python/scripts/bridgecheck/README.md)用原版 Java JDBC 和序列化代码生成 24 份 NDJSON 与 12 份日指标，通过 Python 校验。[写侧探针](../echoagent-python/scripts/writecheck/README.md)使用原版 Spring 事务、MyBatis 和临时回环 HTTP 夹具。均未启动完整社区的中间件链路。
- 原版 Agent 在独立 MySQL 8.4.2 使用默认排序规则时实测 V7 外键失败。新建独立 `utf8mb4_bin` 库后 36 个迁移全部完成，边界见[记忆复核记录](MEMORY.md)。这些迁移只用于原版 Java Agent。
- 报告对象测试覆盖本机私有文件、minio-py 7.2.20 与 Moto 5.2.7 模拟 S3 的上传、回读、篡改拒绝和回收。没有连接真实 MinIO。OTLP、模型和向量接口均为模拟服务。

## 恢复和部署边界

仅一个服务进程写入同一个 Python 库，内部使用 SQL 文档表，未验证大量历史下的性能。业务令牌不落库。运行中失联的普通任务以 RUNNER_LOST 停止。可核实的反馈步骤允许使用新授权继续。存在未确认派发记录的转写进入 UNKNOWN，保留现场，禁止自动重复收费。原始请求超时后，即使后续重试遭拒绝也不足以证明首次没有写入，需保留同一发布 ID 核对 Java 网站回执。旧报告和历史费用缺失的字段无法靠重启补齐。
