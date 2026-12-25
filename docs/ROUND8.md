# 第八轮重构与验收

2026-12-25 · Python 0.8.0 · 分支 `haloerkay/round8` · [第七轮基线](ROUND7-INTEGRATION.md) · [工程交接](../HANDOFF.md) · [启动](../README.md)

**可以继续本地演示和隔离联调。建议保留原版 Java Agent，暂缓切换主线。** 站点、原版 Agent 和前端仍是仓库内的独立源码。第八轮主要改了 Python 执行与验证。分步工具和主题复核都默认关闭，网站登录与实际发布策略维持原样。

## 先看同一项任务到底查到了什么

| 检查 | 结果及能说明的范围 |
| --- | --- |
| [日期、追问与反馈来源](ROUND8-PARITY.md) | 18 组日历输入一致。固定昨天 4 条、前天 2 条，Python 满足 12/12 轮业务预期，Java Agent 满足 7/12。Python 走业务桥，Java Agent 使用投影了日指标的演示库。双方各自与预期比较。 |
| [回放旧的 35 轮](round8-turns.json) | Python 独立断言 35/35，双方终态一致 30/35，是否显式补答一致 34/35，任务标签仅 10/31 相同。不同维度不能相加。 |
| [网站 JDBC 对照](round8-snapshot.json) | 核对 12 个时间桶、零值、仅评论 5 条、仅弹幕 4 条、混合 9 条及历史回读。验证数据范围和引用。未比较两套模型的报告文笔。 |
| [偏好选择](ROUND8-RECALL.md) | 真实 BGE 的最后独立 22 题中，旧默认策略严格命中 2/8，负例误带 10/14。新默认门槛下为 3/8 和 1/14。放宽到 0.50 多一次正例错带，保持 0.90。早期 66 题曾参与调试，单列为回归。 |
| [真实会话与撤权](ROUND8-BUSINESS.md) | Java 网站登录、令牌替换、短时过期、停服、空库重启、视频撤权都在隔离进程复核。Redis 无法连接时，Python 读报告返回 503。令牌失效后七个读取入口均返回 401。原站同一个时长常量被分别按小时和天使用，未在本轮重设登录有效期。 |

例如“查视频1001昨天和前天的弹幕数”至少要检查两个日期、对应数值、返回顺序以及引用的证据编号。在默认演示库，两天都返回 128，日期串用可能不影响答案里的数字。[同一业务快照](ROUND8-PARITY.md)将日期绑定和数值分别检查。对上游自身会沿用旧日期的情况，保留 Python 的正确日期和差异记录。

## 让工具调用按依赖顺序进行

下图使用启用分步模式后的一条片段报告请求。读技能只授予工具范围，每次业务工具都需要新的真实提案。

```mermaid
sequenceDiagram
    participant U as 创作者
    participant P as Python 规划器
    participant M as 语言模型
    participant T as 受限工具
    U->>P: 给视频1001生成第1秒到第5秒的内容报告
    P->>P: 检查权限并确定视频、区间、报告要求
    P->>M: 只提供当前步骤和澄清入口
    M-->>P: 提出读取视频技能
    P->>T: 检查后读取技能
    P->>M: 给出分析工具和允许的区间
    M-->>P: 提出分析视频
    P->>T: 验证视频、时间与权限后执行
    T-->>P: 返回内容版本和本次证据
    P->>M: 请求引用本次证据生成报告
    alt 提案通过授权和证据检查
        M-->>P: 提出创建报告
        P->>T: 创建产物
        P-->>U: 返回报告及证据
    else 提前声称已完成
        P->>M: 在预算内重试当前步骤
        P-->>U: 再次缺少工具调用时返回失败
    end
```

按以下顺序复查代码。

