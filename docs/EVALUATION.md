# EchoVideo 助手的离线评测

[执行脚本](../echoagent-python/scripts/evaluate.py) 将 [24 个场景草案](../EchoVideo/agent/eval/scenarios.json) 与 [7 条工程绑定](../EchoVideo/agent/eval/engineering-cases.json) 映射到可执行的 Python 用例。一次完整执行包含 **33 项去重后的行为检查**。某些检查同时验证连续几轮对话，有些场景需要多个检查。原版草案的状态、基准和评分文件均保持不变。

## 运行

在仓库根目录进入 Python 服务，使用 Python 3.11 和已安装锁定依赖的虚拟环境。

```sh
cd echoagent-python
python scripts/evaluate.py --output build/evaluation.json
```

不指定 `--output` 时，标准输出只含 JSON，pytest 进度输出到标准错误。脚本使用内存或临时 SQLite 库、站内模拟身份、合成视频和受控模型响应，清理当前进程的 `ECHO_*` 和 `PYTEST_*` 配置，禁用第三方测试插件自动加载。无需业务凭据或模型密钥。

## 读报告

| 字段 | 含义 |
|---|---|
| `contract` | 对照公开方法和路径、21 个工具和 8 个技能的描述。49 条路由结构相同不能证明所有参数、错误分支和响应都相同 |
| `scenarios` | 每个草案的原始状态、本轮局部断言、对应测试节点和明确未评测项。操作性场景由取消、失权、重启等状态变化触发 |
| `engineering` | 单独列出 7 条原版工程定义在 Python HTTP 服务中的绑定结果及原定义的限制，重复节点仅运行一次 |
| `checks`、`counts` | 按 pytest 节点记录结果及去重总数，可以用 `python -m pytest -q '节点全名'` 重跑单项 |
| `inventories`、`source_sha256` | 两份规范的规范化 JSON 摘要，以及 Python 源码、依赖清单、测试、评测脚本和描述清单的指纹，用于复核同一候选版本 |

整体通过要求退出码为 0 且 `status` 为 `PASS`。跳过或缺失的检查、重复节点、准备与清理失败、草案或工程输入发生变化、执行期间检测到源码变化，都不能产生通过结论。已有报告在新一轮开始时会原子替换为 `INCOMPLETE`，进程中断后请重新运行。输出路径不能覆盖普通文档或规范文件。

## 证据边界

- [运行与视频场景](../echoagent-python/tests/test_scenario_runtime.py)检查数量、日期、页面上下文、视频采样区间和等待中的取消。对“改查前天”复验同一会话的视频编号及实际查询日期。
- [反馈场景](../echoagent-python/tests/test_scenario_feedback.py)检查墙钟和播放位置、全量分布与缺失数、建议引用及不可信弹幕。覆盖前 48 条与全量峰值不同的输入。
- [工程绑定](../echoagent-python/tests/test_engineering_cases.py)实际调用 Python HTTP 接口并检查权限、证据和唯一终态，统计源使用可控值。
- [第四轮补充](../echoagent-python/tests/test_evaluation_v4_behaviors.py)检查指标故障不能误报零值、同一账号的共享分析等待者被撤权、预算阻断、未知用量，以及重启后通过新身份校验重读报告、证据和续传事件。

报告把 `semantic_quality`、`external_providers` 和 `production_equivalence` 保持为 `NOT_ASSESSED`。这些断言只覆盖列出的本地行为，不能用检查通过数换算真实模型准确率或生产等价率。真实数据库对照和原 Java 服务双跑需分别记录。
