# Python 迁移进展

2026-12-24 · 版本 0.1.0 · 本地预览。本文记录实际代码状态。[设计基线](echoagent-python/README.md)用于追溯原版行为和规划。若设计稿与实现有出入，以当前代码和下表为准。

## 分阶段结果

| 批次 | 当前有证据的结果 | 未验收范围 |
|---|---|---|
| M0 基线 | 固定上游 a9fefd4956。生成 [工具和技能清单](../echoagent-python/src/echoagent/baseline.json)。核对 49 个 HTTP 方法和路径结构，21 个工具描述、8 个技能、24 个原始场景。22 个网站桥端点保留在仓库内的 EchoFrame 目录 | 路径参数名归一化。尚无 Java 与 Python 双环境的逐字段、状态码、异常、事件和部署开关差异报告 |
| M1 业务查询 | 受理、幂等、同会话取代、SSE 续读、作者鉴权、FAQ、查询与追问、澄清、取消、历史和证据。上游 7 个工程用例以原始定义绑定到 Python HTTP 测试 | 真实 JWT、Redis 登录态与 MySQL 统计口径尚待联调。自然语言规则只覆盖已知表达 |
| M2 运行时 | LangGraph 路由和循环，HTTPX 模型接入，受限工具批次，单写者 SQL 事务，恢复状态分流，基础 Trace 与用量校验 | 通用模型只允许 read_skill、ask_clarification 和启用 resource-discovery 后的 search_my_videos。其他能力主要由领域分支执行。无完整旧策略动态加载、逐 token 交付、多供应商恢复与远程 Trace 归档 |
| M3 反馈 | 视频片段和报告、评论弹幕快照、热评、播放位置、原文与来源、受限材料选取和模型分析、向量与重排适配、HTML 与 JSON、历史回看 | 模型、向量和重排均使用模拟提供方验证。未完成旧版历史报告导入、Milvus、预热、多轮主题复核。详见[反馈说明](../echoagent-python/src/echoagent/feedback/README.md) |
| M4 其他能力 | 视频索引、转写查询与引用、笔记任务与重试、模型选择、授权历史回看、偏好 CRUD、版本与设置、限定格式的偏好提取、脱敏 Trace 摘要 | 真实媒体、真实视觉与 ASR、旧版长期记忆算法、笔记独立仲裁和完整富文本输出未验收。未接独立转写常驻进程。详见[视频说明](../echoagent-python/src/echoagent/video/README.md) |
| M5 发布 | 预览、确认、条目冻结、并发冲突、丢回包和授权拒绝处理。演示与模拟 Java HTTP 验证 | 真实写入默认关闭。没有向线上网站发评论或弹幕。还需隔离环境验证网站事务、丢回包后对账与重试 |
| M6 切换 | [离线演练](../echoagent-python/scripts/rehearse_cutover.py)用合成状态检查冻结、排空、对账、数据验证和回退的先后条件 | 无流量代理、旧数据回迁工具或在线切换。演练不连接生产系统，不能据此下线 Java Agent |

## 复核记录

本次在 Python 3.11 中使用隔离环境，执行 [tests](../echoagent-python/tests/) 下 108 项测试，均通过。覆盖 SQLite 内存和临时文件、HTTPX 模拟网站和模型、合成媒体与反馈。检查脚本还核对了锁定的源描述及路由清单。通过 Ruff、依赖检查和本机 HTTP 演示。未运行原 Java 项目、真实 MySQL 或线上压测。

- [工程样本](../echoagent-python/tests/test_engineering_cases.py)直接读取上游 engineering-cases.json。前天为空时以 0 为有效数据，默认演示另设为相邻两日均有 128 条。两种样本分别检查零值和错误复用。
- [运行时](../echoagent-python/tests/test_runtime.py)覆盖并发重传、终态竞争、重启、跨人隔离、数据库绑定、查询取消和补授权事务窗口。真实 HTTP 演示还覆盖报告 JSON 和 HTML、同会话回读、指定区间取材和只预览草稿。
- [模型与记忆](../echoagent-python/tests/test_model_memory.py)检查技能开启、批量调用配对、预算、用户级偏好和版本冲突。模拟的返回值不能用作模型质量结论。
- [业务与写入](../echoagent-python/tests/test_business.py)包含首次确认失败、结果未知和再次拒绝等案例。其他测试见[历史](../echoagent-python/tests/test_history.py)、[快照](../echoagent-python/tests/test_feedback_snapshot.py)、[反馈工作流](../echoagent-python/tests/test_feedback_workflow.py)与[视频](../echoagent-python/tests/test_video.py)。

108 是 Python 工程测试数。上游 24 个场景中有 7 个原有工程定义用例，上游演示的 31 个会话与 47 轮不属于本次测试。其余场景不能因存在相近测试而视作已通过。

## 已知差异和故障边界

1. **存储**。使用 SQLAlchemy 单连接文档表，在同一事务维护任务、事件和终态。SQLite 无环境依赖。MySQL 方言提供连接锁与写入复验，尚未联调。原 36 个 Flyway 迁移脚本不会应用到新库。尚无外部对象存储、数据清理时限和完整的表级索引。大量历史或大对象会增加数据库体积和写锁等待。
2. **恢复**。中断的 RUNNING 收为 RUNNER_LOST。演示账号可以恢复队列及可重复计算的等待任务。业务凭证不落库，重启后无法复原的排队任务按授权失效处理。已登记 WAITING_AUTH 的反馈允许用户续权。无法核实是否已经计费的等待操作以 OPERATION_RESULT_UNKNOWN 停止，保留必要记录。
3. **发布**。原版 [CreatorPublicationService.confirm](../EchoFrame/agent/src/main/java/com/tianmu/agent/interaction/CreatorPublicationService.java#L24-L55) 在特定明确拒绝时尝试回到 DRAFT。Python 在首次请求明确拒绝时保留此行为。若前次发送结果未知，随后重试被拒，仍保持 PUBLISHING，阻止换稿或删会话。第二次请求被拒无法证明第一次没有写入。此处有意采取更保守的处理。
4. **授权与成本**。网站和模型均需显式配置。切换业务地址时使用独立库，禁止自动回落到演示数据。模型预算只保护接入对应适配器的请求。已开始的供应商调用可能在本地取消后仍然计费。模型调用、发布和历史数据都不自动转发旧版。

## 下一轮验收

先在隔离网站与独立 MySQL 上复核两天同值查数、授权变化和 NDJSON 反馈快照。再选择小规模脱敏模型样本，逐条记录引用正确性、原文支持率和计费。补齐旧数据迁移、对象校验与回退验证后，才能评估分账号切换。
