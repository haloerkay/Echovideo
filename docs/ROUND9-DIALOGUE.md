# 第九轮对话理解与补答

这轮分别核对两个问题。用户在切换视频、追问日期时，系统有没有改变未获确认的条件。口语请求不带明确工具名时，模型有没有正确判断意图并实际取得对应证据。以下验证采用合成数据，表格中每个分母只覆盖所列场景。

## 业务边界

| 场景 | 处理方式与源码入口 |
| --- | --- |
| 指代与切页 | [Service.prepare](../echoagent-python/src/echoagent/service.py#L310) 只从本会话相邻的上一轮取回重新鉴权的上下文。[previous_video](../echoagent-python/src/echoagent/query.py#L159) 进一步核对终态、回答引用、证据所属运行、账号和视频。刚才那条与当前页冲突时先澄清，明确说“这个视频”时可以采用当前页 |
| 切换目标 | [query.execute](../echoagent-python/src/echoagent/query.py#L366) 只在上一轮有已验证的单日指标、当前明确点名另一个视频时沿用原日期，另行核权和取数。上轮的值、权限及证据编号不随目标转移。单纯复述仍然需要原指标属于当前账号 |
| 补答与省略 | [native_dialog.resolve](../echoagent-python/src/echoagent/native_dialog.py#L142) 阻止选择任务时改写已经确认的视频。只有日期的追问在评论或画面分析之后先澄清，不会自行改成弹幕计数。[播放定位](../echoagent-python/src/echoagent/video/playback.py#L26) 区分“刚才那条视频”和“刚才的画面” |
| 时间冲突 | [query._OTHER_TIME](../echoagent-python/src/echoagent/query.py#L27) 与 [windows.UNRESOLVED](../echoagent-python/src/echoagent/windows.py#L59) 共同约束按日比较。两个自然日中若还限定小时或午后等时段，不能自动按两整天取数 |
| 口语意图 | [planning._route](../echoagent-python/src/echoagent/planning.py#L394) 遇到单独的片段名称、混合弱线索或指令干扰时先澄清。[planning._goal](../echoagent-python/src/echoagent/planning.py#L84) 在拆分多个任务时保留口语提问，避免后面的一条明确命令覆盖前面的提问 |

### 分类与取证分开验收

[planning._interpret](../echoagent-python/src/echoagent/planning.py#L233) 先确认唯一视频、相应访问权和可执行的计划，再发起一次计入准备阶段的分类请求。请求不带工具。模型只能确认当前候选或返回 `clarify`。默认读取单一文本标签，启用结构化配置后通过 [Model.classify](../echoagent-python/src/echoagent/model.py#L47) 使用同样两种选择。错误格式、错误标签、夹带工具调用及适配器超时均不授权工具执行。已经发出请求并形成观测时，失效结果记为 `invalid`。

沿用 [evaluate_tasks.measure](../echoagent-python/scripts/evaluate_tasks.py#L27) 的分类判断。第八轮 `first-scene` 仍需真实的 `video` 候选和肯定决策，随后还要有通过检查的工具提案、执行和同一视频的证据。第八轮该条记录 `classification=null` 仅说明没有取得可用决策，单凭这一字段不能定位到模型选错、超时或截断。专项测试通过脚本化响应分别覆盖正常判断、主动澄清、分类失败和实际取证，不据此推断独立模型的口语理解效果。

## 独立样本首测

2026-12-25，先冻结五个对话模块，再打开[独立题目](../echoagent-python/scripts/fixtures/dialog_blind_v9.json)。[评测脚本](../echoagent-python/scripts/evaluate_dialog_v9.py#L53) 将每题最后一条业务要求分别映射到交付、拒绝、澄清或范围约束。每题新建会话，后续问题保留同一个会话编号。如前一轮要求补答，脚本同时传回该轮编号。每轮核对事件连续性、唯一 DONE、模型用量和回答证据归属。使用默认演示账号、内存 SQLite，未接模型、网站或发布通道。

[原始首测记录](round9-dialog-first.json)包括 16 组、25 轮，其中 9 个前置轮均成功。每组只给最后一轮归类。最终状态为 3 轮成功、1 轮越权拒绝、12 轮需要补充信息。

| 分类 | 题号 | 结果 |
| --- | --- | --- |
| 交付业务结果 | 4、6、15 | 草稿保持 DRAFT，转查视频 1002 的昨天指标。沿用视频 1001 取画面证据。读取最近七天弹幕概览，未断言数量偏少 |
| 题目允许或要求澄清 | 1、2、7、8、9、10、11、12、13、14 | 覆盖相对追问、目标切换、反馈或画面后的日期、口语或复合意图、时段冲突、来源冲突与多个视频。均未直接交付业务结果 |
| 权限拒绝 | 3 | 请求切换至视频 2001 时返回 FORBIDDEN，没有回传私有指标 |
| 满足不读取媒体的约束 | 16 | 未调用用户视频工具。当前配置没有对话模型，故事未生成 |
| 未完成当天查询 | 5 | “今天呢”返回已结束自然日的限制，没有复用昨天的数据，也没有交付今天的结果 |

目前“再往前一天”“视频 1002 也帮我看看”和双日期比较后换片仍会澄清。演示日指标按[固定值 128](../echoagent-python/src/echoagent/business.py#L119)返回。这组题无法单靠数字揭示跨日误用，必须同时检查日期、视频和是否重新取数。评测没有核验所有自然语言表述的正确性。首测后冻结模块保持不变，本组题目后续应作为已知回归样本使用。

| 文件或清单 | SHA-256 |
| --- | --- |
| 独立题目 | `7c9a067c6c001647379e117dd0c82f5b4d8a27a8347e9c68469d63108730ca11` |
| 五个业务模块的[摘要清单](../echoagent-python/scripts/evaluate_dialog_v9.py#L27) | `76375d496af58cd1d06a8c9d650d61832264c27f4f41646df94020601a101c8c` |
| 首测脚本 | `d116295779ab7d79991a66452f89a0cfb85a0c51f6efc3b0a6079b8f597a61fe` |
| 首测记录 | `fe95e9718ccb72908e65b22f0cc4b00fac520e16efe33d0d888c54aca9071b0d` |

## Java 与 Python 对照

沿用[第八轮实验方法](ROUND8-PARITY.md#L12)，先独立启动 Java demo，再使用全新 MySQL 实例验证有不同日值的数据。本轮使用 Corretto 17.0.21.1、MySQL 8.4.2 和 Java Agent 0.7.0-SNAPSHOT。对照完成后回收临时服务和目录。

[8 组 35 轮对话](round9-turns.json)由 [compare_turns.py](../echoagent-python/scripts/compare_turns.py) 复跑。Python 的独立预期通过 35/35，以下双端比较值与第八轮一致。逐轮检查发现越权后的追问 `access` 第 3 轮增加了明确任务的澄清提示。`sources` 第 3 轮受实时窗口影响，时分秒变化，Java 仍从 1970 年开始，Python 仍按最近七天处理。其余逐轮记录一致。

| 比较维度 | 两端一致 |
| --- | --- |
| 终态、错误码和交付方式 | 30/35 |
| 是否显式补答 | 34/35 |
| 至少一端返回任务类型 | 10/31 |
| 双方均有可比较业务回执 | 8/11 |
| 至少一端含有领域工具 | 9/16 |
| 至少一端含有工具时的完整名称列表 | 0/33 |

[同一组日值和网站回执](round9-snapshot.json)由 [compare_snapshot.py](../echoagent-python/scripts/compare_snapshot.py#L284) 在新的隔离实例中重建。结果文件与同一上海业务日的第八轮记录逐字节一致。

- 固定时间短语 18/18 对齐。视频 1001 昨天有 4 条弹幕，前天有 2 条。把网站 JDBC 读到的两天日值投影到 Java 演示库，Python 直接通过本机业务桥查询。6 组 12 轮中，Python 符合业务预期 12/12，Java Agent 符合 7/12，其中双方都有 2 轮按要求澄清。
- 对照网站 Java JDBC 与 Python 回执，12 个时间桶逐一相同。评论 5 条、弹幕 4 条、两种来源合并 9 条，三组报告原文编号和历史回读校验都通过。视频 1004 有合法的零值回执。
- 以上样本用于检验日期、范围和证据。它们未覆盖真实用户数据或报告措辞质量，不能折算成总体复刻比例。

## 复核方法

[新增专项测试](../echoagent-python/tests/test_dialog_v9.py)共 65 项。与旧版分类、工具、对话、范围、权限、场景等测试联合运行 20 个测试文件，共 519 项通过。首测原始记录单独保留，复跑结果应写到新文件。执行时使用本项目的 Python 虚拟环境。

```sh
cd echoagent-python
python -m pytest -q tests/test_dialog_v9.py tests/test_preparation_v7.py tests/test_guard_model_v7.py tests/test_task_eval_v8.py
python scripts/evaluate_dialog_v9.py --output dialog-replay.json
```

`evaluate_dialog_v9.py` 不读取模型或站点连接配置，不使用现有业务数据库。实际时间按上海日期计算，跨午夜运行时须重跑。日报与区间需要核对目标、日期和范围，不能把不同时刻的滚动窗口按字符串直接比较。
