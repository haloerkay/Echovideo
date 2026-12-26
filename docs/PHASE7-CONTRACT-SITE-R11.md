# 第 11 轮验收 · 49 个 HTTP 端点与四进程业务站点

2026-12-26，上海时间。分支 `feat/agent-parity-v2`，从 `cf136c8` 开始。`bcc3bb4` 收紧 mTLS 交接，`d365674` 更新 HTTP 契约，`9fdb9be` 加入真实站点探针。保留默认 `echovideo-python-v9`、单写模式及 `ECHO_ALLOW_PUBLISH=0`。全程未连接外部大模型。

- **接口**　按 [Java 控制器](../EchoVideo/agent/src/main/java/com/tianmu/agent/api) 解析 14 个控制器的 49 项操作。Python ASGI 成功路径和缺凭据路径均覆盖 49/49，10 个接收 JSON 的操作均验证非法字段返回 400。测试按 Java record 和 SQL 投影检查字段，保留的差异见下表。这里没有启动 Java Agent 对全部响应逐字节比对。
- **合流**　[脱敏结果](phase3-planning/blind-v1/multiprocess-site-round11.json) 覆盖 9 个运行，71 条持久化事件逐条与 SSE 对账，9 个唯一 `DONE`，真实发布调用 0。强杀发生在领取凭据后、业务派发前。
- **凭据边界**　Agent 库、Agent Redis 键及唤醒载荷未发现用户凭据。**共享 Redis 全程零明文 JWT 这一条件未满足。** 原网站通过带 TTL 的 `UID → JWT` 明文键鉴权。双账号在线时实测 2 键，禁用 RDB/AOF，逐一登出后 0 键。若需在内存中也消除明文，需要网站侧另行调整会话校验和撤销逻辑。本轮保留原站。

## 契约核查

[操作矩阵](../echoagent-python/tests/test_http_contract_parity_v11.py) 把方法与路径参数归一化，要求每组实际成功请求的集合等于对应 Java 控制器集合。另有[错误测试](../echoagent-python/tests/test_http_errors_v11.py)与[字节和兼容性测试](../echoagent-python/tests/test_http_wire_v11.py)。下表编号沿用 [01-contracts 的顺序](echoagent-python/01-contracts.md)。

| 操作 | 已验证或修复 | 保留差异与覆盖范围 |
|---|---|---|
| 01–05 受理、快照、事件、取消、证据 | `202`、`Location`、`X-Trace-ID` 等于快照 `traceId`，核对 Snapshot、Answer、Evidence 包装、所有者与日指标。标题 null 归一为空串，旧摘要仅在精确匹配省略标题的同一请求时重放。模型名按 UTF-16 限 64 单元 | `task` 只提供 `runId/originalQuery/timezone/specification` 等展示信息，省略授权、预算和资源版本。无模型的 v9 策略保留原指纹。未返回空的 `userOnlyText` |
| 06–09 能力、作者准入、目录、历史页 | 三项能力、准入结果、Page、Candidate、字符串 ID 与时长类型 | 真实站点另验目录与概览 27/27 |
| 10–11 草稿与确认 | CreatorDraft、Basis、Item、条数、预览状态及确认响应 | 确认成功仅用隔离 demo 内存实现，合流站点禁发布 |
| 12–13 分析进度与续权 | `job_id/phase/completed_work/model_calls/charged_tokens/deadline/error_code`，续权 `status/job_id` | 过期前后使用同一清单 |
| 14–15 模型选择与元数据 | Choice、Metadata、可空上限 | 仅测试本地协议夹具 |
| 16–29 记忆设置、主题、引用、作业、条目与重置 | Settings、Scope、Content、Entry、Page、Receipt、作业 SQL 字段。作业加真实创建时间、追踪 ID、错误与计量，重试保持原时间 | 保留 Python 别名。旧作业时间为空，本地 EXTRACT 调用 0 次，`model_version=null`。不模拟 Java 的整理模型任务 |
| 30–31 报告 HTML、JSON | HTML 与原件同字节，受 CSP 沙箱保护。JSON 核对 TopicView、播放分布、关键词、视频、原文池。新片段从转写回执记录 `transcriptAvailable`，缺可靠记录时为 false，查看器 `momentMatchMaxGapMs=15000` | HTML 禁脚本。JSON 保留 `demo/members` 等扩展。Representative 尚缺 `context/exactMessages/textProvenance/contextProvenance/replies`，第 12 轮补实际出处 |
| 32–35 消息、产物列表、删除、下载 | 消息游标、删除 `202` 空体。列表 `artifactId/mediaType/sizeBytes/sha256` 按 HTTP 实际下载字节核验，私有对象篡改拒绝 503 | 保留 `id/name/evidenceId`。通用下载对 HTML 用 `text/plain`，仅报告专用 URL 渲染 HTML。私有列表会回读对象。保留大写角色、`before≤0` 空页及超大正整数取首屏 |
| 36–38 Trace 原件、记录、跨度 | 按引用核对字节数、摘要、字段与 token 用量，默认不返回原始提示词 | 保留根跨度和 payload 引用扩展，默认 `METADATA_ONLY` |
| 39–41 转写身份、查询、引用 | Identity、Asset、Bundle、时间范围及按引用回读 Excerpt | 只核对协议与绑定 |
| 42–44 索引状态、提交、删除 | 未索引、任务 ID、READY、Chunk 与删除回执 | 真实媒体换版在独立站点探针验证 |
| 45–49 笔记查找、创建、状态、重试、正文 | 创建和重试 `202`，模拟一次质量拒绝后 `PARTIAL → READY`，检查覆盖、章节、块及引用 | 正文存储和多进程重试优化留第 12 轮 |

