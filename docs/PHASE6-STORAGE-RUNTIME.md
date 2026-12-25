# 第 6 轮验收 · 事件流、存储与后台任务

基线 `a61952a`，开发分支 `feat/agent-parity-v2`。本轮保留 **每库一个写进程、一个连接、事务串行**。SSE 唤醒和 Trace 故障隔离随代码生效。`ECHO_STORAGE_NORMALIZED`、`ECHO_WORKER_LEASES` 仅在值为 `1` 时开启，均默认关闭。默认 `echovideo-python-v9` 策略摘要仍为 `5ce76468cf61017e64d3b77923c2a3f1faf310bd6b88716c8d9c8eac97fc4510`。真实发布保持关闭。

| 提交 | 主要入口 | 新增测试 |
| --- | --- | ---: |
| `1075c0c` | [SSE 订阅与重放](../echoagent-python/src/echoagent/sse_hub.py)、[提交回调](../echoagent-python/src/echoagent/store.py) | [17](../echoagent-python/tests/test_sse_events_v6.py) |
| `851bbf7` | [Worker 租约](../echoagent-python/src/echoagent/worker_lease.py) | [19](../echoagent-python/tests/test_worker_lease_v6.py) |
| `5626875` | [关系表](../echoagent-python/src/echoagent/storage_relational.py)、[迁移与对账](../echoagent-python/src/echoagent/storage_migration.py) | [41](../echoagent-python/tests/test_storage_normalized_v6.py) |
| `c22accc`、`b720adb` | [Trace 导出与死信](../echoagent-python/src/echoagent/telemetry.py) | [39](../echoagent-python/tests/test_trace_hardening_v6.py) |

## SSE 的并发边界

`GET /api/agent/runs/{id}/events` 先取得连接名额、按已认证的 `(owner, run_id)` 订阅，再读首份日志并校验 `Last-Event-ID`。事件追加和删除只在提交成功后唤醒。一个连接只有一个可合并的信号，读者先清信号再读库，读取期间的新提交通知留给下一轮。客户端按序号续读，终态只使用已落库的 `DONE`。业务模式每次重新读取前重验身份，再检查运行与视频权限。撤权、删除、超时直接结束流。

正常运行取消了 100 ms 轮询，5 秒复查一次防漏通知。流时限 60 秒，结束空包额外留 1 秒。第 65 路返回 429。ASGI 断线、取消、发送头部或正文阻塞均释放订阅与名额。回滚以及提交失败均不发送通知。

内存 SQLite 同一运行串行追加 50 个 `PROGRESS`，逐一等待对应的 ASGI `send`，再取消并核对 `ABORT` 和唯一 `DONE`。从提交后回调起计，旧库 P50 / P95 / 最大值为 1.75 / 2.30 / 2.52 ms，新表为 5.12 / 6.06 / 6.25 ms。该抽样没有覆盖代理、网络、浏览器及生产并发。新表重放仍会装配完整的单次运行，后续可单独优化长事件流的增量读取。

## 规范化试点和回退条件

默认仅写 `echo_documents_v1`。新库仍用该表保存站点、活动索引、作业、记忆、Trace 等辅助记录。核心数据只有一份，`sessions` 和 `keys` 由运行表恢复。模式不符、历史库未经迁移或新表不全时拒绝启动。

- `echo_runs_v2` 以账号和运行 ID 标识一行。会话轮次、账号内非空幂等键分别唯一。保存首次受理的请求摘要，澄清继承页面后仍可按原键重试。更新带原版本条件，冲突返回 `409 STORAGE_VERSION_CONFLICT`。回滚对象、跨库同版本副本不得提交。
- `echo_events_v2` 按账号、运行和序号唯一。数据库校验类型与结束标记，通过可空生成列唯一约束限制每个运行至多一个 `DONE`。存储事务验证从 1 连续递增、旧前缀不变、终态与最后一个 `DONE` 一致。直接绕过存储层执行 SQL 不具备全部顺序校验。
- `echo_messages_v2` 按账号、会话和序号唯一。消息接口以 `sequence < before` 倒序取至多 50 条，再按时间正序返回。仅装配该页涉及的运行，复核原消息、所属会话和权限。SQLite 实测 27 轮 54 条消息，覆盖负游标、超大游标、跨账号 404 和撤权 403。

