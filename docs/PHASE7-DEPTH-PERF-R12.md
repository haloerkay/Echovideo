# 第 12 轮验收 · 反馈、视频笔记与增量读取

2026-12-26，`feat/agent-parity-v2`，基线 [第 11 轮](PHASE7-CONTRACT-SITE-R11.md) `1bc6ba9`。本轮保持默认 `echovideo-python-v9`、原策略摘要、`ECHO_ALLOW_PUBLISH=0` 和 49 条公开路由。沿用现有开关，未接入外部模型。下文数值来自隔离实例和合成数据，不能据此推断真实语义质量或线上吞吐。

## 创作业务验收

沿用原有直读估算、视频缓存键、共享任务和预算账本。此次给直读临界点加了精确回归，把共享任务的选举与取消收进独立模块，补了选举后的缓存复查、代表项溯源、私有对象校验及显式重试的持久记账。

| 项目 | 已实现及可复验证据 |
| --- | --- |
| 热评与引用 | [连续阅读](../echoagent-python/src/echoagent/feedback/reading.py)限定评论，点赞降序、未知值最后，同赞按原始数字 ID 稳定排序。从 0 读满目标或读完才生成回执。只读 0、2 拒绝，重复 0 无效，补读 1 后放行。等待态交接与最终交付都检查回执。历史翻页使用同一排序。 |
| 直读与筛选 | [材料投影](../echoagent-python/src/echoagent/feedback/materials.py)按 4,096 加每个去重组的紧凑 UTF-8 字节与 48 字节开销计算。32,767、32,768 字节直接读，32,769 字节走代表路径，在配置测试提供方时调用一次嵌入。未配置向量时保留预算降级。补充回复另限 8,192 字节。 |
| 代表上下文 | [向量变换](../echoagent-python/src/echoagent/feedback/vectors.py)只作用于本任务。少于 20 组、RMS 小于 0.01、有效残差不足或近均值组超过 20% 时沿用原始余弦 0.90，中心化阈值 0.30。定向召回最多 14 条，核对祖先后每组附最多 5 条按赞去重的回复。代表项补齐 `context`、`exactMessages`、`textProvenance`、`contextProvenance`、`replies`。摘录按原始码点定位，绑定原值和快照摘要。 |
| 报告 | [HTML](../echoagent-python/src/echoagent/feedback/reports.py) 超过 256 KiB 时，先移除图片，再用 120 码点摘录并减半抽样，必要时省略原文池。固定正文仍超限才报 `ARTIFACT_TOO_LARGE`。[授权 JSON](../echoagent-python/src/echoagent/feedback/api.py) 核对运行、作业、证据、产物与冻结分块，回填前复查权限。新回执绑定有序清单摘要，旧回执沿用原有可验证字段。1,500 条合成原文对应 185,040 字节 HTML、512 条摘录，JSON 完整回填 1,500 条，跨账号 404，篡改分块顺序拒绝。[反馈专项](../echoagent-python/tests/test_feedback_depth_v12.py) |
| 视频 | [进程内并发合并](../echoagent-python/src/echoagent/video/flights.py)复用账号、租户、视频版本、区间、模型、策略和读屏模式共同决定的键。选出执行者后再次检查缓存，强刷绕过，首帧隔离。单个等待者取消不会中断其他读者，各自复核来源与授权。跨进程同时未命中仍可能分别派发。 |
| 私有笔记 | [对象信封](../echoagent-python/src/echoagent/video/notes_objects.py)在配置 `ECHO_ARTIFACT_DIR` 或 `ECHO_S3_BUCKET` 时启用，每份最多 1 MiB。先登记回收，上传后读回核对，发布前复验长度、SHA-256、归属、计划、策略与代次，再用事务绑定指针。读取复核版本、覆盖、质量及指针。真实 MinIO 配演示媒体与模型，3 单元产出 8 份材料和 1 份文档，重启回读一致，等长篡改拒绝。未配置时新任务继续内联 SQL。已引用对象的任务须保留原私有存储。 |
| 笔记重试 | [重试准入](../echoagent-python/src/echoagent/video/notes.py)只接受仍有效的 `PARTIAL` 且仅 1 个失败依赖。未知结果累计最多 3 次尝试，质量失败最多 4 次。重新核验作者与代次、签发新授权，提交时比较原作业。未知预留 100,000 转入已用预算并保留 `UNKNOWN_CHARGED` 历史，重复点击只计一次。此为内部保守记账。质量重试保留已核验材料，回收被拒绝的合成稿。[视频与笔记测试](../echoagent-python/tests/test_video_notes_depth_v12.py) |
| 个人记忆 | [apply_confirmed](../echoagent-python/src/echoagent/memory_consolidation.py) 需要 `ECHO_MEMORY_CONSOLIDATION=1`、本人重新认证、记忆开启、已确认建议和全部版本匹配。确认本身不改数据。单独显式应用仅淘汰低优先级派生条目，冲突、陈旧或保留期缩短必须点名。手工条目始终保留。复用原删除事务、幂等回执、向量失效与擦除代次，版本变化 409。[事务与故障测试](../echoagent-python/tests/test_memory_apply_v12.py) |