### 错误与流式边界

- [HTTP 错误投影](../echoagent-python/src/echoagent/http_errors.py) 按 [ApiExceptionHandler](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/ApiExceptionHandler.java) 的 37 个显式分支码确定 401、403、404、409、410、413、429、503、504，另有 `STORAGE_VERSION_CONFLICT` 和 `STALE_WORKER_LEASE` 两项 409。保留已知 Python 扩展显式状态。77 个码有独立默认文案，64 个内部码使用通用提示。未知码与输入校验失败统一 `400 INVALID_REQUEST`。只返回 `code/message`，不回显原始异常。逐控制器比对未登录文案，其余同码多原因使用固定安全文本。
- [HTTP 层](../echoagent-python/src/echoagent/app.py) 对 Agent 响应设置 `no-store`、`nosniff` 和 `X-Trace-ID`。受理沿用运行标识，其他请求使用独立关联 ID，不保证可查询对应持久化 Trace，未实现 Java 全套 W3C 传播。OpenAPI 声明 400 与 4XX JSON，去掉隐式 422，明确 SSE、HTML 和通用下载媒体类型。
- [SSE](../echoagent-python/src/echoagent/sse_hub.py) 使用 `text/event-stream`、`X-Accel-Buffering: no` 和 `id:<seq>\nevent:<type>\ndata:<json>\n\n`，信封字段顺序为 `sequence/type/data/at`。`Last-Event-ID` 空值从 0 起，取尾游标返回空流。负数或超过末项为 400 `INVALID_CURSOR`，重复头、分数、非数字或超出有符号 long 为 400 `INVALID_REQUEST`。先订阅后读库，补读前复验身份，同批后续帧前再验身份和资源范围。已发出帧不能撤回。空闲时仍靠事件或 5 秒兜底触发复核，断流不伪造 DONE。

## 真实业务桥与四进程

[主探针](../echoagent-python/scripts/multiprocess_site_check.py) 用 [BridgeSite](../echoagent-python/scripts/sessioncheck/BridgeSite.java) 装配真实 Spring MVC 控制器、密码登录、JWT 与 Redis 会话，使用合成账号和非等值 SQL 夹具。[环境](../echoagent-python/scripts/multiprocess_site_setup.py) 启动两个隔离 MySQL 8.0.45 实例、Redis 8.12.2、两个 Uvicorn API 与两个独立 Worker。各进程开启 business、规范化表、连接池、租约、Redis 通知和回环 mTLS，证书按角色分目录。主场景只读取文字与指标，不需要媒体或模型。

[子进程](../echoagent-python/scripts/multiprocess_site_child.py) 用文件闸门指定首持有人并暂停交接、交付或接管，用请求钩子限制和统计真实桥调用。未替换网站身份、HTTP 响应、SQL、mTLS 或 Worker 执行结果。以下均为单次观测，闸门释放到下一帧包含调度、鉴权和业务开销，不能当作 Redis 基准或线上延迟承诺。

| 场景 | 本次结果 |
|---|---|
| 并发幂等 | 视频 1002 经两个 API 同键提交，1 条运行、1 次查数，SQL 与答复均为 1，异体 409 |
| API-1 → Worker-1 → API-2 | 1001 的 12 月 25、24、23 日分别为 4、2、0，每日仅查一次。每次 5 帧，游标 1 重放 4 帧。放行到下帧为 164.547、193.691、145.153 ms |
| mTLS 交接 | [签发端](../echoagent-python/src/echoagent/worker_grants.py) 在写出前消耗当前引用的围栏令牌。相同有效租约二次交接被拒 401 `AUTH_CONTEXT_EXPIRED`，额外身份查询 0。该约束限定交接次数，网站 JWT 的有效期仍由网站管理 |
| 报告与隔离 | 5 条评论、4 条弹幕，HTML 和 JSON 可读，原文池 9 条逐行核对。13 帧，重放 12 帧，放行到下帧 137.933 ms。运行、SSE、HTML、JSON 跨账号均 404，视频撤权均 403 |
| 交接后真实登出 | 旧流收过排队帧，登出后 70.42 ms 断流，新增 0 帧。Worker 业务桥与 API 新读均 401，指标读取 0。重新登录后从日志回放失败运行的 4 帧 |
| 续权 | 导出后使网站会话过期，`WAITING_AUTH` 时旧授权续接 401。重登从 API-2 发 `POST /runs/{runId}/analysis/resume`，同一运行、同一清单，`authGeneration=1`，快照读取 1 次，16 帧 |
| 取消与强杀 | 在 `WAITING_OPERATION` 从另一 API 取消，5 帧、0 产物。另一次交接后强杀 Worker-1，Worker-2 用围栏 2 接替 1，6,059.903 ms 后取得租约并重新交接。1 个产物、13 帧。旧持有者在独立事务写入时获 409 `STALE_WORKER_LEASE`，写入回滚 |
| 凭据与清理 | 按运行校验 Redis 49 条 32 字节摘要。核查 Agent 5 表、网站 6 表，未匹配已签发 JWT、合成账号口令或 Redis 密码，网站两账号保存 PBKDF2 哈希。检查点无 Agent Redis 键，网站会话限制见顶部。全部子进程退出，临时证书和目录清除 |

