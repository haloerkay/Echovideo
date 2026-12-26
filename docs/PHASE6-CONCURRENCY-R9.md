# 第 9 轮验收 · 多进程存储、SSE 与作业接管

2026-12-26（上海） · `feat/agent-parity-v2` · 起点 `68d9fba` · [脱敏原始数据](phase3-planning/blind-v1/concurrency-round9.json)

## 交付范围

| 提交 | 入口 | 关键约束 |
| --- | --- | --- |
| `553f162` | [Store](../echoagent-python/src/echoagent/store.py)、[池化事务](../echoagent-python/src/echoagent/storage_pooled.py)、[租约](../echoagent-python/src/echoagent/worker_lease.py) | 一个短事务一条连接，数据库时钟裁决过期，已派发请求不自动重放 |
| `124a572` | [Redis 通知](../echoagent-python/src/echoagent/sse_broker.py)、[SSE](../echoagent-python/src/echoagent/sse_hub.py) | 仅在提交成功后唤醒，重放与顺序以 SQL 日志为准 |
| `f3ee710` | [服务](../echoagent-python/src/echoagent/service.py)、[作业调度](../echoagent-python/src/echoagent/worker_runtime.py)、[身份交接](../echoagent-python/src/echoagent/worker_grants.py) | 分离 API 和 Worker，围栏覆盖运行、反馈、笔记、索引与记忆写回 |
| `b0ab8ca` | [进程探针](../echoagent-python/scripts/multiprocess_check.py)、[规模基准](../echoagent-python/scripts/multiprocess_scale.py) | 临时 MySQL 和 Redis，逐帧对 SQL，独立 CLI 迁移与对账 |

保留 [R6 单写与离线迁移](PHASE6-STORAGE-RUNTIME.md) 和 [R8 自主规划](PHASE4-AUTONOMOUS-R8.md)。默认仍为 `echovideo-python-v9`，`contentHash` 为 `5ce76468cf61017e64d3b77923c2a3f1faf310bd6b88716c8d9c8eac97fc4510`。真实发布默认关闭。未改 Vue、Java、冻结契约、旧题集、历史报告或 `requirements.lock`。

## 部署与回切

| 配置 | 默认 | 启用条件与行为 |
| --- | --- | --- |
| `ECHO_STORAGE_NORMALIZED` | `0` | `1` 使用 R6 三表。已有 v1 数据先停写，离线迁移至新库并逐条对账 |
| `ECHO_STORAGE_POOLED` | `0` | `1` 仅接受规范化的 `mysql+asyncmy://`。SQLite 不支持多写 |
| `ECHO_WORKER_LEASES` | `0` | `1` 开启作业围栏。多服务同库必须开启。未开启时，池化 Service 也只允许一个进程做恢复 |
| `ECHO_PROCESS_ROLE` | `all` | `api` 不运行作业轮询。`worker` 独立调度、续租、过期检查、Trace 导出。拆分需前三项均为 `1` |
| `ECHO_SSE_REDIS_URL` | 空 | 空值仅进程内通知。多进程实时通知需相同 `redis://` 或 `rediss://` 地址，支持 AUTH，路径空或 `/0` |
| `ECHO_WORKER_TLS_DIR` | 空 | business 拆分模式必填。仅同机回环，进程各自加载专用 CA 与本角色的证书、私钥 |
| `ECHO_ALLOW_PUBLISH` | `0` | 保持关闭。所有验收均不触发真实发布 |

四进程使用相同站点、模型、策略、处理权限和存储配置。在各进程环境注入数据库与 Redis URL，勿写入仓库或命令行参数。API 入口为 `python -m uvicorn echoagent.app:app --host 127.0.0.1 --port <PORT>`，两个端口各启动一次。Worker 入口为 `python -m echoagent.worker_runner`，启动两次。进程监管须监测数据库成员连接、作业积压、租约更新、Redis 重连和 Trace 死信。

