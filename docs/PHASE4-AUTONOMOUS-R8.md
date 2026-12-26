# 第四阶段第 8 轮 · 自主规划 v3

2026-12-26 上海时间，`feat/agent-parity-v2`，起点 `fc5ab24`。运行时与专项测试 `efc4412`，评测与归因 `fd1f5af`，隔离 SQL 探针 `d8d832d`。

**[确定性桩正例严格交付 70/70](phase3-planning/blind-v1/blind-v1-mock-autonomous-round8.json)**，比[第 4 轮](phase3-planning/blind-v1/blind-v1-mock-autonomous-round4.json)增加 17 题，原 53 题全部保留。70 个末轮均有一次有效提案、获准工具和已核验交付，`host_fallback` 从 1 降至 0。另有 10/10 澄清、20/20 保护。**这 100 题已经参与调试**，本轮只验证协议、宿主和业务链路。没有接入付费模型或用新题验证泛化。无音轨、暂无完整转写也可能是正确交付。

## 启用与停止条件

- 默认 `echovideo-python-v9`，空配置 `contentHash` 为 `5ce76468cf61017e64d3b77923c2a3f1faf310bd6b88716c8d9c8eac97fc4510`。`ECHO_ALLOW_PUBLISH=0`。配置支持工具和结构化输出的模型，显式开启 `ECHO_MODEL_FIRST=1`、`ECHO_MODEL_GUIDED=1`、`ECHO_MODEL_STRUCTURED=1`、`ECHO_AUTONOMOUS=1` 才进入 `echovideo-python-v9-autonomous-v3`。外部接口、`plan-v1`、21 工具和 8 技能保持不变。部署前排空旧任务，v1/v2 在途策略不匹配时返回 `EXECUTION_POLICY_CHANGED`，回退默认路径时四个开关一并关闭。
- [回指](../echoagent-python/src/echoagent/metric_history.py)只读同账号、同会话的连续指标记录。补答必须指向紧邻的待补答运行，按完成时间核对 24 小时有效期。早期引用最多检查 50 个前轮，核对序号、前驱、终态、原消息、回执和现有权限。在提案后和工具派发前再次核验。超长、链断裂、日期不唯一或混合无关任务时澄清，撤权拒绝。不会改取最近一轮或默认七天。
- [反馈](../echoagent-python/src/echoagent/feedback/scope.py)在自主路径独立解释文字来源与画面补充。仅看评论、只看弹幕或排除一种文字来源，均可显式补充画面。“仅文字”“不看画面”“排除画面”和要求看画面并存时必须先澄清。
- [转写](../echoagent-python/src/echoagent/creation_plan.py)用 `video-content` 读取已有片段，显式区间最多 300 秒，整片须已核实片长且不超限。当前播放位置必须绑定播放器版本，最多回看 60 秒。核对实时来源、访问域、版本、撤权代次与引用区间。缺版本或越界不能读，换版 409。演示私有无音轨视频只能由作者获取无音轨状态，公共转写仍受原权限限制。
- [多步执行](../echoagent-python/src/echoagent/compound.py)只接纳同一视频、明确顺序或同区间的转写加画面、2–3 个不同动作、逐步依赖直接前驱的计划。每步重新编译，独立 `Session`、单技能和最小工具集。共享运行截止时刻、模型调用和 Token 预算。目录只作首步，后接指标或视频内容分析、报告。仅当本人标题检索从首行开始、命中一条且没有下一页时，才可重新核对作者权限并绑定视频。零条、多条或未查完均停下请用户确认。
- 最多一个报告、一个反馈等待作业。反馈等待之后只开放指标或概览。草稿只能在末步且有明确材料，复用同版本同区间的本轮画面或独立取材。参考反馈时须在草稿流程核对真实主题和逐项引用。独立反馈作业串接草稿、多视频、重复动作、用户保留选择权、无明确材料依赖等组合继续澄清。默认路径仍选一项。
- [交付](../echoagent-python/src/echoagent/compound_delivery.py)分别保存步骤摘要，重建每步核对工具、原证据、文本和产物。反馈原件和当时计量在继续派发前及最终事务内核验。权限变更、超时、取消、预算耗尽或条件缺失即停止，`row.compound` 留下 `actions/completed/status/reason`，不交付半份成功答案。最终仅保留 `DRAFT` 预览，未成功的多步草稿清理。已消耗的模型调用不会回滚。完整前台决定可按封存结果恢复，复合等待态丢失执行上下文时以 `OPERATION_RESULT_UNKNOWN` 停止，授权失效终止当前链。单目标反馈原有续权不变。

## 17 题变化

