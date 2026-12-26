# 第 18 轮源码差异审计与修复

2026-12-26 上海时间。以 `7f8ad42` 为起点，保留 Vue 前端、Java 社区业务后端、22 个内部桥和 Python 默认运行策略。只处理能在原版实现或原版测试中找到依据、能复现用户可见差异的功能。本轮未接入外部模型，未跑能力评测。

## 审计结论

沿用[公开接口核对表](PHASE7-CONTRACT-SITE-R11.md)和[第 17 轮运行机制](PHASE7-ADAPTIVE-R17.md)，核查请求准备、工具可见性、回执、交付、后续会话与记忆。49 个端点已经注册，主要遗漏在一条请求跨模块传递时。典型情况是前端已能显示数据说明，旧 Python 却始终返回空数组。以下按能复现的行为列出修复。源码路径相对于 [Java Agent](../EchoVideo/agent/src/main/java/com/tianmu/agent) 和 [Python Agent](../echoagent-python/src/echoagent)。

| 用户操作 | 原版依据 | 本轮补齐的行为 |
| --- | --- | --- |
| 问身份或能力，使用自定义常见问题 | [business.json](../EchoVideo/agent/src/main/resources/faq/business.json)、[demo.json](../EchoVideo/agent/src/main/resources/faq/demo.json) | `query.py` 与 [faq.py](../echoagent-python/src/echoagent/faq.py) 核对 3 条内容、24 种问法、版本和原文。业务配置可在启动时替换整库。 |
| 不写书名号找作品，追问同系列，按发布日看评论 | `preparation/VideoDiscovery.java`、`AiFirstTaskPlanner.java` | [video_discovery.py](../echoagent-python/src/echoagent/video_discovery.py) 优先保留明确 ID 和历史回指。模糊或多候选需确认。按作者目录核验发布时刻，区分作品发布周、留言采集期和播放区间。缺时间或区间冲突先澄清。 |
| 激活技能后查看工具和分页资源 | `skill/SkillCatalog.java` | [catalog.py](../echoagent-python/src/echoagent/catalog.py) 只展示已授权工具及其输入约束，返回资源摘要、长度与按 Unicode 码点计算的游标。 |
| 查看指定片段的弹幕高峰、报告配图和写作依据 | `feedback/FeedbackPlaybackTrend.java`、`FeedbackReportWriting.java` | [reports.py](../echoagent-python/src/echoagent/feedback/reports.py) 从核验后的区间起点分桶，排除右端点并截短末桶。未知和越界位置不参与高峰，仍保留文字证据。[editorial.py](../echoagent-python/src/echoagent/feedback/editorial.py) 约束画面对照、主题摘要与拟回复的来源，无有效依据不生成对应断言。保留旧阶段恢复格式。 |
| 先看简短反馈，再说“帮我生成报告” | `application/Stage7bQuickChatNudgeTest.java`（原版测试） | [followup.py](../echoagent-python/src/echoagent/feedback/followup.py) 只给符合条件的答复加提示。先前说过不需要报告，补完视频编号也不提示。续接复核紧邻同会话的快照、范围及权限，不重新导出留言或额外读画面。换片、撤权和证据不一致会停止。 |
| 查报告里的原话、父评论和数据截止日 | `application/HistoricalReportReader.java`、`core/AgentTypes.Answer.modelText`、`adapters/storage/MysqlRunRepository.java` | [quotes.py](../echoagent-python/src/echoagent/feedback/quotes.py) 从获准快照给出原话、可核实的回复上文、报告时间和截止日。宿主直接交付，`userOnlyText=true`。授权快照和 SSE 保留展示内容，会话消息仅保存交付说明，检索后不再向模型发送原话。 |
| 核对数据口径、时点和证据局限 | `application/EvidencePresentation.java`、`DeliveryService.java` | [evidence_presentation.py](../echoagent-python/src/echoagent/evidence_presentation.py) 从已校验回执生成 `answer.dataNotes`。区分真实日指标、目录与历史查询、反馈快照、音频转写及采样画面。缺时间不补当前时间，无转写不推断无音轨。 |
| 管理偏好、翻页检索、删除会话 | `memory/MysqlPersonalMemoryStore.java`、`MemoryKeywords.java`、`MemoryRecallPlan.java`、`MemoryLedger.java` 及 `MysqlRunRepository.java` | [memory_policy.py](../echoagent-python/src/echoagent/memory_policy.py) 在同一写事务核对每账号 1,000 条有效记忆配额，支持过期释放、全半角规范化、英文词边界、汉字词项、主题列表与有来源的翻页。不存在或其他账号的会话删除返回 `404 SESSION_NOT_FOUND`。 |