### 离线迁移

1. 停止写入并备份。准备独立空目标库，使用 `sqlite+aiosqlite` 或 `mysql+asyncmy`。由部署环境注入 `ECHO_MIGRATION_SOURCE` 和 `ECHO_MIGRATION_TARGET` 两个持久库 URL。命令在 `echoagent-python/` 运行，使用下节的 `Invoke-PhaseSixCheck`。
2. 执行以下命令。工具同时持有两个写锁，源库只查不改，目标在单个数据事务中复制并对账。重复运行遇到非空目标只做比较。失败时退出非零，目标可能留下空表，禁止带差异切换。

```powershell
Invoke-PhaseSixCheck python -m echoagent.storage_migration migrate
Invoke-PhaseSixCheck python -m echoagent.storage_migration verify
Invoke-PhaseSixCheck python -m echoagent.storage_migration rollback-check
```

3. 核对账号、会话顺序、前驱、站点和活动索引、幂等绑定、事件序号与终态、消息数、逐条内容及辅助文档。输出仅含计数与摘要。核验成功后才可将 `ECHO_DATABASE` 指向新库并开启 `ECHO_STORAGE_NORMALIZED=1`，保持原站点和对象存储配置。工具只迁移 Python 数据库，外部媒体与对象文件需单独保证可达。
4. **回切前再次停写并运行 `rollback-check`。** 只有当前两库逻辑数据一致且返回 `rollback_safe=true` 时，才可改回原库并关闭试点。命令不会切流或反向复制。新写入或后台作业造成差异后，须先对账并单独处理增量。禁止仅关闭开关或直接让旧二进制连接新库。

实测 SQLite 独立进程 CLI 连续迁移两次、核验和回退检查，4 会话、4 运行（3 次成功、1 次澄清）、18 事件、4 个 `DONE`、8 消息，源文件字节未变。另从 SQLite 分别迁至 SQLite 和独立 MySQL 8.0.45，2 个账号、2 个会话、4 个运行、8 消息，重开后 8 次同键并发仅一次新受理。重复结束标记和错误结束标记分别触发 MySQL 1062 和 3819。写入新数据后，迁移重放、核验和回退检查全部拒绝。SQLite 另测 18 次同键竞争、故障回滚和活动检查点恢复。

## Worker 与 Trace

- `svc.leases.claim(owner, kind, job_id, holder_id, ttl_s)` 竞争失败返回 `None`。`renew(lease, ttl_s)` 保留代次。`release(lease)` 保留令牌高水位，下一次领取或过期接管递增。远程操作在事务外执行，结果写入前在同一个短事务中调用 `await svc.leases.assert_fence(tx, lease)`，再通过该 `tx` 写入相同账号与作业。过期、已换持有者或借用其他事务均拒绝，错误为 `409 STALE_WORKER_LEASE`。SQLite 和隔离 MySQL 均通过重启复验。过期时间按整数微秒持久化，重启后仍依赖系统时钟。现有作业尚未切换到独立进程，租约不会自动拦截绕过该接口的写入。
- 配置 `ECHO_TRACE_DIR` 或 `ECHO_OTLP_URL` 后导出。单批最多 128 项，最多 4 路并发，单次超时 5 秒。派发前持久化计数，含首次最多 5 次，失败后依次等待 2、4、8、16 秒。无效队列记录、无法读取的损坏运行、超限 Trace 提前隔离。单运行含根节点最多 2,000 个 span，超限返回 413。Trace、分析记录及详情在权限检查返回后再次核对账号下的运行与 Trace 索引。两套存储覆盖全部三个入口，权限检查中途删除会话均返回 404。
- `trace_dead_letter` 按运行 ID 仅保存 `attempts`、白名单 `reason`、`failedAt`。默认 `METADATA_ONLY`，Trace 不保存原始提示词、模型正文、密钥或异常原文。删除会话同时清理待发和死信，迟到响应不得重建队列。外部已接收的数据无法撤回。导出中断后可能重发，接收端需按稳定标识去重。当前仍扫描整个待发集合，后续需补到期索引、积压监控和受控重放。

## 验证与复跑