## SSE 与队列

[规范化存储](../echoagent-python/src/echoagent/storage_relational.py)按 owner 和 run 取状态、授权元数据和事件尾号，按 `sequence > cursor` 顺序读取最多 128 帧。页内核对连续性与 DONE，释放事务后执行网站授权。先订阅再查询，提交后唤醒，追平才等通知，5 秒兜底。旧历史授权链缺失时仍核对原会话前缀。v1 文档库保持整读。

[回放基准](phase3-planning/blind-v1/sse-replay-round12.json)在同一份 480 帧记录上交替运行整读和增量两条路径，预热后各 15 次。表中为本机 ASGI 端到端中位耗时，单位毫秒。身份与权限调用均用本地实现计数，不含网站网络开销。所有组合返回的 SSE 字节完全一致。

| Last-Event-ID | 事件行数，整读 → 增量 | 增量页数 | 身份 / 权限次数，两条路径相同 | SQLite | 池化 MySQL |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 480 → 480 | 4 | 480 / 480 | 106.726 → 127.374 | 123.843 → 148.960 |
| 384 | 480 → 96 | 1 | 96 / 96 | 46.911 → 27.943 | 50.006 → 31.785 |
| 472 | 480 → 8 | 1 | 8 / 8 | 32.768 → 14.103 | 33.503 → 14.261 |
| 480 | 480 → 0 | 1 | 1 / 1 | 25.588 → 7.181 | 30.237 → 10.090 |

**取舍**　短续读收益明显，全部 480 帧从头回放时分 4 页，多次查询使 MySQL 中位耗时增加 25.117 毫秒。未减少逐帧授权。空尾读仍需一次身份与权限检查。[断流、损坏页、丢通知与多页测试](../echoagent-python/tests/test_sse_incremental_queue_v12.py)

[到期索引](../echoagent-python/src/echoagent/storage_due.py)在 `ECHO_STORAGE_NORMALIZED=1` 下启用。原标记与 `echo_due_queue_v2` 同事务维护，按队列、微秒时间、ID 限量取键后关联原标记。轮转游标避免占用中的任务长期挡住后续任务。覆盖运行过期和领取、Trace、记忆、视频索引、转写、笔记与对象回收。领取和交付仍须复核原标记、权限、状态和租约。

