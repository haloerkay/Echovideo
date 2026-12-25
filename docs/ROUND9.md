# 第九轮重构与验收

2026-12-25 · Python 0.9.0 · `haloerkay/round9` · [第八轮基线](https://github.com/haloerkay/Echovideo/commit/da4a3e3270eb03e45b5ded13b03ad0ae93db6ec5) · [如何启动](START.md) · [工程交接](../HANDOFF.md)

**建议继续用 Python 助手做开发和验证，保留 Java Agent 对照。** 独立仓库包含网站、Vue、两套 Agent 和验证脚本。没有合并主线、替换线上流量或开启真实发布。

## 用户能感受到的变化

| 场景 | 第九轮行为 | 核对入口 |
| --- | --- | --- |
| 在 Vue 页面用本机模型 | 默认演示继续使用固定账号和合成数据。可单独接入本机模型做意图确认、工具调用和反馈归纳，失败不会偷偷改用脚本模型 | [启动参数](START.md#接入本机模型) · [webdemo.application](../echoagent-python/src/echoagent/webdemo.py#L35) |
| 上一条视频与当前页面冲突 | 指向刚才那条时先核对上一轮的授权、证据和页面。明确切换视频的日指标追问会保留日期并重新取数 | [多轮对话与失败样本](ROUND9-DIALOGUE.md) |
| 给特定片段写一条弹幕 | 将数量、已获准的主题和时间范围写入该步的参数定义。例子中第 2 秒到第 6 秒只能选 2000 至 5999 毫秒。越界在工具执行前拒绝。发布仍需单独确认 | [Step.schemas、Step.check](../echoagent-python/src/echoagent/guided.py#L50-L106) · [Session.preflight](../echoagent-python/src/echoagent/native.py#L239-L261) |
| 无权查看的视频被要求生成反馈报告 | 直接执行与原生工具路径均在首次保存分析作业前复核授权。过期凭据保留待重新授权的请求且不取数。被拒时只留下失败运行，无反馈作业、报告或草稿。运行中和交付时仍复核 | [workflow.prepare](../echoagent-python/src/echoagent/workflow.py#L66-L87) · [直接反馈流程](../echoagent-python/src/echoagent/feedback/workflow.py#L708-L794) · [拒绝与续权](../echoagent-python/tests/test_feedback_admission_v9.py) · [反例](../echoagent-python/scripts/fixtures/turns_v9.json) |
| 模型输出被截断 | 普通响应和 SSE 都拒绝执行截断的工具提案。若已收到用量则照计。追踪仅保留允许的结束类别。异常断流缺回执时不能推算实际用量 | [Model.invoke](../echoagent-python/src/echoagent/model.py#L58-L164) · [流式组装](../echoagent-python/src/echoagent/stream.py#L33-L111) · [回归](../echoagent-python/tests/test_provider_v9.py) |
| 拒绝套用偏好、切换主题 | 对明确拒用、主题歧义和仅局部相似的记忆更保守。仍有漏召回和个别退步 | [词项与向量对照](ROUND9-RECALL.md) |
| 媒体授权撤销 | 实测发现网站登录拦截器错误拦截专用撤销请求。仅对命中撤销处理器的完整 UUID 路径 POST 交给控制器校验专用令牌 | [媒体与授权](ROUND9-BUSINESS.md) · [控制器](../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/ContentProcessingController.java#L55-L56) |

### 结构化输出的边界

- 独立 Python 服务用 `ECHO_MODEL_FIRST=1`、`ECHO_MODEL_GUIDED=1`、`ECHO_MODEL_STRUCTURED=1` 逐层开启。默认全关。[配置校验](../echoagent-python/src/echoagent/config.py#L35-L42) 与 [执行策略](../echoagent-python/src/echoagent/ledger.py#L48-L66) 一起约束启用条件和恢复条件。
- 只有已绑定视频、已获授权且宿主可构造计划的弱意图，才有一次候选确认机会。模型可以确认当前候选或要求澄清，不能改换对象、添加任务。重复键、额外字段、拒绝消息或夹带工具的分类响应都不能授权执行。见 [Model.classify](../echoagent-python/src/echoagent/model.py#L47-L56)、[structured.label](../echoagent-python/src/echoagent/structured.py)。
- 默认单阶段反馈归纳的非空提案使用 [topic_schema](../echoagent-python/src/echoagent/feedback/stages.py#L64-L72) 和 [Calls.invoke](../echoagent-python/src/echoagent/feedback/stages.py#L150-L182)。本次材料 ID 是成员枚举，宿主再解析、核对编号并绑定证据。批处理和复核链保留原协议。约束格式不能保证建议符合原意。
- 结构化输出使用 `response_format.json_schema`。工具步骤继续用函数定义、`tool_choice=required` 和宿主校验。使用结构化输出时，[Step.prompt](../echoagent-python/src/echoagent/guided.py#L108-L132) 对参数已完全确定且未处于纠错或重试中的步骤，只发送当前步骤说明与当前请求。不重传此前的工具回执。需要生成草稿等自由字段时保留证据。还要求提供商接受 `parallel_tool_calls=false`，不支持这些参数的端点可能拒绝请求。验证失败、超时或模型要求澄清都不算完成业务任务。

## 真实模型对照

两组各含 [9 项业务任务和 5 项澄清或拒绝用例](../echoagent-python/scripts/fixtures/turns_v8.json)。[新组](../echoagent-python/scripts/fixtures/turns_v9.json)使用不同视频、时间范围、草稿条数、反馈来源与越权反例。输入在运行前固定。旧代码、改动过程和最终实现都在同台机器上运行，测试用的是实际 Qwen 推理与合成业务数据。只考察规定范围、调用和证据，不评判文字质量。机器同时有其他负载，个别回归检查与推理重叠。单次耗时和超时数不能当作性能基准，也不能用来推断换模型后的成功率。

**原始失败和修复依据。** [第八轮原代码](round9-qwen-control.json)在该引擎上正例 0/9，其中 8 次请求遇到提供商拒绝，另 1 次模型要求澄清。[第九轮首次旧组](round9-qwen-first-v8.json)、[首次新组](round9-qwen-first-v9.json)和[首次新组关闭结构化](round9-qwen-first-plain.json)的正例也都为 0/9。测试时另用固定的两工具请求逐步改变澄清问题的长度上界。上界 2000 触发 HTTP 400，日志指向语法重复次数过多。1000、500、400、256、128 均能完成语法初始化。这些请求只测初始化，不能算作业务交付。

改动只从分步工具的请求定义里移除该上界，保留宿主的 2000 限制，并省去已绑定参数的重复说明。[回归](../echoagent-python/tests/test_provider_v9.py#L231)确认超长问题不能执行。随后[一次中间版本复测](round9-qwen-compact.json)交付 1/9，澄清 1 项，超时 7 项。再缩小固定步骤的上下文并显式请求单个工具。未降低业务验收条件，单次模型读取超时仍为 30 秒。两组案例都经过开发复跑，不能当作未知样本推断。

| 代码与样本 | 业务交付 | 澄清或拒绝正确 | 收到用量的调用 / 全部调用 | 已报告输入加输出 token | 整组耗时 |
| --- | ---: | ---: | ---: | ---: | ---: |
| [第八轮原代码，旧组](round9-qwen-control.json) | 0/9 | 5/5 | 未记录/9 | 未记录 | 未记录 |
| [第九轮结构化，旧组](round9-qwen-regression.json) | 3/9 | 5/5 | 8/13 | 3426 | 257.2 秒 |
| [第九轮普通分步，新组](round9-qwen-plain.json) | 1/9 | 5/5 | 6/12 | 2662 | 240.5 秒 |
| [第九轮结构化，新组](round9-qwen-extra.json) | 2/9 | 5/5 | 8/13 | 3581 | 215.3 秒 |

- 旧组最终完成视频内容报告、单日查询和明确拒绝发布时的查数。两项视频描述、双日比较、预览和反馈报告超时，口语画面请求要求澄清。当前环境的引擎、模型和推理方式与[第八轮原实验](ROUND8.md)不同，不能据此把上轮报告的结果改写为 0/9。
- 新组结构化模式完成前天弹幕数和第 6 至 10 秒视频内容报告。双日比较、指定画面、区间弹幕草稿、双来源报告和带主题的草稿均超时。口语画面请求和两条评论草稿返回澄清。普通分步模式在这组只完成前天弹幕数。两种配置还存在上下文长度和单工具参数差异，不能把这一项差距归因于 JSON Schema。
- 两个结构化组共 18 个正例中 5 项按证据标准完成、10 项超时、3 项澄清。10 个反例均按预期处理。统计仅限这两组。报告和草稿的主题验证另有受控模型回归，**不能将整个工具链标为已等价替换**。
- 实际启动器以 Vue 正式构建接入同一推理服务，通过 HTTP 提交两条请求。“视频1002开头那段在演啥呀？”只调用一次分类并停在澄清。“查询视频1001昨天的弹幕数”一次模型调用，工具记录包含 `read_skill` 和 `query_video_metrics`，有证据、唯一 DONE 和可读取的追踪。此处使用演示业务数据。

### 额外核对一次需要补视频号的反馈报告

固定任务组里的模型没有走到主题生成，另行通过 Python 公共接口检查这一环。仍用相同推理配置和演示业务，重新启动模型进程。第一轮发送“出观众反馈报告，排除弹幕，参考画面”，没有指定视频，结果 `NEEDS_INPUT` 且无模型调用。第二轮用原 `sessionId` 和第一轮的 `replyToRunId` 补答“1001”。本次实测如下。

| 观测点 | 结果 |
| --- | --- |
| 模型请求 | 仅一次，携带 `feedback_topics` 的 JSON Schema |
| 最终交付 | `SUCCEEDED`，回答引用业务证据，两个请求各有一个 DONE |
| 产物回读 | 报告链接与文件编号相符，JSON 版本 `feedback-report-json-v1`。原文池 4 条，确认 3 条 |

该路径使用[补答后的直接执行](../echoagent-python/src/echoagent/feedback/workflow.py#L652-L706)，由服务选定视频和来源，实际模型只做主题提案。它不验证模型能否自主调用准备材料和生成报告这两个工具，未并入前面的分母。可在[本机助手](START.md#接入本机模型)使用同一会话复查，也可参考[范围保留测试](../echoagent-python/tests/test_feedback_sources_v7.py#L150-L158)。留言、画面均为演示数据。

## 复验本机模型

在仓库根目录以外准备已校验的 llama.cpp b10400 和 Qwen2.5-1.5B-Instruct-GGUF 的 Q4_K_M 权重。测试使用 CPU，单槽、固定种子、温度 0。推理引擎、硬件、对话模板与缓存都会影响重现。模型文件与推理二进制不在仓库中。

- 权重版本 `91cad51170dc346986eccefdc2dd33a9da36ead9`，文件 SHA-256 `6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e`。
- 引擎版本 `1f368f354`，macOS Intel 发布包 SHA-256 `dccb8eb50c797e3338cc55cacf943a51853b4cce09f6aa1c1a8fdc3efea74725`。

```sh
llama-server --offline --model "$GGUF" --alias Qwen2.5-1.5B-Instruct \
  --host 127.0.0.1 --port 18477 --threads 4 --threads-batch 4 --ctx-size 8192 \
  -ngl 0 --parallel 1 --seed 17 --temp 0 --jinja --no-ui
```

在另一终端进入对应版本的 `echoagent-python` 并激活项目环境。输出文件必须事先不存在。旧代码对照只执行第一条命令，在 [da4a3e3](https://github.com/haloerkay/Echovideo/tree/da4a3e3270eb03e45b5ded13b03ad0ae93db6ec5/echoagent-python) 的独立副本运行。其余三条在本轮代码运行。

```sh
python scripts/evaluate_tasks.py --local-port 18477 --model Qwen2.5-1.5B-Instruct --guided-only --output control.json
python scripts/evaluate_tasks.py --local-port 18477 --model Qwen2.5-1.5B-Instruct --guided-only --structured --suite v8 --output regression.json
python scripts/evaluate_tasks.py --local-port 18477 --model Qwen2.5-1.5B-Instruct --guided-only --structured --suite v9 --output extra.json
python scripts/evaluate_tasks.py --local-port 18477 --model Qwen2.5-1.5B-Instruct --guided-only --suite v9 --output plain.json
```

[评测器](../echoagent-python/scripts/evaluate_tasks.py#L27-L151)检查终态、唯一的 DONE、调用计数、实际提案、证据和报告或草稿。反例要求无模型调用、无工具执行跨度、无业务证据和无额外产物。只有应当澄清且实际进入 `NEEDS_INPUT` 的请求可以带宿主记录的 `ask_clarification` 标记。明细仅保留检查结果、调用类别、计数和耗时，不保存用户消息、模型正文、授权头或工具参数。服务报出的输入输出成对时才纳入 token 统计，旧版没有该统计。

## 工程验收

| 范围 | 验证结果与限制 |
| --- | --- |
| Python | 最终全量 1,267 项通过，包含 100 轮长会话、受控模型和拒绝与续权检查。依赖、Ruff、格式、上游契约清单和 49 个路由检查通过 |
| Vue 与 HTTP | 正式构建完成，保留现有 lint 和打包体积警告。助手相关测试 197 项通过。启动器加载正式构建，实际 HTTP 检查 `/agent`、`/trace`、8 个关联资源、查数、事件流及追踪。未进行浏览器逐按钮验收 |
| 合成场景 | 受控模型客观断言 19/19，离线评测 33 项通过。回退演练、本机 HTTP 冒烟、进程退出和取消等 5 个故障场景通过。没有实际切流 |
| 存储 | [check_mysql](../echoagent-python/scripts/check_mysql.py) 使用一次性 MySQL 8.4.2 空库，验证单写者互斥、12 个并发幂等请求、LangGraph 恢复、隔离、删除与记忆版本。恢复用一次合成模型调用，只有一个结束事件 |
| 双端持久化对照 | [compare_persistent](../echoagent-python/scripts/compare_persistent.py) 的 18 步均可配对，终态相同 13/18、任务类型相同 4/12、日指标证据相同 3/7。两端的手动记忆全部、偏好和目标分别引用 3、2、1 条。与下文其他样本集不能累加计分 |
| 写桥 | [writecheck](../echoagent-python/scripts/writecheck/check.py) 在隔离数据库验证评论、弹幕事务回滚、并发重放、超时、撤权、确认后进程退出。各提交 4 条，相关计数及弹幕版本均为 4。没有向真实账号发布 |

| 读桥 | [bridgecheck](../echoagent-python/scripts/bridgecheck/check.py) 首次在并行启动多个服务时触发 JDBC 连接超时。未改变连接配置，单独重跑通过。四种表结构均验证 6 条 NDJSON、日值 4/2/0、分布与报告。含点赞表两组另外验证 HTTP、SSE、重启、隔离与 SQL 撤权 |
| 媒体与登录 | [独立实例联调](ROUND9-BUSINESS.md) 验证网站签发令牌、Redis 断开与恢复、媒体对象换版、授权撤销和缓存失效。Java 专项 5 类共 22 项通过。画面为合成色块，HTTP 端检验 JPEG 像素。未评价真实视觉模型理解或真实语音识别 |

### 双端不同的 5 轮

[8 组 35 轮对照](round9-turns.json)里，30 轮的终态、错误码与交付方式一致。以下五轮解释了剩余差异。此处的原版为 Java demo，实际模型和真实业务数据可能改变双方结果。

| 输入 | Java | Python | 处理决定 |
| --- | --- | --- | --- |
| 那前天呢？ | 要求补充 | 给出切换日期后的日值 | 保留追问能力，用日值不同的快照另验 |
| 分析这条视频昨天的弹幕 | 要求补充 | 给出弹幕分析 | 检查来源和日期，不把评论并进来 |
| 查看上次报告 | 要求补充 | 返回历史报告 | 保持重新鉴权并按原证据回读 |
| 查数后只根据评论写弹幕草稿 | `INVALID_EVIDENCE` | 请求选择一项任务 | 保留澄清，目前仍不能在这一轮先后完成两项 |
| 第二项 | 要求补充 | 准备待确认草稿 | 保留所选来源和交付类型，不自动提交 |

[双端分析](ROUND9-DIALOGUE.md)另列任务类型、回执和领域工具的一致性。新独立 16 组中，3 组交付、10 组按条件澄清、1 组拒绝、1 组只满足不读取媒体的限制、1 组未完成当天查询。澄清不计为完成。偏好独立样本中，单用词项从 3/12 提升至 5/12，仍遗漏 7 个期望使用偏好的请求，并有单题退步。真实 BGE 在这组题上没有增加严格命中，其中一次无关提问也触发了本机向量请求。最终没选中任何偏好，仍应计入不必要的数据发送。

### 第 100 轮还能引用哪些内容

[长会话用例](../echoagent-python/tests/test_long_session_v9.py)在 SQLite 上将同一条故事会话连续推进到第 30、60 和 100 轮，阶段之间重建 Python 服务。看的是传给受控模型的上下文，未评价续写质量。

- 第 30、60 轮仍带开场设定和第 24 轮的更正。第 100 轮只回看第 36 至 99 轮，摘要覆盖第 36 至 95 轮，最近 4 轮以问答对保留。第 75 轮更正在摘要中，第 1 和 24 轮已退出窗口。
- 测量点的上下文不超过 6000 字节，摘要不超过 1800 字节。换题后不再带入旧故事，删除会话同步清掉摘要。见 [dialogue._chain](../echoagent-python/src/echoagent/dialogue.py#L147-L208) 和 [chat_digest.project](../echoagent-python/src/echoagent/chat_digest.py#L81)。
- 窗口内也只抽取部分原文。不要承诺长会话的每个细节都能逐字回读。

## 升级与下一轮

1. 新请求记录 `echovideo-python-v9`。切换前排空旧队列，保留快照与原配置。[Service.restore](../echoagent-python/src/echoagent/service.py#L126-L180) 拒绝按新策略重规划第八轮排队任务或未绑定反馈摘要的等待任务。已冻结的运行仍须通过策略与权限复核。[兼容测试](../echoagent-python/tests/test_guard_context_v7.py#L126-L145)
2. 下一轮用新的独立任务验证复合请求的顺序交付、问“再往前一天”和切换视频时的指代。保留授权、证据与发布确认边界。对当天指标先明确数据完整性和统计口径。
3. 用独立语料复核召回的漏选和错选。对已经授权的真实音视频标注字幕区间、画面和来源，单独评估建议是否忠于原文。未经验证不默认开启外部模型、向量召回或真实发布。
4. 网站会话的超长有效期仍需产品与运维共同确认，本轮没有改变默认寿命。单节点 Redis 故障测试不能覆盖集群、队列和多实例切换。