## 兼容与回退

- 默认仍为 `echovideo-python-v9`、`ECHO_ALLOW_PUBLISH=0`。新增 `ECHO_FAQ_FILE` 默认空，仅业务模式接受。使用与原版业务 FAQ 相同的 UTF-8 JSON 数组，最大 1 MiB。重复键、重复问题、无效条目或不可读文件使启动失败。自定义库的摘要随运行策略保存。更换或移除配置前排空在途请求，重启后生效。
- 默认技能分页保留旧 `page` 三字段，完整字段在 `resource_page`。自适应路径直接使用完整 `page`。个人记忆保留既有每页 3 条和更新版本 0 返回 409 的兼容行为。
- 采用[已裁决差异](PARITY-DECISIONS.md)中的有限统计窗口、换版拒绝等约束。标题检索限有明确线索的表达。写作中的画面对照需能回到确切观察，未复刻 Java 分词器和全部模糊打分。
- `test_native_tools.py` 的历史原话测试去掉了一次多余的脚本回复 `done`，保留原命中断言，并新增调用次数和仅用户可见标记检查。首次回归发现标题提取误判历史指代和数字前置视频 ID，修正了选择优先级，保留全部旧用例的预期。

## 工程复跑

代码提交为 `a296d18`、`8503be4` 和 `2959726`。最终选取 142 份功能测试文件分 8 组运行，Python **3,942 项通过**，含本轮 5 份专项的 **204 项**，无失败或跳过。Vue 助手 **206/206**，Ruff 检查及 349 文件格式核对通过，公开路由 **49/49**，冻结清单一致。复跑采用本地确定性夹具，未对真实模型的语言理解能力、实片语义质量或部署环境作结论。测试仅证明所覆盖的行为，无法推出整体还原百分比。

从仓库根目录运行。Python 环境使用 3.11 和仓库锁定依赖。

```powershell
npm.cmd --prefix EchoVideo/front run test:agent
Set-Location echoagent-python
$env:PYTHONPATH = 'src'
$tests = @(Get-ChildItem -Path tests -Filter 'test_*_v18.py' | ForEach-Object { $_.FullName })
python -m pytest -q @tests
python -m pytest -q tests/test_metric_history_v3.py tests/test_autonomous_v2.py tests/test_native_tools.py
# 完整复现本轮功能测试的选集。若系统缺少 OpenSSL，加入 Git for Windows 自带目录。
if (-not (Get-Command openssl.exe -ErrorAction SilentlyContinue)) {
    $gitRoot = Split-Path -Parent (Split-Path -Parent (Get-Command git.exe).Source)
    $env:Path += ";" + (Join-Path $gitRoot 'usr\bin')
}
$files = @(Get-ChildItem -Path tests -Filter 'test_*.py' |
    Where-Object { $_.Name -notmatch 'blind|_eval|holdout|shadow|scenario|engineering_cases|^test_(dialog_v9|preparation|guard_model_v7)\.py$' } |
    Sort-Object Name | ForEach-Object { $_.FullName })
python -m pytest -q --tb=short @files
ruff check src tests scripts
ruff format --check src tests scripts
python scripts/inspect_routes.py
python scripts/freeze_contracts.py --check
```
