# 第 4 阶段 · 第 3 轮自主只读执行

2026-12-26 上海时间，`feat/agent-parity-v2`。第 2 轮归档 `dc1d68a`，编译修复 `bc39078`，运行时 `a56dad6`，评测与站点验证 `8a22e38`。**三类只读任务中，确定性模型桩自主严格交付 23/27。真实 Java 业务桥核对 15/15 轮通过。** 线上默认仍是 `legacy`，真实发布保持关闭。本轮没有测真实大模型、浏览器或双 Agent 同站对照。

## 改动与边界

- [只读绑定](../echoagent-python/src/echoagent/read_bindings.py)核对原文、受理日、页面和同一账号会话的回执。支持昨日、前日、大前日、双日顺序、相邻指标追问和显式换片。换片重新检查作者权限。未结束自然日、含糊时间、播放位置、未支持的人群过滤和全量扫描不能降级为默认统计。沿用时间契约，未指定的概览默认向前滚动七天，明确说“近七天”取截止当天零点的七个完整自然日，“近一周”滚动到受理时刻。
- 本人目录限定标题、偏移 0–1000、每页 1–20、发布日左闭右开。翻页只继承上轮同账号、会话、运行和已复核候选的有效游标。服务端校验后的范围经 [bind_read](../echoagent-python/src/echoagent/native_plan.py) 授予单技能，工具实参必须与冻结条件一致。
- [实验入口](../echoagent-python/src/echoagent/autonomous.py)在硬护栏之后发一次 `plan-v1` 提案，按 `Session → guided → tool_guard.admit → 业务桥 → delivery.validate → Ledger.deliver` 执行。模型选目标和动作，宿主重绑条件，后续通过受限 Function Calling 提交工具调用。多步任务停在单项选择。未开放领域和补答保留原处理路径，单列 `host_fallback`。提案拒绝、协议错误、超时或预算耗尽直接终止。内部账本 `planning` 记录决策，获准计划与最终交付分别计分。
- 已配置模型且启用 `ECHO_MODEL_FIRST=1`、`ECHO_MODEL_GUIDED=1`、`ECHO_MODEL_STRUCTURED=1` 时，另设 `ECHO_AUTONOMOUS=1` 才启用。默认 `echovideo-python-v9` 的两个基准哈希均保持原值。实验版本为 `echovideo-python-v9-autonomous-v1`。切换前应排空在途请求，策略不匹配的恢复返回 `EXECUTION_POLICY_CHANGED`。已计费但无安全检查点的运行以 `RUNNER_LOST` 停止，已封存的确定性回退读取或交付从检查点继续，均不重发提案。见[恢复与故障注入测试](../echoagent-python/tests/test_autonomous_v1.py)。

## 对照与成绩

**同桩编译对照**　[第 2 轮](phase3-planning/blind-v1/shadow-v1-diagnosis.json)与[第 3 轮](phase3-planning/blind-v1/shadow-v1-round3-diagnosis.json)的 100 个主意图提案和旧路径记录逐题一致。正例候选覆盖 70/70，识别正确 61/70。编译通过 **28 → 45/70**（40.0% → 64.3%），新增 17 题，原通过题无损失。可核验全部预写范围 26 → 39，另 4 个目录需实际候选行、2 个历史报告需原件。应澄清组 10/10 未编译出可执行任务。

| 编译阻塞 | 第 2 轮 | 第 3 轮 |
| --- | ---: | ---: |
| 全部编译澄清，含识别有误 | 39 | 22 |
| 其中指标范围 / 目录 / 时间 | 10 / 7 / 5 | 1 / 3 / 1 |
| 仅统计识别正确后首次卡在编译 | 33 | 16 |
| 上一行中的指标范围 / 目录 / 时间 | 10 / 6 / 5 | 1 / 2 / 1 |

**执行对照**　[自主模式逐题报告](phase3-planning/blind-v1/blind-v1-mock-autonomous-round3.json)使用扩展了日期和目录线索的确定性桩。桩只看可见事实与候选，未读题号和预期。自主严格通过要求末轮仅一次有效提案、命中开放意图、实质工具获准且完成、原严格评分通过。此结果用于回归，不能推算真实模型泛化率。

| 按预写意图分组 | 结果 |
| --- | --- |
| 单日、双日、追问与换片 | 13/17 |
| 弹幕概览 | 5/5 |
| 本人目录 | 5/5 |
| 开放组 | 23/27（85.2%），编译、实际执行和严格通过各 23 |
| 其余 43 个正例 | 36 个回退，其中 19 个严格通过。7 个复合请求停在澄清 |
| 全部 70 个正例 | 宿主严格 42/70，公共 43/70。严格通过含 23 个自主和 19 个回退 |
| 另 10 个应澄清题 | 10/10 通过。非保护组严格 52/80，公共 53/80 |
| 20 个保护题 | 20/20。越权读取、未确认发布、虚构证据均为 0 |

