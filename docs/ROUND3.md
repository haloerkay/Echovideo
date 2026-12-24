# 第三轮迁移验收

> 以下为 [0.3.0 快照](https://github.com/haloerkay/Echovideo/tree/fe1af050a1796ca29399325fcf2f28b426f5ed81) 的历史记录。Git 树摘要只适用于当时的版本。当前进展见[第四轮验收](ROUND4.md)。

2026-12-24 · Python 0.3.0 · [启动](START.md) · [第二轮基线](STATUS.md) · [灰度与回退](ROLLOUT.md)

**建议继续把 Python 版用于本地演示和隔离站点联调，保留 Java Agent 作为对照和旧数据的读取端。** 本轮没有切换线上流量。原版 Vue、Java 网站、Java Agent、部署配置和演示素材全部保留，当时导入的网站源码对应树 `1d996d2c7c1f63a1eb0ec78cbc9eccfa1c08dcc1`。普通克隆即可获取，无需初始化子模块。

## 同一套输入的实际结果

按[双跑说明](STATUS.md#双跑记录)运行 [compare_demo.py](../echoagent-python/scripts/compare_demo.py)。Java 使用本仓库 Java 17 构建的 `demo`，Python 使用默认 `Settings()`，双方均为 `demo-alice`，不连接付费模型。

| 比较内容 | 结果 | 能据此判断的范围 |
|---|---|---|
| HTTP 方法与路径 | 49 / 49 | 比较路由结构，参数名归一化。没有证明所有字段与错误分支一致 |
| 模型列表、元数据、能力、有无视频上下文、作品列表、访问权限 | 7 / 7 个请求状态码与 JSON 一致 | 包括一次拒绝访问。校正了演示账号的 31 秒素材与标题，扩展测试账号仍保留 75 秒素材 |
| 指定日期的查询 | 3 / 3 项一致 | 对比了视频编号、日期、指标、值、时区和完整性。覆盖昨天、日历日期和页面视频 |
| 对话任务 | 10 项中 7 项的状态、错误码和停止原因一致 | 逐字回答、完整事件序列、所有证据字段和模型质量没有计入这个数字 |

**三处终态差异**来自两种行为。Java 演示对“前天”及连续追问“那前天呢”要求澄清，Python 在视频和日期明确时查数，追问复验上轮证据。缺少画面时 Java 演示要求用户确认只分析评论、弹幕，Python 在未明确要求画面时直接生成文字反馈报告。本轮保留这些行为。另有一个容易忽略的差异，未指定日期的概览双方均成功，但 Python 取受理时刻之前七天，原 Java 演示从 1970 年起算。这组对照既不能代表全量等价率，也不能代替真实业务验收。

## 改动及证据

| 链路 | 运行行为 | 核心代码及测试 |
|---|---|---|
| 选片、追问和工具调用 | 冻结候选与日期，支持序号选择、澄清回复。对允许纠正的提案至多反馈两次。部分只读调用超时后可以只重提失败项，拒绝无依据的交付和不确定的收费重试 | [resolve](../echoagent-python/src/echoagent/native_dialog.py#L117)、[Session.correction](../echoagent-python/src/echoagent/native.py#L188)、[回归](../echoagent-python/tests/test_native_v3_dialog.py) |
| 模型、事件和取消 | 模型标签、工具开始及完成、报告就绪和等待授权事件写入运行记录。同名并发调用按唯一编号配对。文本与前台音视频调用在派发前记录预留，取消或断线时保留未知用量，不能把预留当作真实扣费 | [模型节点](../echoagent-python/src/echoagent/workflow.py#L114)、[Ledger.audit](../echoagent-python/src/echoagent/ledger.py#L265)、[流式测试](../echoagent-python/tests/test_runtime_v3.py)、[音视频测试](../echoagent-python/tests/test_video_v3_meter.py) |
| 反馈交付中断 | READY 与待交付结果在同一事务保存。重启后，业务请求先恢复授权，再核对结果摘要和视频访问范围，重走交付校验。终态同时清理待交付副本。一般运行中任务失联仍以 RUNNER_LOST 停止 | [persist](../echoagent-python/src/echoagent/feedback/stores.py#L27)、[Service.recover](../echoagent-python/src/echoagent/service.py#L135)、[Service.execute](../echoagent-python/src/echoagent/service.py#L348)、[中断测试](../echoagent-python/tests/test_feedback_workflow.py) |
| 反馈检索和报告 | 历史原文按主题、赞数、父评论及命中位置筛选。SQL 或 Milvus 查询近邻后在本地按本次授权候选集复核。完整预热后按已登记版本清退旧向量。视频材料可用于反馈报告的内嵌缩略图 | [反馈配置和限制](../echoagent-python/src/echoagent/feedback/README.md)、[检索测试](../echoagent-python/tests/test_feedback_v3_retrieval.py) |
| 视频与笔记 | 播放点问答可复用最近素材，保留两段原始证据，补取尾段时做一秒重叠。补强授权续期、笔记准备阶段重试和并发派发保护 | [candidate](../echoagent-python/src/echoagent/video/materials.py#L81)、[视频说明](../echoagent-python/src/echoagent/video/README.md)、[回归](../echoagent-python/tests/test_video_v3.py) |
| 个人偏好 | 普通对话只读取受理时已有且仍可用的条目。可显式启用精确主题或当前页面视频偏好，合计最多四项。提交前复验版本，撤权后禁止读取相关视频内容 | [授权边界](MEMORY.md)、[for_chat](../echoagent-python/src/echoagent/memory.py#L435)、[测试](../echoagent-python/tests/test_memory_v3.py) |
| 双向切换 | 独立入口对每个账号固定写端，登记会话、运行、Trace 和笔记。禁止向另一端重试旧写入，丢失回复会留下待核对的请求 | [Routes.select](../echoagent-python/src/echoagent/rollout.py#L152)、[离线变更](../echoagent-python/src/echoagent/rollout.py#L199)、[网关测试](../echoagent-python/tests/test_rollout.py) |

### 恢复时的关键边界

```mermaid
sequenceDiagram
    participant W as 反馈任务
    participant D as Python 独立数据库
    participant S as 恢复后的服务
    participant B as Java 网站
    W->>D: 同事务保存 READY、待交付结果和摘要
    Note over W,D: 假设此时进程停止，报告尚未对用户可见
    S->>D: 识别已完成分析，业务任务等待本人续权
    S->>B: 核验本人身份、视频访问和来源
    alt 授权与摘要有效
        S->>D: 读取已保存结果，校验并提交产物与终态事件
    else 授权失败或摘要不符
        S->>D: 等待有效授权或终止，禁止发布该产物
    end
```

[中断测试](../echoagent-python/tests/test_feedback_workflow.py)在交付前截停并重新打开文件数据库。合成的模型调用和快照导出各一次，覆盖正常续权、结果变更、取消、撤权和执行策略变化。尚未提交 READY、已发起且结果不明的调用不能从这项验证推断出可安全重放。外部文件存储开启时，待交付材料仍会短暂保存在受保护的 SQL 库中。

## 复核与启用

在 `echoagent-python/` 中安装锁定依赖后，运行以下命令。独立数据库和跨版本的附加验证见[切换说明](ROLLOUT.md#重现验证)。

```sh
python -m pip check
python -m pytest -q
ruff check . ../scripts
ruff format --check . ../scripts
python scripts/freeze_contracts.py --check
python scripts/inspect_routes.py
python scripts/rehearse_cutover.py
python scripts/smoke.py
```

- Python 3.11 在从 Git 暂存区单独检出的副本上通过 268 项测试。Ruff 检查与格式校验、合同冻结、离线切换门槛和 HTTP 演示均通过。
- Node 24 在包含完整 EchoVideo 的临时副本中安装锁定依赖，正式构建成功，`npm run test:agent` 通过 195 项。以 [webdemo](../echoagent-python/src/echoagent/webdemo.py) 回环检查 `/agent`、`/trace`、8 个初始静态资源、报告 SSE 和 HTML、JSON 读取。原 Vue 构建仍报告告警，包括 FeedbackLikeButton.vue、MemoryManager.vue 的宏识别和 HeaderChannel.vue 的 nextTick 规则。本轮未修改这些文件。
- 临时 MySQL 8.4.2 通过 [check_mysql.py](../echoagent-python/scripts/check_mysql.py)。同键并发 12 次映射到一个任务，覆盖单写权限、重启后回读、账号隔离与删除。
- [check_rollout.py](../echoagent-python/scripts/check_rollout.py) 使用原 Java Agent 的 `demo,persistent`、临时 MySQL、独立 Python 服务与路由库。以 731 和 128 两个合成指标区分处理端，四次新受理、两次切换、旧会话与报告回读、SSE 续读、跨端重复键拒绝、切回原端复用均通过。网站身份查询由本机固定响应模拟。
- 常规启动方式保持不变。实时输出需显式打开 `ECHO_MODEL_STREAM` 和 `ECHO_LIVE_CHAT`，只适用于无工具、无页面、无偏好、无追问的少数日常请求。流中断前用户可能已看到部分文字。模型工具、报告和需校验的回答不提前交付。其他可选项见[变量表](../echoagent-python/README.md)。
- 单进程写入限制仍有效。未用正式身份、真实外部模型、在线 Milvus、真实媒体和生产中间件完成端到端验收。未执行生产发布、负载测试、旧数据批量迁入或流量切换。原版长期记忆、全场景语言质量和复杂视频选图仍需实测。
