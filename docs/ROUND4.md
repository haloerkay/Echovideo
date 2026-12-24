# 第四轮迁移验收

2026-12-24 · Python 0.4.0 · [本地运行](START.md) · [离线评测](EVALUATION.md) · [第三轮记录](ROUND3.md)

**适用范围**　Python 版可以用来演示多轮问答、报告续接和互动草稿，也可以接入隔离的 Java 业务环境。保留 Java Agent 用于行为对照与旧数据读取。当前证据不足以直接切换生产流量。

## 在页面复核

```sh
python3 scripts/run_site.py assistant
```

在 [个人助手](http://127.0.0.1:8210/agent) 依次尝试以下操作。固定演示账号没有真实发布能力。

| 操作 | 观察点 | 实现与回归用例 |
| --- | --- | --- |
| 查询视频1001昨天的弹幕数，追问“那前天呢？” | 在同一会话切换业务日。演示数值可能相同，需看日期和证据 | [业务查询](../echoagent-python/src/echoagent/query.py) · [工作流](../echoagent-python/src/echoagent/workflow.py) |
| 给视频1001生成评论草稿 | 看到草稿卡片，逐条编辑并选择。确认后刷新页面仍显示发送状态 | [任务投影](../echoagent-python/src/echoagent/task_view.py) · [草稿回归](../echoagent-python/tests/test_task_view_v4.py) |
| 给视频1001做一份观众反馈报告 | 在默认模式查看报告与样本。指定完整起止时间时按上海时间取左闭右开区间 | [报告流程](../echoagent-python/src/echoagent/feedback/workflow.py) · [时间和授权](../echoagent-python/tests/test_feedback_v4_consent.py) |

用 Ctrl+C 结束默认演示，复用已安装的依赖和前端构建。

```sh
python3 scripts/run_site.py assistant --require-visual --skip-build
```

再次请求报告。演示服务无法提供真实画面，会询问是否仅分析已有留言。在同一会话回复“只看评论和弹幕”或“取消”。独立 Python 服务和开发站点通过 `ECHO_FEEDBACK_REQUIRE_VISUAL=1` 启用同一策略。[本地演示回归](../echoagent-python/tests/test_webdemo_v4.py)

## 关键边界

- **短期上下文**　[dialogue.project](../echoagent-python/src/echoagent/dialogue.py) 在明确追问时沿相邻普通问答向前读取，最多四组、6000 个 UTF-8 字节。只处理同一用户和会话，不将页面上下文、业务证据、关联个人记忆或疑似凭据作为普通对话历史。合格的上一轮回答可直接逐字复述。[上下文回归](../echoagent-python/tests/test_dialogue_v4.py)
- **条件恢复**　[Service.restore](../echoagent-python/src/echoagent/service.py) 检查受理时的策略。旧任务仅在策略兼容时按旧窗口继续，策略不同则停止。这个兼容分支只涉及 Python 任务。
- **缺少画面**　[consent.resolve](../echoagent-python/src/echoagent/feedback/consent.py) 核对会话、上一轮、原快照摘要、来源范围与视频权限。确认有效期从最初请求起算 24 小时。继续分析时保留原时间范围与留言快照，避免窗口滑动和重复调用。撤权、证据异常、版本冲突不会自动放行。
- **草稿交付**　[Vue 工作台](../EchoVideo/front/src/views/agent/AgentWorkspace.vue) 依据任务类型展示草稿卡片。Python 依据已保存的草稿和视频证据生成 `task.specification`，历史成功记录可在读取时补齐展示字段。界面收到 `creator.draft` 仅代表可展示，实际确认另行鉴权。

## Java 与 Python 对照

在同一台机器上用 Java 17 `demo` 分别对照 Python 的默认策略和缺画面确认策略。请求采用固定演示身份，脚本只访问回环地址。参见[启动 Java 演示](STATUS.md#双跑记录)与[对照脚本](../echoagent-python/scripts/compare_demo.py)。在 Python 虚拟环境内运行，按实际端口调整命令。

```sh
cd echoagent-python
python scripts/compare_demo.py --demo-port 18121 --verbose
# 重启 Java 演示后再比较另一种策略
python scripts/compare_demo.py --demo-port 18121 --verbose --require-visual
```

| 核对维度 | 默认 | 开启缺画面确认 |
| --- | --- | --- |
| GET 状态码和 JSON 同时相同 | 7 / 7 | 7 / 7 |
| 指定日期、昨天、播放页的查数证据一致 | 3 / 3 | 3 / 3 |
| 对话的状态、错误码、停止原因同时相同 | 7 / 10 | 8 / 10 |

**这些计数只描述固定样例，不能换算成全功能等价率。** 对照中仍观察到以下差异。

| 输入 | Java 演示版 | Python 版 |
| --- | --- | --- |
| 紧接上轮追问“那前天呢？” | 询问视频和日期 | 继承视频，按上海日期查询前天 |
| 查询视频1001前天的弹幕数 | 要求明确日期或起止时间 | 直接解析前天。改成具体年月日后两端查数相同 |
| 给视频1001做一份观众反馈报告 | 缺画面时询问是否仅看留言 | 默认交付报告。开启确认策略后与 Java 同为 `NEEDS_INPUT` |
| 播放页问“这个视频有多少弹幕？” | 从 1970 年开始统计 | 默认近七天。即使终态与演示数字相同，统计范围仍不同 |

部分成功请求的文字、事件分段和证据字段也有差异。上述对照没有给自由对话、视频理解或报告质量打分。

## 工程验证

| 验证层 | 本轮实际结果 |
| --- | --- |
| 接口与离线场景 | 49 组 HTTP 方法与路径匹配，冻结的 21 个工具和 8 个技能清单通过检查。24 个场景与 7 条工程绑定映射到 33 项去重行为检查，全部通过。这些用例与全量测试有重叠 |
| Python | 296 项测试通过，Ruff 检查与格式检查通过，依赖一致性检查通过。本机 HTTP 冒烟和离线切换演练通过 |
| 前端 | Vue 常规构建、静态预览构建、195 项测试通过。ESLint 无错误，仍有 15 条警告。12 个预览视频支持 HTTP 分段读取 |
| 浏览器 | Chrome 访问首页、播放页、个人空间、助手和 Trace。实际追问、显示 3 条评论草稿、编辑勾选 1 条、模拟确认、刷新回读状态、打开报告正文。移动视口复核助手与追踪页 |
| Java | JDK 17 构建网站和 Java Agent 成功。网站打包跳过测试。Java Agent 只运行 `Stage7bFeedbackFocusPipelineTest` 和 `GovernanceArchitectureTest`，合计 5 项通过。治理脚本通过 |
| [业务读取](../echoagent-python/scripts/bridgecheck/README.md) | 临时 MySQL 8.4.2，Java JDBC 读链路核对 24 份快照与 12 份指标。两种序列化设置下另经 Python HTTP 接口核对 6 次日指标和 2 份报告，含 SSE、重启回读、跨账号隔离及撤权 |
| [业务写入](../echoagent-python/scripts/writecheck/README.md) | 临时 MySQL 中评论与弹幕各提交 4 条并核对计数。覆盖重复确认、并发、冲突回滚、提交后超时和撤权重试 |
| [双向切换](ROLLOUT.md) | 独立写端执行 Java → Python → Java，共 4 次运行。核对会话、证据、报告、SSE 回放、冻结和过期请求键拒绝。未调整线上流量 |

## 复跑核心检查

从仓库根目录进入服务目录。以下为 macOS 或 Linux 命令。验证使用 Python 3.11，跨服务测试的额外依赖和步骤见上表链接。

```sh
cd echoagent-python
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock
python -m pip install --no-deps -e .
python scripts/freeze_contracts.py --check
python scripts/inspect_routes.py
python -m pytest -q
python scripts/evaluate.py --output build/evaluation.json
python scripts/smoke.py
python scripts/rehearse_cutover.py
ruff check . ../scripts
ruff format --check . ../scripts
```

## 尚未验证

业务桥测试使用受控身份与回环适配，未覆盖真实登录、JWT 与 Redis 会话全链路。未启动完整的 RocketMQ、Canal、Elasticsearch 和对象存储集群。未调用付费模型、真实语音或视觉服务，未导入历史生产数据，未进行生产压测、线上发布或真实用户切换。