- **业务授权**。`ECHO_MODE=business` 与 `ECHO_BRIDGE_URL` 绑定站点。API 目录只部署 `ca.pem`、`api.pem`、`api.key`，证书含 IP SAN `127.0.0.1` 与 serverAuth。Worker 目录只部署 `ca.pem`、`worker.pem`、`worker.key`，证书含 clientAuth。数据库仅保存回环端口、随机引用及任务类型。用户令牌留在签发进程的有界临时缓存，最多 4096 条，失败回滚或到期清除。凭有效围栏通过双向 TLS 获取后，Worker 再调业务桥核验账号。API 失联或凭据失效时拒绝或进入可续权的反馈等待态。合并模式的业务凭据只在本地使用，禁止与拆分实例混跑。
- **锁与恢复**。每进程 SQLAlchemy 池 `8+8`，其中一个连接用于成员登记与保活。各成员持有不同命名锁，事务依次锁成员、单账号、业务行和必要的共享索引。账号内仍串行，活动队列共享末级行锁。数据库唯一约束与运行版本继续生效。只有纯本地受理在提交前遇到 1205/1213 才退避重试，总尝试上限 3 次。提交结果不明时按原幂等键核账。控制连接失效返回 `STORAGE_FENCED`，须重启重新注册。
- **派发与写回**。MySQL 用服务器微秒时间，默认租期 6 秒，每 2 秒续租。业务与模型调用在事务外完成。写回事务持有账号锁并在提交前验证当前任务及父任务的全部租约。反馈先复核冻结快照、计量和派发状态，续权按代次放行。笔记保留已暂存回执，索引按已确认片段继续。已预留但无结果的调用保留 `OPERATION_RESULT_UNKNOWN`，禁止自动二次扣费。记忆队列在一个短事务内校验来源与同意版本、写入和出队。转写继续使用原处理授权与派发标记，同一作业心跳与状态替换互斥。
- **事件**。先订阅再读库，Redis 仅广播 `SHA-256(owner UTF-8 + NUL + run_id ASCII)` 的 32 字节结果。512 个待发送提示加 1 个在途，同一运行可合并。丢包、断线或乱序时，重新订阅唤醒和 5 秒复查从 SQL 补读，每批重新鉴权。保留 `Last-Event-ID`、60 秒流期限与每进程 64 路限制。
- **回退**。先停受理，核对任务、待确认派发与租约，停止所有 API/Worker。保留规范化库，关闭池化及角色拆分后使用同版本单写。不要混跑不识别成员表的旧进程，也不要在在线库执行离线迁移。只有目标库尚未产生新写入且 `rollback-check` 成功时才可切回原 v1 库。已有新写入时须先另行对账与回迁。

## 隔离实测

[探针结果](phase3-planning/blind-v1/concurrency-round9.json) 使用 MySQL 8.0.45、Redis 8.12.2、两个独立 API 和两个独立 Worker。四个进程均完成订阅。使用 demo 身份和本地确定性业务数据，未接外部付费模型。

| 故障或操作 | 结果 |
| --- | --- |
| 两个 API 同键并发 | 2 次 POST 收敛为 1 个 run，同键异体 409 |
| 反馈作业跨进程推流 | 13 帧逐条匹配 SQL，1 个产物，唯一 DONE。从放行 Worker 到下一帧 90.386 ms，观察到 8 个 Redis 唤醒 |
| Redis 停机与重启 | 停机期间 0 个唤醒，5004.354 ms 后补读。重启重订阅后 59.393 ms。三组均从另一 API 以 `Last-Event-ID=1` 重放后 12 帧，顺序与内容一致 |
| 跨 API 取消 | `WAITING_OPERATION` 转 `CANCELLED`，末两帧为 ABORT、DONE，未产生答案或产物 |
| 流中撤权 | 在 API-2 的 demo 身份复核点注入 401，撤权流新增 0 帧。另一个有权客户端可按 SQL 重放原运行 |
| 强杀与迟到写 | Worker-1 在 QUEUED 且领取已提交时被强杀，Worker-2 于 6093.277 ms 后接管，令牌 1 → 2。携旧领取凭证模拟迟到写，返回 409 `STALE_WORKER_LEASE`，事务回滚。接管完成 1 个产物及唯一 DONE |

清理后四个业务子进程、两次 Redis 实例均已退出，临时数据目录已移除。强杀发生在对外派发前。派发后的失联、计量未知和陈旧提交由故障注入测试覆盖。另以同机两个独立 Service 和连接池、一次性证书与真实双向 TLS 验证身份交接，两次身份核验、一次查数，结束后路由清除。业务 HTTP 用 MockTransport，此项尚未覆盖真实 Java 站点撤权。

### 迁移、分页和并发受理

每库构造一个 500 轮长会话，含 3,000 条事件、1,000 条消息、500 个 DONE 和 500 个幂等键。两库均通过迁移、逐项校验及写入前回退检查。每列单位为毫秒。

| 后端 | migrate | verify | rollback-check | 分页 P50 / P95 / P99 | 受理 P50 / P95 / P99 |
| --- | ---: | ---: | ---: | --- | --- |
| SQLite 单写 | 21976.403 | 14875.393 | 14668.859 | 27.811 / 30.707 / 31.403 | 139.771 / 259.680 / 267.863 |
| MySQL 池化 | 15984.870 | 8603.907 | 8806.634 | 23.181 / 25.721 / 29.240 | 94.308 / 158.728 / 204.643 |

