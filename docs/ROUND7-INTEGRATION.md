# 第七轮补强 · 任务约束、记忆授权与工具纠错

后续进展见[第八轮实测](ROUND8.md)。以下结果对应 0.7.1。

2026-12-25 · 分支 `haloerkay/round7-integration` · Python 0.7.1 · [启动](../README.md) · [交接](../HANDOFF.md) · [前次记录](ROUND7.md)

**可以在隔离环境继续联调。建议保留 Java Agent 对照端，暂缓主线切换。** 本次以远端 `be19ba1` 为基础，选择性移植本机 `3dc20f6` 的能力与测试。保留远端 LangGraph 规划、反馈快照、长对话节选、后台整理队列和模型评测，围绕同一条执行路径补入否定处理、补答绑定、回答格式与持久化对照。没有并存两套规划器。本机旧提交仅作来源标识，克隆本分支即可获得整合后的代码和前端。

## 用一条请求检查实际行为

输入“查视频1001昨天的弹幕数，然后只根据昨天的评论写一条弹幕草稿”。第一轮只列出任务，不采集材料。回复“第二项”后，只读昨天的评论作为反馈依据，草稿目标为弹幕，数量为 1。预览不触发发布。若选择第二项后又缺少视频或片段，补答只能填缺失的条件。跨上海自然日或切换到冲突的视频页面时，原选择不能继续执行。

```mermaid
sequenceDiagram
    participant U as 用户
    participant P as Python 规划器
    participant L as 运行账本
    participant B as Java 业务桥
    U->>P: 同时提出查数和写稿
    P->>L: 保存候选任务和选择日期
    P-->>U: 请选择一项
    U->>P: 第二项并关联上一轮
    P->>P: 核对会话、运行、日期、视频和所选要求
    alt 已取消或条件冲突
        P-->>U: 停止或要求澄清
    else 缺少片段
        P->>L: 保留已选任务和原时间锚点
        P-->>U: 只补播放区间
    else 条件完整
        P->>B: 按权限读取限定材料
        B-->>P: 返回证据和范围
        P->>L: 校验证据并保存结果
        P-->>U: 展示草稿，等待单独确认
    end
```

## 对照源码复查

下列路径从 [echoagent-python/src/echoagent](../echoagent-python/src/echoagent/) 起算。每组都可从相邻测试反查，重点看导出参数、调用、证据和落库结果。

