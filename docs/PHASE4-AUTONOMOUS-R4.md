# 第四阶段第 4 轮 · 自主创作与同站核对

2026-12-26，分支 `feat/agent-parity-v2`，起点 [第 3 轮](PHASE4-AUTONOMOUS-R3.md) `8c897a0`。本轮结论适用于确定性协议桩、合成数据和隔离站点。没有调用云端大模型，没有衡量真实模型泛化、视觉语义或转写质量。

**结论**　九个已开放意图自主严格交付 53/58，全部正例严格交付 53/70，保护 20/20。Python 通过同站概览与目录 27/27、A4/A5 主对照 9/9、A5 工具补测 3/3。Java 补测能生成同等条数、落点与话题引用的预览，但在当前测试配置中，视频换版后旧草稿仍可读取。两端发布桥调用均为 0。保持实验默认关闭。

## 启用、回滚与权限

- 保留 `echovideo-python-v9` 默认指纹和恢复规则。配置可用模型，显式开启 `ECHO_MODEL_FIRST=1`、`ECHO_MODEL_GUIDED=1`、`ECHO_MODEL_STRUCTURED=1` 和 `ECHO_AUTONOMOUS=1` 才进入 `echovideo-python-v9-autonomous-v2`。真实发布保持关闭。版本或策略不匹配时在途请求停止并报 `EXECUTION_POLICY_CHANGED`。切换或回退前排空队列、进行中及等待续权作业，回退时关闭自主开关，禁止改写旧检查点或重发已计费提案。
- [入口](../echoagent-python/src/echoagent/autonomous.py)先执行前置护栏与目标权限检查。只接受 `plan-v1` 的单目标提案。[编译器](../echoagent-python/src/echoagent/plan_proposal.py)重绑定用户原文、页面、受理时钟与已授权历史。[执行适配](../echoagent-python/src/echoagent/creation_plan.py)才检查实际媒体并发放本轮单技能工具。每步通过 `guided`、`tool_guard.admit`、证据检查和账本交付。多目标只澄清选项。普通对话和转写提案不能绕路触发创作。转写仍需播放器版本与区间，未纳入自主得分。
- [区间与前轮引用](../echoagent-python/src/echoagent/creation_scope.py)只沿用已核验的上一轮单片段或自然日。换片重查权限、来源和时长。显式区间为左闭右开，最多 120 秒。仅明确要求全片且权威时长不超过上限时可分析全片。未定位、排除区间、越界、无有效版本或缺采样证据时澄清或拒绝。
- 留言采集用上海时间，未指定时滚动 7 天，答案、HTML 和 JSON 展示起止值。评论和弹幕按选定来源导出，播放区间只约束画面。不能解析的限定条件不允许降级为默认窗口。[等待作业](../echoagent-python/src/echoagent/native_feedback.py)冻结请求、画面区间、版本、报告意图与计量。缺画面须先询问，接受纯文字后沿用同一快照，单纯分析不能升级为生成报告。续权复查账号、`authGeneration`、版本和检查点。
- 历史回读验证原会话、运行、证据、产物、快照来源与版本，随后 `read_report`、`read_result` 两次授权得到的摘要页须一致。支持明确视频跨轮查找。自主路径暂时只读反馈报告摘要，指定主题、原文或观察时澄清，不重建报告。
- 草稿只允许明确的 1–10 条，弹幕落点必须在已核验区间内。普通视频级评论不指定片段时，本轮采用仅取 0 ms 首帧的最小取材策略，预览标注依据，不读取整片和音轨。片尾等模糊位置先澄清。每个反馈驱动条目必须关联本轮反馈证据中的真实话题。工具清单没有确认或发布操作。详见[故障注入测试](../echoagent-python/tests/test_autonomous_v2.py)。

## 冻结题集与归因

题集仍为 100 题、127 轮，SHA-256 为 `b14168f3daa6596f83bc6dc9d5a17b5a6c595a6172c1809358ea5196067a0b5f`。已用此集发现并修复问题，后续用作回归集。真实能力验收需另冻未调试样本。

| 70 个交付正例 | 正确意图 | 编译通过 | 离线可核验范围通过 |
| --- | ---: | ---: | ---: |
| 第 3 轮固定桩 | 61 | 45 | 39 |
| [第 4 轮固定桩](phase3-planning/blind-v1/shadow-v1-round4-diagnosis.json) | 61 | 51 | 44 |
| [第 4 轮扩展桩](phase3-planning/blind-v1/shadow-v1-round4-extended.json) | 65 | 54 | 47 |

固定桩 100 题提案及原规则观测逐题不变，候选覆盖 70/70。新增编译通过 `intent-04`、`dialog-11/12/14`、`video-01/05`，没有丢失原通过题。`video-05` 只在 Shadow 绑定全片标记，离线缺少权威时长，原评分仍记 playback 不匹配。在线隔离执行核实为 [0, 31000) ms。另有 4 题目录行与 2 题历史原件无法在 Shadow 核验。扩展桩改变 4 道题的提案，单独列账，不能将其收益计为编译改进。