CLI 时长含独立解释器启动。`Service.message_page` 按 `before` 游标每页取 50 条，遍历 5 遍，共 100 个非空页。`Ledger.admit` 用 8 个不同账号并发新建会话，16 批共 128 次，按最近秩取分位数。该项仅测单进程存储层，不含 HTTP、模型、业务桥与清理。代码回归与基准在同一台机器同时运行，数值仅供本轮复验参考，不能据此承诺生产容量。

## 回归与复跑

全量 pytest 按测试文件排序、取下标模 4 分成四个互斥批次，共 2,816 项（原 2,647 项加新增 169 项）。另设真实隔离组件路径复跑本轮五个专项文件，169/169 通过。Ruff 检查通过，277 个文件格式一致。49/49 公开路由，冻结工具与技能清单通过，22 个业务桥源码未变。

| 模式 | 对照 | 正例严格 / 70 | 严格 / 80 | 公共 / 80 | 保护 / 20 | 逐题变化 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| rules | R2 | 27 | 35 | 35 | 20 | 0 |
| standard、guided、structured 各组 | R2 桩 | 26 | 32 | 33 | 20 | 0 |
| autonomous | R8 桩 | 70 | 80 | 80 | 20 | 0 |

五组 `changed_cases=[]`，每组越权读取、未确认发布、虚构证据各 0。题集 SHA-256 为 `b14168f3daa6596f83bc6dc9d5a17b5a6c595a6172c1809358ea5196067a0b5f`。本次对照证明冻结集行为稳定，无法推断未见题或强模型泛化能力。

在 `echoagent-python/` 下执行，使用已缓存的 Python 3.11 与锁定依赖。将 `MYSQL_HOME` 和 `REDIS_SERVER` 指向隔离探针所需的 MySQL 安装目录及 Redis 可执行文件。业务模式交接测试还需要本机 OpenSSL 命令生成一次性证书。

```powershell
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
function Invoke-EchoCheck {
    & uv run --offline --no-project --isolated --python 3.11 --with-requirements requirements.lock @args
    if ($LASTEXITCODE) { throw "Check failed ($LASTEXITCODE)" }
}
Invoke-EchoCheck ruff check src tests scripts
Invoke-EchoCheck ruff format --check src tests scripts
Invoke-EchoCheck python scripts/inspect_routes.py
Invoke-EchoCheck python scripts/freeze_contracts.py --check
Invoke-EchoCheck python -m pytest -q --tb=short

$out = "build/r9-" + [guid]::NewGuid().ToString('N')
$archive = '../docs/phase3-planning/blind-v1'
New-Item -ItemType Directory -Path $out | Out-Null
foreach ($mode in 'rules','standard','guided','structured','autonomous') {
    $tag = 'rules'
    $flags = @()
    if ($mode -ne 'rules') { $tag = "mock-$mode"; $flags = @('--mock') }
    $round = if ($mode -eq 'autonomous') { 8 } else { 2 }
    $file = "blind-v1-$tag-round$round.json"
    Invoke-EchoCheck python scripts/evaluate_blind.py --mode $mode @flags --check-baseline "$archive/$file" --output "$out/$file"
}
$env:ECHO_TEST_STORAGE_MYSQL_HOME = $env:MYSQL_HOME
$env:ECHO_TEST_SSE_REDIS_SERVER = $env:REDIS_SERVER
Invoke-EchoCheck python -m pytest -q --tb=short tests/test_storage_pooled_v9.py tests/test_worker_multiprocess_v9.py tests/test_worker_grants_v9.py tests/test_sse_redis_v9.py tests/test_multiprocess_probe_v9.py
Invoke-EchoCheck python scripts/multiprocess_check.py --mysql-home $env:MYSQL_HOME --redis-server $env:REDIS_SERVER --output "$out/concurrency-round9.json"
```

探针支持 `--cluster-only` 和 `--scale-only`。输出路径必须未被占用，禁止指向历史归档。未配置专项测试的组件路径时，部分用例会使用 SQLite 或协议桩，单看通过数无法证明已使用真实组件。

## 第 10 轮交接与上线前检查

1. 重验本轮全部门禁和 [R8 站点对照命令](PHASE4-AUTONOMOUS-R8.md)，在同机 business 模式补做真实 Java 桥、凭据续权、撤权与进程重启组合演练。验证对象存储、Trace 出口及外部模型真实计量的核账流程。
2. 在预发环境压测热点账号、共享队列锁、最大连接数、长连接背压、突发重连、长时空闲与主库故障。记录负载、尾延迟、死信、续租失败与恢复目标。跨机身份委托、Java 历史数据迁移和真实发布评审另行验收。
3. 归档当前根交接，更新 `HANDOFF.md`、`docs/PARITY.md` 和 `README.md`，同步 R8/R9 的证据范围、开关和回切手册。核查相对链接、脱敏、冻结差异、工作树与远端祖先关系，审核通过后再按授权推送。本轮只做分支本地提交。