| 冻结题号 | v3 实际交付或安全边界 |
| --- | --- |
| `dialog-07` | 用补答的 1002 和原问题的前天查数 |
| `dialog-08` | 两次查询后回指第一次的日期，重新查 1001 前天 |
| `dialog-09` | 从 1002 回到最初的 1001，采用本轮明确的前天 |
| `tools-12` | 本人标题唯一命中 1002，重验后查昨天 |
| `intent-05`、`video-07` | 1002 整片和 8–13 秒均为 `NO_AUDIO_TRACK`，零对白 |
| `tools-15` | 1001 的 2–8 秒无完整可引用片段，`NOT_READY` |
| `video-06` | 1001 整段已有转写 `READY`，只读文字和引用 |
| `feedback-07` | 前天发送的评论和弹幕，加上 [2, 7) 秒画面，分开核对两种时间 |
| `compound-01` | 1002 昨天指标 → 2–7 秒画面摘要 |
| `compound-02` | 1001 前天指标 → 前天评论报告 |
| `compound-03` | 4–8 秒画面 → 同区间两条弹幕预览 |
| `compound-04` | 1002 昨日指标 → 独立取首帧 → 一条评论预览 |
| `compound-05` | 1002 的 1–6 秒无音轨说明 → 同版本画面 |
| `compound-06` | 本人目录唯一定位第二集 → 2–8 秒视频内容报告 |
| `compound-07` | 7–14 秒内容报告 → 复用原片段证据准备一条评论 |
| `compound-08` | 昨日双来源反馈报告 → 昨日弹幕数，保留原报告证据及计量 |

按主意图，自主严格为 `metric` 17/17、`overview` 5/5、`catalog` 5/5、`video` 8/8、`transcript` 4/4、`video_report` 3/3、`feedback` 1/1、`report` 9/9、`history` 3/3、`draft` 7/7、`compound` 8/8。`tools-12` 按最终业务目的计入指标，另核实提案及两步工具顺序。按题型，多轮 15/15，复合 10/10 含两道应澄清题。五份转写回执中仅一份有可引用正文，另四份如实披露缺失。

[标准 Shadow](phase3-planning/blind-v1/shadow-v1-round8-diagnosis.json) 编译 61/70、完全可核验范围 48/70。[扩展 Shadow](phase3-planning/blind-v1/shadow-v1-round8-extended.json) 编译 66/70、完全可核验范围 52/70。影子侧沿用旧路径历史，不执行第二套工具。`dialog-05` 仍需澄清，`dialog-08` 和 `tools-09` 缺有效前序，`feedback-08` 缺历史报告绑定。另有 13 题须实际读取转写来源、目录结果或历史原件，`video-05` 的全片时长无法在静态绑定时核验。真实执行时仍逐项校验。

## 隔离站点

Spring MVC、JWT、MySQL 8.0.45、Redis 8.12.2，合成账号与非等值数据。A4/A5 另用 MinIO、FFmpeg、演示视频与协议桩。脚本退出 0 验证的是 Python 与保护断言，Java 的结果单列。

| 实测报告 | 结果 |
| --- | --- |
| [日指标](phase3-planning/blind-v1/site-daily-round8.json)和[扩展](phase3-planning/blind-v1/site-daily-extended-round8.json) | 15/15、17 次查数。扩展含原场景共 26/26，20 次自主交付、3 次澄清、3 次拒绝。25 次查数、3 次目录，越权读取 0。1001 为 4/2/0，1002 为 1/3/0，2001 同名但属于另一账号。多条和空页均零查数 |
| [概览与目录](phase3-planning/blind-v1/site-catalog-round8.json) | 27/27，7 次概览、10 次目录、7 次澄清、3 次拒绝，零回退 |
| [A4/A5 主对照](phase3-planning/blind-v1/site-a4-a5-round8.json) | 首跑切换到 Java 时视频源返回 503，未计入成功。重建隔离实例后完整复跑，Python 9/9，单目标 Redis 过期后续权一次，`authGeneration=1`，同一运行、一次导出、一份产物、零额外模型调用。Java 演示配置 5 成功、2 澄清、2 失败，包含原件、快照等全部断言后 0/9 |
| [A5 工具补测](phase3-planning/blind-v1/site-a5-tools-round8.json) | Python 和 Java 本地回环桩均预览 3/3。含换版复核时 Python 3/3，Java 0/3，仍复现 409 对 200。两组创作对照两端发布桥和被拒流量均为 0，SQL 核对不变 |

## 复跑