另跑原有目录与概览探针、单站登录及媒体探针。后者覆盖 Redis 掉线 503、空库 401、重新登录、MinIO 与 FFmpeg，六个读取端点复核登录、越权、换版 409 与退出。媒体语义使用原有隔离测试桩。

## 复验

在仓库根目录使用 PowerShell，确保本机 uv 缓存已装齐锁定版本、前端依赖已准备好、OpenSSL 在 PATH。下面给出全量单进程命令。本轮另将全部测试文件按路径排序后以 4 为步长分成不重叠的 4 组，并核对收集总数。

```powershell
npm.cmd --prefix EchoVideo/front run test:agent
if ($LASTEXITCODE) { throw 'Frontend checks failed' }
Set-Location echoagent-python
$env:PYTHONPATH='src'
$env:PYTHONUTF8='1'
function Invoke-R11Check {
    & uv run --offline --no-project --isolated --python 3.11 --with-requirements requirements.lock @args
    if ($LASTEXITCODE) { throw "Check failed with exit code $LASTEXITCODE" }
}
Invoke-R11Check python -m pytest -q
Invoke-R11Check ruff check src tests scripts
Invoke-R11Check ruff format --check src tests scripts
Invoke-R11Check python scripts/inspect_routes.py
Invoke-R11Check python scripts/freeze_contracts.py --check

$out = 'build/r11-' + [guid]::NewGuid().ToString('N')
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
    Invoke-R11Check python scripts/evaluate_blind.py --mode $mode @flags --check-baseline $baseline --output "$out/$file"
}
```

继续在同一 PowerShell 会话运行。`JAVA_HOME` 指向 JDK 17，`MYSQL_HOME` 指向含 bin 的 MySQL 目录，`REDIS_SERVER` 为可执行文件路径。需具备 `EchoVideo/target/surefire-reports/TEST-com.orangecode.tianmu.utils.JwtUtilTest.xml` 对应的可用 classpath，或给合流脚本追加 `--classpath-file` 指向含已编译站点类与依赖的单行文件。最后一条独立媒体探针另需本地 MinIO 和 FFmpeg。

```powershell
$site = @('--jdk-home',$env:JAVA_HOME,'--mysql-home',$env:MYSQL_HOME,'--redis-server',$env:REDIS_SERVER)
Invoke-R11Check python scripts/multiprocess_site_check.py @site --output "$out/site.json"
Invoke-R11Check python scripts/autonomous_catalog_site.py @site --output "$out/catalog.json"
Invoke-R11Check python scripts/sessioncheck/check.py @site --minio-server $env:MINIO_SERVER --ffmpeg $env:FFMPEG
```

**门禁结果**　Python 3,002/3,002，其中原有 2,816 项，新增 186 项。Vue 206/206，Ruff 检查及 286 个文件格式检查通过，49/49 路由和冻结清单通过。规则、标准、引导、结构化对 R2，自主对 R8，正例严格交付依次为 27、26、26、26、70（分母各 70）。五组 `changed_cases=[]`，保护均 20/20，越权读取、未确认发布、虚构证据均 0。v1 已参与调试，仅衡量回归。

## 第 12 轮建议顺序

1. **反馈**　用 `feedback/reading.py` 和 `materials.py` 将热评连续阅读要求落到游标、已读原文 ID 和停止条件。`Materials.projection` 现有 32,768 字节门槛含预留量，补 32,767/32,768/32,769 字节与多字节边界对照。`feedback/reports.py` 目前超 256 KiB 直接失败，改为按优先级收缩图片与引文，原件可由已授权快照回填，补齐代表项的来源、精确条数和回复链。
2. **视频**　沿 `video/analysis.py` 与 `video/index.py` 按账号、来源版本、片段和模型版本合并并发任务。`video/notes.py` 用私有对象存储暂存正文，先核验摘要再发布指针，覆盖换版、删除、丢回包与未知派发止损。
3. **运行时**　为 `storage_relational.py` 增加按 `(owner, run_id, sequence)` 有界续读，保留先订阅、逐帧授权和唯一 DONE。记录多帧重放新增的鉴权请求与时延。将 `worker_runtime.tick`、`memory_queue`、笔记和 Trace 的全量扫描改为到期索引与有界领取，以本轮的强杀、撤权和续权场景回归。