- [执行计划测试](../echoagent-python/tests/test_due_queue_v12.py)用 2,048 条 Trace 标记，其中 16 条到期。11 次中位值，SQLite 扫描 19.629 ms、索引 3.650 ms，MySQL 扫描 22.271 ms、索引 6.142 ms。两库均断言使用覆盖或范围索引。两次复测 MySQL 分别为 31.942 → 6.931 ms 和 36.773 → 7.456 ms。
- [迁移与回退检查](../echoagent-python/src/echoagent/storage_migration.py)核对发布标记、索引内容和总数。SQLite 与隔离 MySQL 各 500 个运行、3,000 条事件、1,000 条消息，迁移、验证、回退检查三份结果一致。并发建表期间重复检查新表曾触发 MySQL 1684，改为复用启动前的表清单，20 轮各 4 个 Store 并发冷启均通过。
- **升级先停旧写者并备份**。已有规范化库首次启动按 128 条分批、同事务补建并发布索引，预留事务日志和停机时间。池化成员代际隔离，禁止与旧写者混跑。只读对账不修复损坏。回退旧版本前需停写并对账，恢复相应备份，处理切换后新增数据。旧写者不会维护此索引，不能直接在旧写者改过的库上复用已发布标记。

## 真实站点合流

[四进程探针](../echoagent-python/scripts/multiprocess_site_check.py) 与 [脱敏结果](phase3-planning/blind-v1/multiprocess-site-round12.json)使用真实 Spring MVC、MySQL 8.0.45 双库、Redis 8.12.2、2 API、2 Worker 和本地一次性 mTLS。两次实跑通过，以下为增加队列 SQL 断言后的最后一次。

- 同键并发受理 1 次，异体 409，非等值日指标 4 / 2 / 0 与 SQL 一致。5 条评论与 4 条弹幕的 HTML、JSON 可回读。9 个运行、71 个数据库事件，逐帧一致且各 1 个 DONE。含重连重放共查 39 页、返回 100 行、跳过 100 行前缀，单页最多 12 行。
- 跨账号 4 个资源均 404，撤视频权限均 403。交接后真实登出，55.852 ms 断流，零新帧，Worker 和 API 均 401。过期续权沿用同一作业，`authGeneration=1`，快照仅导出一次。SQL 实查待交付时同时有 `active` 与 `run_ready`，等待授权仅有 `active`，完成后两者都清空。
- 跨端取消后零产物。强杀 Worker-1，5,903.265 ms 后 Worker-2 以令牌 2 接管，重发 mTLS 授权，旧持有者写回返回 409 `STALE_WORKER_LEASE`，仅 1 份就绪产物。最终无运行残留标记，发布桥调用 0，子进程、证书和临时目录已清理。
- 两库各 6 张表未命中测试明文凭据，Agent Redis 键 0。原 Java 网站仍有 2 个带 TTL 的明文 JWT 会话键，隔离 Redis 关闭持久化，两账号登出后键数归零。站点会话设计不在本轮修改范围。

## 复验

从仓库根目录运行，使用锁定依赖的本地缓存。[第 11 轮命令](PHASE7-CONTRACT-SITE-R11.md)中的 JDK 17、MySQL 8.0、Redis 与网站 classpath 前提仍适用。`MINIO_SERVER` 指向 MinIO 可执行文件。下述环境变量只作用于本次 PowerShell 会话。