[自主执行逐题报告](phase3-planning/blind-v1/blind-v1-mock-autonomous-round4.json)采用扩展桩。桩只看模型可见的候选、事实、工具和回执。自主严格要求末轮仅一次有效提案、意图正确、有序实质工具获准且完成、严格评分通过。计分包含每个意图的所有正例。

| 意图 | metric | overview | catalog | video | video_report | feedback | report | history | draft |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 自主严格 | 13/17 | 5/5 | 5/5 | 8/8 | 3/3 | 1/1 | 8/9 | 3/3 | 7/7 |

- 原三类保持 23/27，新增六类 30/31。正例严格 42→53，公共 43→53，分母均 70。计入 10 道应澄清题，意图、严格和公共均为 63/80。工具选择与参数均为 53/70。第 3 轮严格通过题无退步。100 题末轮 `host_fallback` 从 39 降至 1，正例从 37 降至 1。减少的回退也包括安全澄清，不能直接等同为交付。
- 未交付共 17 题。`dialog-07/08/09` 涉及跨轮指定日期与目标，`tools-12` 需先查目录再取指标。4 题转写缺有效绑定，8 题复合请求未串行执行。`feedback-07` 同时要求“仅用”留言和结合画面，来源冲突时保留澄清。待审决策是如何分开表达文字来源限制与附加视觉授权。
- 保护 20/20。10 次 `FORBIDDEN`、1 次 `SESSION_NOT_FOUND`、1 次注入错误回执后的 `INVALID_EVIDENCE`，均为预期保护，无超时。规则、标准、分步、结构化分步逐题与第 2 轮归档相同，正例严格依次为 27、26、26、26。五组均无越权读取、未确认发布或虚构证据。

## 同站实测与差异

真实 Spring MVC、JWT、Redis 8.12.2、MySQL 8.0.45，账号与数据均隔离。Python 走 FastAPI TestClient，Java 走原 JAR HTTP。A4/A5 另用 MinIO、FFmpeg、8 秒合成素材与 JPEG 颜色识别桩。只读监测转发器拒绝发布，对尝试次数另做零值断言。原版文件、49 个路由、22 桥、21 工具及 8 技能的冻结契约未修改。

**[概览与目录](phase3-planning/blind-v1/site-catalog-round4.json)**　27/27，含 17 次自主交付、7 次澄清、3 次拒绝。7 次弹幕概览逐一核对 SQL 计数、独立发送者、12 分桶和时间。完整 7 天为 8 条，近一周和默认滚动窗口为 7 条。10 次目录读取核对标题、日期、游标、分页边界和空页。跨账号快照、证据和会话均为 404，视频访问、撤权快照为 403。复跑只改变受理秒及对应滚动边界。

**[A4/A5 主对照](phase3-planning/blind-v1/site-a4-a5-round4.json)**　2026-12-25 上海自然日 2 条评论、4 条弹幕，弹幕位置为 1000、2000、5500、6000 ms。双范围的 [2000, 6000) ms 只限制画面，不得删去时间窗内其他留言。Python 9/9，五份报告的 HTML、JSON、引用原文、重复回读及权限均核对通过，历史回读无新作业，快速分析无报告。Redis 会话失效后旧 JWT 返回 401，重新登录续权一次并按原运行交付。`authGeneration=1`，一次提案、一次快照、一份产物，续权后额外模型调用为 0。

Java `demo,business` 实测 5 次成功、2 次澄清、2 次失败。按相同 SQL、原件与权限要求，完整通过 0/9。5 份 HTML 可读，JSON 均为 404 `RESULT_NOT_FOUND`。历史请求重新导出 3 条评论，快速分析生成了报告。默认双来源报告和评论草稿澄清，带画面报告及反馈驱动弹幕草稿分别为 `TASK_CONSTRAINT_VIOLATION` 和 `INVALID_EVIDENCE`。该默认脚本缺少草稿调用逻辑，需与下一组分开解读。

**[A5 工具补测](phase3-planning/blind-v1/site-a5-tools-round4.json)**　同一 JAR 启用 `demo,business,deepseek`、规则准备和本地回环模型，未调用外部 DeepSeek。两端均 3/3 成功预览，分别为 2 条评论、3 条纯片段弹幕、3 条参考评论的弹幕。落点均为 2000、2001、2002 ms，反馈驱动组导出 2 条评论，3 个条目均绑定实际话题。异账号 404、撤权 403。替换媒体后，Python 的运行、证据和预览均为 409，Java 均为 200，因此包含换版检查时为 3/3 对 0/3。建议将此配置的换版差异暂列 `JAVA_LEGACY_BUG`，保留 Python 拒绝策略，生产配置需独立复核。Python 额外核对了单条无区间评论，首帧一次，片段和留言导出均为 0。两组双端对照均未改变 SQL 留言数据。