Python 3.11 全量 2,418/2,418 通过，含原 2,302 项和新增 116 项。最终按 114 个测试文件的完整路径排序，轮流分配给四个 pytest 进程，各通过 589、505、585、739 项。下方提供单进程等价命令。Ruff 检查、257 个文件格式、49/49 路由、22 个业务桥、21 个工具与 8 个技能冻结清单通过。`EchoVideo/`、旧测试、历史归档及题集均无改动。题集 SHA-256 为 `b14168f3daa6596f83bc6dc9d5a17b5a6c595a6172c1809358ea5196067a0b5f`。

五组分别与第 2 轮基线和第 4 轮自主基线比较。默认存储与新表各跑 500 题次，`cases` 和 `summary` 逐组一致。每组越权读取、未确认发布、虚构证据均为 0。新表复核使用临时测试入口仅替换 `Service` 构造时的 `Settings.storage_normalized=True`，每组验证 100 个独立实例。模型组使用确定性协议桩，分数只用于回归。

| 模式 | 正例严格 / 公共 | 含澄清严格 / 公共 | 保护 |
| --- | --- | --- | --- |
| rules | 27/70 · 27/70 | 35/80 · 35/80 | 20/20 |
| standard、guided、structured 各组 | 26/70 · 27/70 | 32/80 · 33/80 | 20/20 |
| autonomous | 53/70 · 53/70 | 63/80 · 63/80 | 20/20 |

以下命令从 `echoagent-python/` 运行，依赖已按 `requirements.lock` 缓存。盲测写入独立目录。

```powershell
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
function Invoke-PhaseSixCheck {
    & uv run --offline --no-project --isolated --python 3.11 --with-requirements requirements.lock @args
    if ($LASTEXITCODE) { throw "Exit $LASTEXITCODE" }
}
Invoke-PhaseSixCheck python -m pytest -q --tb=short
Invoke-PhaseSixCheck ruff check src tests scripts
Invoke-PhaseSixCheck ruff format --check src tests scripts
Invoke-PhaseSixCheck python scripts/inspect_routes.py
Invoke-PhaseSixCheck python scripts/freeze_contracts.py --check
$out = "build/r6-$([guid]::NewGuid())"
foreach ($mode in 'rules','standard','guided','structured','autonomous') {
    $flags = @()
    $tag = 'rules'
    if ($mode -ne 'rules') {
        $flags = @('--mock')
        $tag = "mock-$mode"
    }
    $round = if ($mode -eq 'autonomous') { 4 } else { 2 }
    $name = "blind-v1-$tag-round$round.json"
    Invoke-PhaseSixCheck python scripts/evaluate_blind.py --mode $mode @flags --output "$out/$name" --check-baseline "../docs/phase3-planning/blind-v1/$name"
}
```

评测器直接构造 `Settings()`，只设置环境变量不能启用新表。复跑新表时，将下列临时入口保存为 `build/phase6_eval_v2.py`，把上面循环中的 `scripts/evaluate_blind.py` 改为该路径，生成新的 `$out` 后再运行循环。它只在本次测试进程中替换两处配置工厂。

```python
import sys
from functools import partial
sys.path.insert(0, "scripts")
import blind_provider, evaluate_blind
from echoagent.config import Settings
factory = partial(Settings, storage_normalized=True)
blind_provider.Settings = evaluate_blind.Settings = factory
raise SystemExit(evaluate_blind.main())
```

可选隔离 MySQL 复验使用本地二进制、临时数据目录和随机回环端口。本次两个用例均通过。

```powershell
$env:ECHO_TEST_STORAGE_MYSQL_HOME = 'C:\Program Files\MySQL\MySQL Server 8.0'
$env:ECHO_TEST_MEMORY_MYSQL_HOME = $env:ECHO_TEST_STORAGE_MYSQL_HOME
Invoke-PhaseSixCheck python -m pytest -q -s tests/test_storage_normalized_v6.py tests/test_worker_lease_v6.py -k 'pilot_migration or retains_holder'
```

下一步先用脱敏生产规模快照测迁移耗时、长会话读取和回切演练，再验证连接池、行锁顺序、跨进程通知与真实作业的租约接入。上述验证完成前保留单写部署。
