# 第六轮验收与恢复边界

2026-12-24 · EchoVideo Agent 0.6.0 · [功能对照](PARITY.md) · [第五轮基线](ROUND5.md) · [启动指南](START.md)

本轮保留网站的 Java 业务服务、Vue 前端和 49 组助手路由。Python Agent 增加两个可恢复的前台步骤，完善反馈任务续权和草稿确认。**建议继续保留 Java Agent 作为对照与回退端。** 真实模型质量、站点全链路和故障下的外部计费仍需单独验收。

## 中断发生在哪里

模型返回答案以后，服务还要检查权限、校验证据、保存产物并提交结束事件。在这个间隙重启，用户可能已经付出一次调用成本，却没有收到回答。如果无条件从头执行，模型调用和写入又可能发生两次。

Java [MysqlRunRepository.recoverInterrupted](../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MysqlRunRepository.java#L502-L510) 将符合条件的中断运行记为 `RUNNER_LOST`，并为排队和等待中的任务更新租约。Python 保留未知结果时停止的策略，新增下列两处续跑能力。这是有意保留的行为差异。

```mermaid
flowchart TD
    A[启动后读取活动任务] --> B{受理时的配置和期限有效}
    B -->|否| F[失败并记录原因]
    B -->|是| C{持久化状态}
    C -->|QUEUED| D[按原请求调度或等原账号重投]
    C -->|RUNNING| E{是否有可信前台检查点}
    E -->|无或损坏| F
    E -->|只读查询| G[按原条件重读并核对权限]
    E -->|已有回答或澄清| H[从 decide 重新校验]
    G --> H
    C -->|WAITING_OPERATION| I{核对任务版本和已完成调用}
    I -->|结果未知| F
    I -->|可恢复| J[继续反馈处理或直接取回待交付结果]
    J --> H
    H --> K[复核资源和记忆引用]
    K --> L[事务写入唯一终态并移除临时记录]
```

| 现场 | 恢复行为 | 代码依据 |
| --- | --- | --- |
| 已确定指标查询或历史回读 | 用解析后的消息、页面上下文和回复关系，按受理时间计算日期。重新读到的数据可能已更新 | [prepare 和 domain](../echoagent-python/src/echoagent/workflow.py#L49-L104) |
| 已有最终回答或澄清，尚未交付 | 恢复结果、记忆引用、累计用量及流式交付标记。再次检查资源权限、视频版本与引用有效性，不重调已完成的模型 | [ForegroundSaver](../echoagent-python/src/echoagent/checkpoints.py#L50-L148) · [Service.execute](../echoagent-python/src/echoagent/service.py#L362-L406) |
| 普通任务在模型或工具调用中断，尚无可用检查点 | 以 `RUNNER_LOST` 结束，保留已预留的用量。检查点与受理记录不一致时为 `INVALID_CHECKPOINT` | [Service.recover](../echoagent-python/src/echoagent/service.py#L153-L202) · [Ledger.finish](../echoagent-python/src/echoagent/ledger.py#L112-L162) |
| 反馈分析等待中 | 已冻结的原生反馈请求与等待状态一并提交。确认完成的阶段可复用，恢复时按冻结请求走确定性流程。无法确认规划、分析或视频调用是否完成时停止。已有待交付结果时可直接续领 | [任务交接](../echoagent-python/src/echoagent/ledger.py#L334-L375) · [规划预留](../echoagent-python/src/echoagent/native_feedback.py#L30-L46) · [恢复判定](../echoagent-python/src/echoagent/feedback/recovery.py#L54-L152) |
| 用户确认评论或弹幕，网站的写入结果不明 | 保留冻结的条目和顺序，重启不会自动重发。重叠确认无法从本地复用成功回执时返回冲突。稍后显式确认原批次，由网站按原编号处理 | [确认与重试规则](PUBLISH.md) · [发布实现](../echoagent-python/src/echoagent/interaction.py#L320-L389) |

## 恢复时如何取得身份

默认内存演示重启即清空。使用同一文件 SQLite 或同一独立 MySQL 库，保持单写进程、网站绑定、对象存储与模型配置不变。恢复沿用原截止时间，等待授权不会延长预算。

- 演示用户可在隔离库中重建身份。网站模式不保存用户的登录令牌。带有安全检查点的前台任务等原账号以有效身份订阅原运行的 SSE，或者用原请求体与原 `Idempotency-Key` 重新提交。跨账号请求和无效游标不能唤醒运行。
- 仍在排队的业务任务可能产生新的模型调用，只接受原账号使用原请求体和原键重新提交。没有原键的业务排队任务以 `AUTH_CONTEXT_EXPIRED` 结束。仅查询详情不会启动任务。
- 反馈任务进入 `WAITING_AUTH` 后走原有的 `POST /api/agent/runs/{run_id}/analysis/resume`。规则路径尚在选片或澄清、没有首份反馈任务时，业务模式或已配置模型的演示模式会保守停止。详见[反馈恢复规则](../echoagent-python/src/echoagent/feedback/README.md)。

## 存储和一致性限制

[前台图](../echoagent-python/src/echoagent/workflow.py#L192-L210) 使用 LangGraph 同步持久化，重启时以原运行编号调用 `ainvoke(None)`。每个账号和运行仅保留一份可恢复的已完成步骤。图的每一步只运行一个节点，不保存部分节点写入，不提供分支历史回放或并行任务接管。升级 LangGraph 前需要重验检查点版本、通道名和[强制退出测试](CRASHCHECK.md)。

记录使用 JSON 白名单。不会序列化运行上下文、网站鉴权头、模型密钥、模型规划对话或未执行的工具提案。检查点可能包含用户输入、已生成的文本、业务证据和待交付内容，应按业务数据保护。摘要能发现记录缺失和两侧数据不一致，不能抵抗可同时改写运行及检查点的数据库管理员。取消、结束、删除会话时使用同一数据库事务清理对应临时记录。

网站和助手的数据库各自提交。若前一次 HTTP 确认已经结束，现有协议无法区分之后到达的代理重试和用户主动重试。应关闭确认接口的代理自动重投。服务端不会据超时推定网站未写入。

## 本轮复核

使用 Python 3.11.3、LangGraph 1.3.6、JDK 17 与临时 MySQL 8.4.2。所有业务联调均在回环地址或本机私有套接字上完成，不使用真实用户、生产库或付费模型。

| 范围 | 实际结果 |
| --- | --- |
| Python | 全量 382 项通过，较第五轮新增 33 项。覆盖 [前台检查点](../echoagent-python/tests/test_checkpoints_v6.py)、[反馈续权](../echoagent-python/tests/test_waiting_v6_recovery.py)和[发布确认](../echoagent-python/tests/test_interaction_v6.py)故障用例。Ruff、依赖一致性和本地 HTTP 冒烟检查通过 |
| Vue | 197 项测试和常规生产构建通过。隔离目录首次只复制了前端，缺少站点控制器、报告脚本及素材，补齐仓库内引用后通过。Node 24.19.0 下仍有上游依赖、浏览器数据、旧 CSS 语法、代码检查及包体积警告 |
| [子进程强制退出](CRASHCHECK.md) | 5 个场景通过。已返回的答案和只读查询可恢复，调用结果未知时停止，取消、删除均不复活。监测到的模型请求数分别符合预期 |
| [助手 MySQL 存储](../echoagent-python/scripts/check_mysql.py) | 暂停交付后重建服务，模拟模型只请求一次，结果仅一条 DONE。另验第二写者拒绝、12 路幂等受理、报告重开、会话隔离及删除。该组使用协程中断，进程强制终止实验使用文件 SQLite |
| [网站读取](../echoagent-python/scripts/bridgecheck/README.md) | Java JDBC 四组夹具共 24 份 NDJSON、12 份指标。两套序列化设置另经 HTTP 检查 6 次日指标、4 次区间查询、2 份报告、重启与撤权 |
| [网站写入](../echoagent-python/scripts/writecheck/README.md) | 并发确认、回滚、超时、撤权、Java 已应答而 Python 尚未持久化回执时进程退出，原批次显式重试。最终评论、弹幕各 4 条，对应计数各 4，弹幕版本 4 |
| [双版本分流](ROLLOUT.md) | Java → Python → Java 四次运行通过，含证据、报告、会话、SSE 续读、冻结和旧键拒绝。使用已有 Java Agent 构建，未重跑全部 Java 测试 |
| [离线评测](EVALUATION.md) | 49 组方法和路径匹配，固定清单一致。33 项离线检查通过，和全量回归有重叠 |

## 与第五轮相比

用[同一份扩展对照脚本](../echoagent-python/scripts/compare_demo.py)分别启动全新的 Java 演示实例，Python 采用默认和要求画面证据两种配置。两组的 7 个只读请求和 3 个明确日指标均一致，4 个区间统计有 3 个一致。仅给起止日期、未给时分的样例仍有差异。

20 条演示对话中，状态、错误码、停止原因同时一致的数量仍为默认 **11 条**、要求画面证据时 **12 条**。详见[第五轮样例差异](ROUND5.md)。这组用例不注入进程故障，无法衡量故障恢复改进，也不能推算整套系统的还原百分比。真实模型与工具效果、长会话压缩、后台记忆整理、多进程租约接管和完整网站中间件联调仍是缺口。