```powershell
npm.cmd --prefix EchoVideo/front run test:agent
if ($LASTEXITCODE) { throw 'Frontend checks failed' }
Set-Location echoagent-python
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
function Invoke-R12Check {
    & uv run --offline --no-project --isolated --python 3.11 --with-requirements requirements.lock @args
    if ($LASTEXITCODE) { throw "Check failed with exit code $LASTEXITCODE" }
}
Invoke-R12Check python -m pytest -q
Invoke-R12Check ruff check src tests scripts
Invoke-R12Check ruff format --check src tests scripts
Invoke-R12Check python scripts/inspect_routes.py
Invoke-R12Check python scripts/freeze_contracts.py --check

$out = 'build/r12-' + [guid]::NewGuid().ToString('N')
New-Item -ItemType Directory -Path $out | Out-Null
foreach ($mode in 'rules','standard','guided','structured','autonomous') {
    $flags = @()
    $tag = 'rules'
    if ($mode -ne 'rules') {
        $flags = @('--mock')
        $tag = "mock-$mode"
    }
    $round = if ($mode -eq 'autonomous') { 8 } else { 2 }
    $file = "blind-v1-$tag-round$round.json"
    $baseline = "../docs/phase3-planning/blind-v1/$file"
    Invoke-R12Check python scripts/evaluate_blind.py --mode $mode @flags --check-baseline $baseline --output "$out/$file"
}

$site = @('--jdk-home',$env:JAVA_HOME,'--mysql-home',$env:MYSQL_HOME,'--redis-server',$env:REDIS_SERVER)
Invoke-R12Check python scripts/multiprocess_site_check.py @site --output "$out/site.json"
Invoke-R12Check python scripts/sse_replay_check.py --mysql-home $env:MYSQL_HOME --output "$out/replay.json"
$rangeTest = 'tests/test_due_queue_v12.py::test_due_range_plan_on_2048_entries'
Invoke-R12Check python -m pytest -q -s $rangeTest
$env:ECHO_TEST_STORAGE_MYSQL_HOME = $env:MYSQL_HOME
$env:ECHO_TEST_NOTES_MINIO_SERVER = $env:MINIO_SERVER
$checks = @(
    $rangeTest
    'tests/test_storage_normalized_v6.py::test_pilot_migration_rollback_reopen_race_and_database_constraints'
    'tests/test_storage_pooled_v9.py::test_parallel_admission_fence_and_exclusive_rollback'
    'tests/test_worker_multiprocess_v9.py::test_separate_role_media_queues'
    'tests/test_video_notes_depth_v12.py'
)
Invoke-R12Check python -m pytest -q -s @checks
```

**结果**　默认 Python 3,197 项按文件分 4 组复验，包括原有 3,002 项和新增 195 项。反馈 27、视频笔记 74、记忆 22、增量 SSE 34、到期队列 38。真实 MinIO 另增 1 项。原 R11 契约测试已去除代表项 5 字段豁免，原 R6 可选 MySQL 断言增加新表，均保留严格匹配。前端 206/206，Ruff 检查与 295 个文件格式检查通过，路由 49/49，冻结清单一致。规则、标准、引导、结构化对 R2，自主对 R8，正例严格交付依次为 27、26、26、26、70（分母各 70），五组 `changed_cases=[]`，保护各 20/20，越权读、未确认发布、虚构证据均 0。冻结 v1 已参与调试，只用于回归。

另用上述可选环境变量联合执行 4 项隔离 MySQL 验证和含 MinIO 的 75 项视频笔记测试，79/79 通过。这组覆盖默认集中的用例，不重复计入总数。

## 第 13 轮建议

1. 从 [Trace](../echoagent-python/src/echoagent/telemetry.py) 和 [现有说明](TRACE.md) 开始。按系统、历史、摘要、记忆、工具、证据记录计量来源和裁剪量，保留 `METADATA_ONLY`。死信先做受限离线列表、预检、版本比较和原子重入队，复核权限与删除，测试重复投递去重及审计。
2. 先盘点 [Java Flyway 迁移目录](../EchoVideo/agent/src/main/resources/db/migration)。当前 36 个脚本静态可见 58 个不同建表名，其中 57 个以 `agent_` 开头，另有 `demo_video_metric`。以实际库版本、表清单和约束复核导入范围。按迁移、重建、排除分类，保留源 ID、版本、对象摘要和墓碑。先对账会话、运行、事件、消息、证据，再处理衍生索引。禁止迁入临时授权和未决派发。
3. 按 [切换方案](echoagent-python/07-migration.md) 以合成账号同站双端只读比对。按会话固定路由，一个幂等键只允许一端写。演练处于 SSE 重连、等待续权、已派发未决时暂停新受理、排空、核账、回切，验证旧端不重复计费或发布。