| 风险 | 这次的处理 | 对应验证 |
| --- | --- | --- |
| “不要发送评论”引发草稿，选片后“取消”仍执行 | [actions.py:50](../echoagent-python/src/echoagent/actions.py#L50) 隔离交付要求与材料。原始请求保留。 [planning.py:166、262](../echoagent-python/src/echoagent/planning.py#L166) 复核选项、取消和新增的独立任务。跨账号混合请求先澄清 | [否定和取消](../echoagent-python/tests/test_guard_actions_v7.py) · [多轮选择](../echoagent-python/tests/test_guard_planning_v7.py) |
| 排除评论却只取评论，昨天 8 点被扩大成全天，草稿数量被截断 | [feedback/scope.py:55、69、121](../echoagent-python/src/echoagent/feedback/scope.py#L55) 隔离引文、来源及其时间修饰。明确小时按小时取，不支持的时段不放宽。[draft_plan.py:79](../echoagent-python/src/echoagent/draft_plan.py#L79) 区分材料和输出。数量限 1 至 10，负数、小数、超限、混合目标先澄清 | [范围与数量](../echoagent-python/tests/test_guard_scope_v7.py) |
| 第二次补答丢失已选任务，或恢复时换了执行范围 | [feedback/workflow.py:610–651](../echoagent-python/src/echoagent/feedback/workflow.py#L610) 保存原指令及时间。跨运行补答使用服务端关联，独立于同一运行的崩溃恢复。[Task.read_scope 与 with_read_scope](../echoagent-python/src/echoagent/contracts.py#L39) 统一检查点字段，等待任务通过 [scope_fingerprint](../echoagent-python/src/echoagent/ledger.py#L28) 核对原请求、身份及运行绑定 | [恢复与篡改](../echoagent-python/tests/test_preparation_v7.py#L207) · [恢复字段](../echoagent-python/tests/test_guard_context_v7.py#L145) |
| 当轮拒用后仍带偏好、取消保存变成正文、撤销后仍入队 | [memory.py:468、636](../echoagent-python/src/echoagent/memory.py#L468) 与 [memory_recall.py:57、129](../echoagent-python/src/echoagent/memory_recall.py#L57) 在召回前处理拒用。多条明确声明成组校验。授权取自实际作用域。[memory_queue.py:42](../echoagent-python/src/echoagent/memory_queue.py#L42) 在交付事务内复核模式、自动提取开关和两个授权版本 | [偏好、补答、并发和撤权](../echoagent-python/tests/test_guard_memory_v7.py) |
| 撤权后仍可从历史副本读取正文 | [history.py:60–89](../echoagent-python/src/echoagent/history.py#L60) 传播并复查历史所引用的视频级偏好权限。复验中原始记录和派生历史均返回 403，响应不含标记正文 | [回读、重放及旧副本](../echoagent-python/tests/test_guard_memory_v7.py#L138) |
| 问概念触发视频搜索、换话题带出旧格式或隐私 | [dialogue.py:97、147、230、270](../echoagent-python/src/echoagent/dialogue.py#L97) 核对公开消息和相邻运行，限制逐字复述、虚构片名和改写。明确知识问答只允许澄清。[response_plan.py:41、96](../echoagent-python/src/echoagent/response_plan.py#L41) 仅在明确要求时沿用上轮格式，记录可见长度与句数，不截断、不自动重试。条目数需人工检查 | [模型实际输入与显示](../echoagent-python/tests/test_guard_context_v7.py) · [技能边界](../echoagent-python/tests/test_context_v7.py#L128) |
| 没有 HTML 的分析没有任务类型，普通聊天可能污染账本 | [task_view.py:13](../echoagent-python/src/echoagent/task_view.py#L13) 按作业、请求、证据核对单一来源。评论分析与弹幕概览可没有报告文件。[Service.owned](../echoagent-python/src/echoagent/service.py#L260) 只为符合条件的普通聊天构造展示任务，账本仍保留原值 | [回执与页面展示](../echoagent-python/tests/test_guard_context_v7.py#L89) |
| 分类调用被算成分类命中，报告计划漏步 | [planning._interpret](../echoagent-python/src/echoagent/planning.py#L207) 只接受候选确认。[native.py:81、100、219](../echoagent-python/src/echoagent/native.py#L81) 按读取技能、分析画面、使用本轮证据生成报告三步执行。合法范围内最多两次重新提案。拒绝未知参数，禁止擅改后执行。[evaluate_model.py:143–180](../echoagent-python/scripts/evaluate_model.py#L143) 分开统计分类、提案、准入、执行和交付，省略原始参数 | [模型故障分类和恢复](../echoagent-python/tests/test_guard_model_v7.py) |

## 验证记录

使用 macOS、Python 3.11.3、Corretto 17、MySQL 8.4.2 和演示身份。以下组别相互重叠，不能累加成新的测试总数。

- **工程回归**　Python 全量 925 项全部通过。Ruff 检查和格式检查通过。冻结契约一致，49 个方法与路径相符。离线工程断言 33/33。回环 HTTP、SSE 重连、五个强制退出场景与离线切换演练通过。进程在模型调用途中退出时返回 `RUNNER_LOST`，不会盲目重复调用。
- **独立反例**　此前审查的 16 组条件通过。另先冻结 [15 个新场景](../echoagent-python/tests/test_holdout_v71.py)，首跑 11/15。“评论先别算进去”“弹幕全部排除”反向取材，“还是算了”仍建草稿，三类材料全部排除仍读取反馈。修复后同一文件回归 15/15。文件 SHA-256 为 `46ed1727bc2fd182ad69a69bb1a5ec5f3061528c8bc26f2725e9ff9dccee61c6`。此后这批样本属于回归集。
- **模型**　[预设回复的 19 轮](round7-integration-scripted.json)全部通过工程断言。只读取技能、或只完成报告计划前两步即给结论，均返回 `EVIDENCE_REQUIRED`。真实模型的[上次记录](ROUND7-MODEL.md)仍为 18/19。本次未重新运行 Qwen、BGE、真实视觉或语音模型，未调整向量召回阈值。
- **前端**　Vue 197 项通过，生产构建成功。存在 15 条 ESLint 警告及原有资源、样式和工具链提示。实际构建产物接到 Python 演示服务，回环请求核对 `/`、`/agent`、`/trace` 及每页 8 个 JS/CSS 资源，验证日查询、追问、报告、回读、视频片段与草稿。未做浏览器逐控件验收。
- **存储和网站**　临时 MySQL 验证单写者、12 次并发幂等请求、检查点恢复、记忆修订及来源删除。Java 读桥核对 24 份 NDJSON、12 个指标和两组 HTTP 测试。写桥验证回滚、超时、撤权及 ACK 后退出恢复，最终评论、弹幕各 4 条且计数吻合。网站测试重新编译 186 个 Java 源文件，在 Spring MVC 和 MySQL 中验证登录、退出 401、其他账号 404、换 JWT 恢复、停号及六条撤权读取路径。Redis 在线会话由替身提供。未跑完整 Maven 套件或全部生产中间件。

## Java 和 Python 仍有哪些差异

| 数据集 | 实际结果 | 怎样理解 |
| --- | --- | --- |
| [8 组 35 轮](round7-integration-turns.json) | Python 预设检查 35/35。终态一致 30/35，补答方式 34/35，至少一方有任务时类型一致 10/31，双端都有可比回执时范围一致 8/11，领域工具名一致 9/16 | 另有 4 轮仅单端有回执。与[上次数据](round7-turns.json)相比，评论分析新增一处类型匹配。弹幕概览仍与 Java 演示澄清结果不同。五个终态差异集中在前日追问、按日分析弹幕、查看上次报告、复合任务与第二项补答 |
| [普通演示](DIALOGUE_EVAL.md) | 20 个扩展场景终态、错误码、交付原因一致 11/20，开启画面必需策略为 12/20。三条日指标均一致。另 18 步有 17 步配对，终态 11/17，类型 4/13，日证据 3/6 | Java 普通演示缺少持久化时有一次 `STORAGE_REQUIRED`。近期、全量、小时范围一致，明确起止日期时 Java 澄清，Python 给出结果 |
| [临时持久化](../echoagent-python/scripts/compare_persistent.py) | Java MySQL 和 Python 文件 SQLite 配对 18/18，终态 13/18，类型 4/12，日证据 3/7。两端对全部、偏好、目标分别准确引用 3、2、1 条人工记忆 | 类型和日证据的分母取至少一端有值的步骤。脚本验证各自证据及账号隔离，两端并非共用事实库 |

## 升级和复验

新请求使用 `echovideo-python-v7.1`。[Service.restore](../echoagent-python/src/echoagent/service.py#L126) 拒绝旧 v7 的未规划排队请求。已冻结运行还需符合恢复条件、业务配置、上下文和检查点校验。两套旧 v7 的摘要上限分别为 1800 和 3500 字节，名称相同不能证明兼容。旧历史副本缺少精确引用范围时，复查同会话前序最多 50 轮的视频偏好授权。记录不完整、超限或相关授权失效时拒绝回读，可能额外挡住未引用该视频的旧答案。升级前保留原数据副本，优先排空在途任务。

在 `echoagent-python/` 的项目虚拟环境中执行。真实联调只使用独立临时数据和演示身份。

```sh
python -m pytest -q
ruff check . ../scripts
ruff format --check . ../scripts
python scripts/freeze_contracts.py --check
python scripts/inspect_routes.py
python scripts/evaluate.py
python scripts/evaluate_model.py
python scripts/smoke.py
python scripts/crashcheck.py
python scripts/rehearse_cutover.py
```

[35 轮对照命令](ROUND7.md#复现) · [18 步与持久化对照](DIALOGUE_EVAL.md) · [网站联调](ROUND7-BUSINESS.md)。网站联调脚本默认加载 Surefire 的类路径。也可以传 `--site-classpath-file`，文件中为一行含编译后网站类及测试依赖的本机绝对类路径，不随仓库提交。

**下一步**　先用独立模型和新口语样本重放视频报告、漏步和非法提案，固定双端业务快照核对日期、来源和证据，再验证真实 Redis 与完整网站。中文歧义仍受规则覆盖范围限制。合成脚本的通过率不能换算成真实意图准确率或整体还原度。