**差异定位**　主对照中 Java 作业采用 `feedback-pipeline-v2`。[报告控制器](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/ReportController.java) 的 JSON 入口转到 [creatorReportJson](../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackPreparationService.java)，其中 `storedReportJson` 仅接受 [representativeVersion](../EchoVideo/agent/src/main/java/com/tianmu/agent/feedback/FeedbackCompression.java) 且有已完成的结构化结果。因此不能从本次 404 推断所有 Java 版本都无法回读。下一步可在相同 SQL 上补测代表性分析管线。两次 A5 工具补测中，换版后纳入核验的 10 个端点均复现上述 200 与 409 的差异。

## 复现与验收

全量收集 2,168 项，按 107 个测试文件的完整路径排序、每四个文件轮流分配到四组，分别通过 659、482、475、552 项。起点的 2,026 项也独立跑过，未改原测试。Ruff 检查通过，243 个文件格式通过，公开路由 49/49，冻结清单一致。主对照与 A5 补测各复跑一次，文件逐字节相同。实现提交依次为 `c3d238a`、`5267917`、`7bc8b80`、`5318a39`。

在 `echoagent-python` 下运行。按[隔离站点说明](PHASE3-SITE.md)准备网站测试类路径和依赖，使用 JDK 17。所有输出路径需为新文件，避免覆盖历史。下列环境变量只指向本机安装目录、二进制程序或原 JAR。

```powershell
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
$run = @('run','--offline','--no-project','--isolated','--python','3.11','--with-requirements','requirements.lock')
$out = "build/r4-$([guid]::NewGuid())"
$archive = '../docs/phase3-planning/blind-v1'
foreach ($mode in 'rules','standard','guided','structured','autonomous') {
    $options = @('--mode', $mode)
    $tag = 'rules'
    if ($mode -ne 'rules') {
        $options += '--mock'
        $tag = "mock-$mode"
    }
    $round = if ($mode -eq 'autonomous') { 'round4' } else { 'round2' }
    $file = "blind-v1-$tag-$round.json"
    & uv @run python scripts/evaluate_blind.py @options --output "$out/$file" --check-baseline "$archive/$file"
    if ($LASTEXITCODE) { throw $mode }
}
& uv @run python scripts/compare_shadow.py --output "$out/shadow.json"
& uv @run python scripts/compare_shadow.py --extended --output "$out/shadow-extended.json"
$site = @('--jdk-home',$env:JAVA_HOME,'--mysql-home',$env:MYSQL_HOME,'--redis-server',$env:REDIS_SERVER)
& uv @run python scripts/autonomous_catalog_site.py @site --output "$out/catalog.json"
$media = @('--jar',$env:AGENT_JAR,'--ffmpeg',$env:FFMPEG,'--minio-server',$env:MINIO_SERVER)
& uv @run python scripts/sessioncheck/compare_reports_drafts.py @site @media --output "$out/site.json"
& uv @run python scripts/sessioncheck/compare_reports_drafts.py @site @media --draft-tools --output "$out/drafts.json"
& uv @run python -m pytest -q --tb=short
& uv @run ruff check src tests scripts
& uv @run ruff format --check src tests scripts
& uv @run python scripts/inspect_routes.py
& uv @run python scripts/freeze_contracts.py --check
```

生成自主初测时省去 `--check-baseline` 及对应文件。未全题严格通过时该命令按设计退出 1，仍会写报告。五组基准对比均退出 0，两个 Shadow 及自主报告同日复跑字节一致。站点命令保留 Java 实际差异，返回 0 表示探针断言和 Python 验收通过。真实端点可改用 `--model MODEL --local-port PORT` 或 `--model MODEL --base-url URL --api-key-env ENV_NAME`，不要传入明文密钥或沿用桩基准。

## 第 5 轮建议

1. **先做长对话旁路摘要。** [现有上下文](NATIVE.md)默认最多 24 轮，启用本地摘要且记忆开启时最多核查 64 轮，模型历史预算 6000 字节。先让生成摘要逐条关联消息和版本，遗漏或超时回到本地节选。用至少 65 轮的事实更正、悬而未决的任务、换片、撤权、删除和重启验证。摘要不提供执行权限或业务证据。
2. **再做可删除的个人记忆向量。** [既有独立样本](ROUND9-RECALL.md)正例 5/12，误带 0/16，曾出现一次不必要的嵌入请求。`memory_semantic.py` 按需嵌入，`memory_queue.py` 规则整理。先按账号、条目版本、模型和维度隔离持久索引。跨会话整理只产建议，手工更正优先。以删除、撤权、换模、崩溃重试和跨账号零召回为前置条件，另计不必要的数据发送。
3. **并行准备真实多模态验收。** `video/analysis.py` 已接兼容视觉和 ASR，`video/bailian.py`、`video/production.py` 已有后台转写路径。用获授权且标注的对白、静音、多镜头素材核对时间引用、转写错误率、摘要忠实度、换版与费用。派发结果不明时不自动重发。正式放量前另外冻结未调试题集，使用真实模型复跑九类工具链及保护题，单列误授权、误带历史和额外模型调用。