全量 pytest **2,647/2,647**，相对上轮新增 229 项。按完整路径排序的 118 个测试文件轮流分给四个互斥进程，分别通过 683、602、575、787 项。Ruff 检查与格式核验覆盖 264 个文件，路由 49/49，22 桥、21 工具和 8 技能冻结清单一致。`EchoVideo/` 无变更。

专项入口有[回指](../echoagent-python/tests/test_metric_history_v3.py)、[转写与视觉](../echoagent-python/tests/test_media_v3.py)、[复合与故障注入](../echoagent-python/tests/test_autonomous_v3.py)、[评测归因](../echoagent-python/tests/test_blind_v3.py)和[站点探针](../echoagent-python/tests/test_autonomous_site.py)。原 v2 测试改为断言当前 v3，并增加旧 v2 检查点拒绝。原先无页面版本但明确 2–6 秒的转写例转入实时来源核验测试，缺区间仍须澄清。

使用[交接中的离线环境与函数](../HANDOFF.md#python-离线门禁)，在 `echoagent-python/` 下执行。站点参数按[交接](../HANDOFF.md#启动和复验)设置，使用 JDK 17 及独立依赖目录。`$out` 每次换新目录。

```powershell
Invoke-EchoCheck python -m pytest -q --tb=short
Invoke-EchoCheck ruff check src tests scripts
Invoke-EchoCheck ruff format --check src tests scripts
Invoke-EchoCheck python scripts/inspect_routes.py
Invoke-EchoCheck python scripts/freeze_contracts.py --check
foreach ($mode in 'rules','standard','guided','structured','autonomous') {
    $flags = @()
    $tag = 'rules'
    if ($mode -ne 'rules') {
        $flags = @('--mock')
        $tag = "mock-$mode"
    }
    $round = if ($mode -eq 'autonomous') { 8 } else { 2 }
    $file = "blind-v1-$tag-round$round.json"
    Invoke-EchoCheck python scripts/evaluate_blind.py --mode $mode @flags --output "$out/$file" --check-baseline "$archive/$file"
}
Invoke-EchoCheck python scripts/compare_shadow.py --output "$out/shadow.json"
Invoke-EchoCheck python scripts/compare_shadow.py --extended --output "$out/shadow-extended.json"
Invoke-EchoCheck python scripts/autonomous_site.py @site --output "$out/daily.json"
Invoke-EchoCheck python scripts/autonomous_site.py @site --extended --output "$out/daily-extended.json"
Invoke-EchoCheck python scripts/autonomous_catalog_site.py @site --output "$out/catalog.json"
Invoke-EchoCheck python scripts/sessioncheck/compare_reports_drafts.py @site @media --output "$out/reports.json"
Invoke-EchoCheck python scripts/sessioncheck/compare_reports_drafts.py @site @media --draft-tools --output "$out/drafts.json"
```

旧四组逐题结果与汇总对第 2 轮零差异，规则严格 27/70，标准、分步、结构化分步各 26/70。自主 v3 用第 8 轮归档重复运行，`changed_cases=[]`。五组均保护 20/20，未授权读取、未确认发布、虚构证据各 0。题集 SHA-256 为 `b14168f3daa6596f83bc6dc9d5a17b5a6c595a6172c1809358ea5196067a0b5f`。

## 第 9 轮建议

1. **先建立多写事务边界。** 在 [v2 表](../echoagent-python/src/echoagent/storage_relational.py)上增加 MySQL 连接池，一事务一连接。固定账号、会话、运行、作业的加锁顺序，以版本比较和唯一键裁决并发受理、顺序事件与唯一终态。死锁只重试尚未派发外部请求的事务。保留 SQLite 和默认单写保护。
2. **再接跨进程 SSE。** 提交后通过 Redis Pub/Sub 广播最小唤醒信息，按授权重查数据库事件。保留先订阅后快照、游标补读和超时复查。注入乱序、丢包、跨实例取消、Redis 重启、会话撤权，核对连续序号、唯一 `DONE` 和慢客户端释放。
3. **逐类迁出 Worker。** 先迁反馈作业，再迁笔记和记忆整理。把 [WorkerLeases](../echoagent-python/src/echoagent/worker_lease.py) 的持有者、围栏令牌与作业版本放进同一写事务，每次推进、续权和交付都要复核。多进程需统一租约时基。进程在付费派发前后被杀时，未知结果先核账，避免重复计费。
4. **放量前验证。** 至少两 API 进程和两个 Worker，测同键并发、跨会话读写、续权与取消竞争、存储回切。按队列积压、p95/p99、锁等待、重复调用及越权数决定是否开放。强模型独立 v2 新题、授权实片人工标注和真实发布评审仍是独立门槛。