1. Java 的 [AgentRuntime](../EchoVideo/agent/src/main/java/com/tianmu/agent/runtime/AgentRuntime.java#L205-L225) 和 [BusinessTaskExecutionPolicy.initialSkill](../EchoVideo/agent/src/main/java/com/tianmu/agent/application/BusinessTaskExecutionPolicy.java#L40-L62) 以及[initialTool](../EchoVideo/agent/src/main/java/com/tianmu/agent/application/BusinessTaskExecutionPolicy.java#L142-L152)是初始技能选择的参考。Python [guided.initial_skill](../echoagent-python/src/echoagent/guided.py#L30-L40) 和 [Session.bootstrap](../echoagent-python/src/echoagent/native.py#L80-L90) 在单日查数、双来源观众报告、已定位旧报告的明确主题或单一引号原文检索时预读技能。真实预读计工具事件，不冒充模型选择。
2. [guided.Step 与 next_step](../echoagent-python/src/echoagent/guided.py#L43) 根据任务条件和本轮回执限制可选工具及参数。误换视频、遗漏时间、跨轮证据均不能通过 [Session.preflight](../echoagent-python/src/echoagent/native.py#L239)。[旧报告精确回读](../echoagent-python/src/echoagent/guided.py#L14-L27)先获取已授权的报告回执，再固定原文关键词或主题序号。目录发现、其他历史请求和普通对话继续用原有策略。有效的复杂多工具方案可能需要更多轮次，分步模式也会限制模型自由选择工具。
3. [workflow.model 和 tool](../echoagent-python/src/echoagent/workflow.py#L101-L199) 发送工具选择要求。缺少调用的正文不进入下次请求，最多重试一次。与可纠正的参数错误共用两次上限。结果已经能由查数或视频证据直接表达时，省略最终模型改写。报告和草稿仍需对应工具与实际产物。发布必须单独确认。
4. [FeedbackRun.plan](../echoagent-python/src/echoagent/native_feedback.py#L31-L49) 先记在途状态，超时也计已尝试的调用，结果不确定时禁止直接重放。超过 80 个 UTF-16 单元的聊天搜索词和超过 1 小时视频上界的片段会在调用前被拦截。[针对性测试](../echoagent-python/tests/test_guided_v8.py)包含这几个反例。
5. [Service.restore](../echoagent-python/src/echoagent/service.py#L126-L179) 检查受理时的策略。v7 和 v7.1 的旧排队请求不会被新策略重新规划。旧任务存在封存结果、读取检查点或反馈作业时，仍要验证状态及配置。提前排空旧队列、备份数据，回退时用原版本和对应快照。

## 实际模型与脚本分开看

[固定 14 条任务](../echoagent-python/scripts/fixtures/turns_v8.json)使用演示身份与合成资料。先用模拟接口检查断言，再在同一轮内分别运行普通模式和分步模式。校准时发现公开视频 2001 允许查看画面，只有作者指标才需要作者权限。因此拒绝样例使用“查视频2001昨天的弹幕数”，公开视频阅读另有正例。输入在真实推理开始前确定，此后没有更换题目。

[评测代码](../echoagent-python/scripts/evaluate_tasks.py)对 9 个正例检查终态、工具提案与准入、证据、日期、片段、报告或草稿，另外 5 个检查澄清或拒绝且没有模型和工具派发。只读技能或生成一段声称已完成的文字无法通过正例。模型外的意图和权限拦截不能算作模型成功选工具。旧 19 轮脚本在两种策略下均为 19/19，只用于校验流程。

真实推理用 [Qwen2.5-0.5B-Instruct 固定版本](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct/tree/7ae557604adf67be50417f59c2c2f167def9a775)，权重 SHA256 为 `fdf756fa7fcbe7404d5c60e26bff1a0c8b8aa1f72ced49e7dd0210fe288fb7fe`。使用 PyTorch 2.2.2、Transformers 4.46.3、CPU 4 线程、线性层动态 INT8、贪心生成，沿用模型模板。此环境与上一轮的 CUDA 环境不同。对话输入和业务资料均为合成样本，未使用云端密钥或真实用户数据。

[首次实测](round8-qwen-first.json)每次最多生成 192 个 token，本机同时运行回归测试。普通与分步模式各通过 0/9 正例和 5/5 停止场景。普通模式有 1 次超时、4 次截断，分步模式有 4 次超时、3 次截断。实际执行的预读技能没有被算成模型提案。单进程推理排队也能造成后续请求超时，因此不能从本次数字断言某种策略更慢。

第二次实测避开全量测试。两种策略的输出上限均为 96 个 token。[回环适配器](../echoagent-python/scripts/fixtures/qwen_server.py)在明确要求 `tool_choice=required` 时预填工具标签和 JSON 字段开头，工具名、参数值和闭合标签仍需模型生成。默认适配器没有这个提示，后端生产请求不拼接输出。复测同时改变了上限和提示条件，只能评价整组配置。

[单独运行的复测结果](round8-qwen-prefill.json)没有超时。两种策略仍然都是 0/9 正例、5/5 停止场景。普通模式有 5 个输出截断，分步模式有 8 个。只给出工具开头格式，不能让这个本机模型可靠地完成原生工具调用。

进一步在本地回环服务测试可选的语法约束。使用 `lm-format-enforcer==0.10.12`，每次从请求中所有已声明的函数及各自参数 schema 建立候选结构。生成时逐 token 屏蔽不符合结构的续写，保留请求澄清的选项。适配器不知道题号或期望答案，不代填工具返回值，只把模型实际生成、能解析的完整调用交给原执行器。拒绝不合规调用、验证权限、取证和落库仍由后端完成。

需要分清两种能力。分步模式下主机已经确定视频、日期和证据编号，固定参数的 schema 只有一个可选值。约束解码成功只能说明模型在这些限制下选了一个允许的调用且执行器完成了业务。问题理解、自由规划、多模态质量和草稿内容的好坏要另测。普通问答、口语意图分类、报告内部分析等非工具请求不使用这个约束。

| 实际 Qwen 运行条件 | 正例通过 | 澄清或拒绝正确 | 模型调用 |
| --- | ---: | ---: | ---: |
| 192 上限，普通工具 | 0/9 | 5/5 | 9 |
| 192 上限，分步工具 | 0/9 | 5/5 | 10 |
| 96 上限，普通工具 | 0/9 | 5/5 | 9 |
| 96 上限，分步工具与格式开头 | 0/9 | 5/5 | 12 |
| [96 上限，分步工具与语法约束](round8-qwen-grammar.json) | **6/9** | **5/5** | **17** |

语法约束轮通过了视频概览、2 至 6 秒片段、1 至 5 秒片段报告、单日查数、两天对比和带“不要发评论”的查数。只统计同一完整运行的结果。该轮复用前两轮已看过的题目，适用于诊断，不能推算新输入的成功率。

- “开头那段在演什么呀”返回澄清，未通过分类要求。分类没有走工具语法。
- 评论草稿已经完成技能读取和视频取证，本机生成下一步 33 个 token 用时约 61 秒，超过适配器的 30 秒超时。未交付草稿。
- 紧接着的评论反馈报告第一次调用超时。回环推理服务单线程处理 HTTP 请求，日志显示该次推理本身约 3.7 秒，但处理时客户端已超时。队列等待影响了这轮结果。

[单项诊断](round8-qwen-replay.json)把报告移到队首，两个任务分别使用独立的空库。报告的读技能、准备材料和生成报告提案通过，随后非工具的正文分析达到 96 个 token 上限并被拒绝。草稿仍在视频取证后超时。此记录保留失败，不替换整组数据。当前不建议将这套小模型配置设为默认值。

## 工程验收与复现

| 层面 | 实测 |
| --- | --- |
| Python 与契约 | 完整一轮 1,108 项通过。之后评测器新增 1 项，所在文件 10 项全部通过，最终收集到 1,109 项，Ruff 检查与格式通过。上游固定清单匹配，49/49 条方法与路径注册。保留 21 个工具、8 个技能的契约。 |
| 离线与恢复 | 33 条断言通过，灰度和回退脚本通过。强制中断覆盖调用在途、交付前、读检查点、取消和删除。没有切换真实流量。 |
| MySQL 8.4.2 | 独立空库验证单写进程、12 个并发幂等请求、事件顺序、重启、删除和记忆版本。LangGraph 重启后合成模型只派发 1 次，终止事件 1 个。 |
| 网站读写桥 | 四种读侧组合均读到 [4, 2, 0]。隔离写入后评论与弹幕各 4 条，计数和版本符合预期。真实 Redis 两次联调和原内存替身联调通过。 |
| 持久化双端旧脚本 | 18 轮能配对，终态 13/18、任务 4/12、日证据 3/7 一致。两端均可按全部、偏好、目标读回 3、2、1 条人工条目。[原脚本的比较限制](DIALOGUE_EVAL.md)仍然适用。 |
| Vue 和本地 HTTP | 197 项前端测试通过，生产构建完成。仍有已有的 ESLint 及资源体积告警。使用构建产物启动本机服务，`/agent`、`/trace` 各自引用的 8 个资源可取。实际 HTTP 和 SSE 验证日指标连续追问、反馈报告 HTML/JSON、回读、片段和草稿。未做整站浏览器验收。 |

仓库根目录执行 `python3 scripts/run_site.py assistant` 即可启动无密钥演示。以下命令在已按 [Python 服务说明](../echoagent-python/README.md)建好的 Python 3.11 环境中，从 `echoagent-python/` 执行。评测文件名须未被占用。

```sh
python -m pip check
ruff check . ../scripts
ruff format --check . ../scripts
python -m pytest -q
python scripts/freeze_contracts.py --check
python scripts/inspect_routes.py
python scripts/evaluate.py --output offline-v8.json
python scripts/evaluate_model.py --output scripted-v8.json
python scripts/evaluate_model.py --guided --output scripted-guided-v8.json
python scripts/smoke.py
python scripts/crashcheck.py
python scripts/rehearse_cutover.py
```

若要复现本地真实权重对照，请在单独环境准备上文列出的深度学习依赖和已校验的模型目录。模型权重、隔离数据库与临时编译产物不入库。回环服务仅用于测试，程序将合成材料发给指定端口。

```sh
python scripts/fixtures/qwen_server.py --model-dir "$MODEL_DIR" --port 18477 --cpu-int8 --threads 4 --max-new-tokens 96 --prefill-required
```

另开终端，在项目 Python 环境执行下列命令。去掉服务端最后两个参数可复现首轮解码设置。评测过程不读取真实账号，任一分步场景未通过时会保存报告并以非零状态退出。

```sh
python scripts/evaluate_tasks.py --local-port 18477 --model Qwen2.5-0.5B-Instruct --output tasks-v8.json
```

复现语法约束实验时，在隔离的推理环境加装上面的可选包。先停止占用同一端口的前一次测试服务。以下两条命令分别在推理环境和项目环境执行。评测页只记录模型提案、宿主决策、工具名、检查项及状态，不含完整提示或参数。

```sh
python scripts/fixtures/qwen_server.py --model-dir "$MODEL_DIR" --port 18477 --cpu-int8 --threads 4 --max-new-tokens 96 --grammar-required
python scripts/evaluate_tasks.py --local-port 18477 --model Qwen2.5-0.5B-Instruct --guided-only --output tasks-v8-grammar.json
```

## 后续优先级

1. 在支持工具选择约束的独立模型上重放新样本。先核对分类、提案、真实执行和最终产物，再看耗时、上下文预算和建议内容。保持显式澄清、拒绝和单独发布确认。
2. [同一数据快照](ROUND8-PARITY.md)继续扩展到旧报告逐条引用、视频版本、各自默认窗口和撤权后的历史副本。优先修实际选错视频、日期或原文的情况。单纯统一工具名称不能证明行为相同。
3. 单独确认站点令牌有效期与运维要求，增加真实多节点 Redis、队列与对象存储故障演练。在经授权的真实媒体上验收字幕、画面和反馈引用。当前联调不能替代这些验证。