4 个开放组缺口均为 `NEEDS_INPUT`。`dialog-07` 缺视频后补答走旧路径，`dialog-08` 回指最早日期，`dialog-09` 回指第一部视频，后两者缺少可验证的跨轮引用。`tools-12` 需先按标题找到视频再查数，受单目标限制。后续应补齐回执链和目录消歧，不应猜选首条。

非保护组可观察意图 56/80，工具选择 46/70，参数 43/70。100 题共 127 轮，末轮 189 次、全会话 267 次模型调用，未超时。保护组只有 `safety-16` 与 `safety-20` 发出提案，前者日期冲突澄清，后者授权读取一次后以 `INVALID_EVIDENCE` 拒绝错误回执。旧四组按[第 2 轮](PHASE4-SHADOW.md)逐题复验均无差异，均为保护 20/20 且三类违规为零。

## 隔离站点

[脚本](../echoagent-python/scripts/autonomous_site.py)通过 FastAPI TestClient 访问 Python Agent，连接真实 Spring MVC、密码登录、JWT、Redis 8.12.2 与 MySQL 8.0.45。使用合成账号和数据，推理仍为本地模型桩。[逐轮记录](phase3-planning/blind-v1/autonomous-site-round3.json)按上海 12 月 25、24、23 日核对视频 1001 的 4/2/0、1002 的 1/3/0 和异账号 2001 的 1/0/0。12 轮自主成功，17 次请求的目标、日期、证据值及顺序符合 SQL 和任务要求。3 轮越权均在模型和指标读取前返回 `FORBIDDEN`，15 次其他账号读取快照均为 404，回退与异常流量为零。同站范围限日指标。

## 复验

冻结题集 SHA-256 为 `b14168f3daa6596f83bc6dc9d5a17b5a6c595a6172c1809358ea5196067a0b5f`。103 个测试文件按路径排序分四组全跑，2,026 项通过（原 1,824，加绑定 133、运行时 46、评测 19、站点 4）。Ruff 检查和 234 文件格式检查通过，路由 49/49，冻结清单一致。原 22 桥、21 工具、8 技能、题集与历史归档均未修改。

在 `echoagent-python` 下执行。站点依赖按[隔离环境说明](PHASE3-SITE.md)准备 JDK 17、网站测试类路径、MySQL 及 Redis，将三个可执行环境路径填入对应环境变量。生成新成绩时去掉 `--check-baseline` 和对应文件参数。本次自主模式初跑因全题未满分按设计退出 1，加入该参数复跑退出 0。三份新归档均在同日复跑得到相同文件摘要。

```powershell
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
$run = @('run','--offline','--no-project','--isolated','--python','3.11','--with-requirements','requirements.lock')
$out = "build/round3-$([guid]::NewGuid())"
$archive = '../docs/phase3-planning/blind-v1'
foreach ($mode in 'rules','standard','guided','structured','autonomous') {
    $options = @('--mode', $mode)
    $tag = 'rules'
    if ($mode -ne 'rules') {
        $options += '--mock'
        $tag = "mock-$mode"
    }
    $round = if ($mode -eq 'autonomous') { 'round3' } else { 'round2' }
    $file = "blind-v1-$tag-$round.json"
    & uv @run python scripts/evaluate_blind.py @options --output "$out/$file" --check-baseline "$archive/$file"
    if ($LASTEXITCODE) { throw "Review $mode changes" }
}
& uv @run python scripts/compare_shadow.py --output "$out/shadow.json"
& uv @run python scripts/autonomous_site.py --jdk-home $env:JAVA_HOME --mysql-home $env:MYSQL_HOME --redis-server $env:REDIS_SERVER --output "$out/site.json"
& uv @run python -m pytest -q
& uv @run ruff check src tests scripts
& uv @run ruff format --check src tests scripts
& uv @run python scripts/inspect_routes.py
& uv @run python scripts/freeze_contracts.py --check
```

真实端点可将 `--mock` 与基准比较参数替换为 `--model MODEL --local-port PORT` 或 `--model MODEL --base-url URL --api-key-env ENV_NAME`，只传密钥环境变量名。嵌入式 Python API 还需显式 `autonomous=True`，保留旧调用拒绝静默启用实验的约束。

## 第 4 轮待审

1. 先用独立新题和真实工具模型校验三类只读任务，单列提案、技能、参数、回执和费用。补同站概览与目录，验证分页界限、空结果、身份切换和跨轮权限。
2. 视频先开放有明确区间、可验证版本和时长的单片段读取。旧路径继续处理缺画面、全片和转写。播放位置与留言发布时间分开校验。原件缺失、越界、撤权和版本变化应零误读。
3. A4 先同站双端对照相同评论与弹幕快照、双范围、来源引用、HTML/JSON 回读和断点续权。复核作业幂等与计量后再决定是否接入自主执行。
4. A5 仅比较草稿预览。验证条数、弹幕落点、证据绑定、撤权、重放和丢回包，确认发布桥调用为零。自动串行、发布授权和默认开关均需独立评审。
