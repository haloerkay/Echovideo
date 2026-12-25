> **历史存档**　此处保留 [10fce9a 时的交接原文](https://github.com/haloerkay/Echovideo/blob/10fce9ae7c0e43f379bb476cccc08f09232ddcf2/HANDOFF.md)，仅调整仓库内相对链接。下文的启动分支、源码行号、测试数量和下一步均按原记录理解。接手当前版本请先读[根目录交接](../../HANDOFF.md)。

# EchoVideo 工程交接 · 2026-12-25

**最新接手点**　分支 `haloerkay/round9`，Python 0.9.0。第二阶段基于 [0bdaf3f](https://github.com/haloerkay/Echovideo/commit/0bdaf3f925b863fbee781ce30f3c87bf428942c1)，先看[任务约束、工具检查、交付与恢复](../../docs/PHASE2.md)。升级前排空旧任务，保留现有数据库、授权配置和历史证据。未合并主线或切换流量。

**前序工作**　[第一阶段修复](../../docs/PHASE1.md)覆盖目标、日期、报告回读与续权问题。[第九轮实测](../../docs/ROUND9.md)保留当时真实模型的结果与失败项。本轮未重新测量这些指标。

```sh
git clone --branch haloerkay/round9 https://github.com/haloerkay/Echovideo.git
cd Echovideo
git log -1 --oneline
git diff --stat 0bdaf3f..HEAD
python3 scripts/run_site.py assistant
```

- 默认入口不需要模型密钥。使用合成数据和固定演示账号，内存记录随进程退出清空。需要验证模型提案时可以[用同一套 Vue 页面接入本机模型](../../docs/START.md#接入本机模型)。服务需要自己提供，启动器不下载权重。
- 新运行采用 `echovideo-python-v9`。升级前排空旧队列、保留原配置和快照。先看 [Service.restore](../../echoagent-python/src/echoagent/service.py#L126-L180)，不要通过改写旧版本号恢复或重放工具。分步模式、结构化输出和本机向量服务默认关闭。
- [业务联调](../../docs/ROUND9-BUSINESS.md)覆盖服务专用令牌撤销、媒体换版和重启。实际部署时需同步更新网站端拦截器。沿用原有的 Redis 会话寿命，投产前应单独确认。前端源码保持不变。
- 先看[多轮对照](../../docs/ROUND9-DIALOGUE.md)和[偏好召回](../../docs/ROUND9-RECALL.md)的独立样本。下一轮优先核对复合交付、日期连续追问、真实音视频依据和建议质量。已经看过的样本只做回归，另准备新样本检验泛化能力。

## 第八轮历史接手点

**第八轮**　分支 `haloerkay/round8`，Python 0.8.0，基于[第七轮整合](https://github.com/haloerkay/Echovideo/commit/9b74692a38ef1c9c69aa55b1ee73189f4d935483)。请先读[第八轮实测、已知缺口与复验命令](../../docs/ROUND8.md)。Java 网站、原版 Agent、Vue 和 Python 服务都在本仓库。保留对照端，未合并主线或切换流量。

```sh
git clone --branch haloerkay/round8 https://github.com/haloerkay/Echovideo.git
cd Echovideo
git log -1 --oneline
git diff --stat 9b74692..HEAD
python3 scripts/run_site.py assistant
```

- 无密钥演示走固定身份和合成数据。要复核[实际工具提案](../../docs/NATIVE.md)，请单独启动模型和 Python 服务。分步调用、向量复核均默认关闭。
- 新请求使用 `echovideo-python-v8`。迁移前排空旧队列并保留旧配置和数据库快照。旧运行恢复前请核对 [Service.restore](../../echoagent-python/src/echoagent/service.py#L126-L179)，避免重放已提交的工具。
- 下一轮先复核[真实会话边界](../../docs/ROUND8-BUSINESS.md)中的网站过期配置，再补[双端证据](../../docs/ROUND8-PARITY.md)中仍有差异的任务。偏好实验保留[最后独立样本的失败记录](../../docs/ROUND8-RECALL.md)，下一次调参后需另出新题。
- 上轮资料见[第七轮整合报告](../../docs/ROUND7-INTEGRATION.md)和[持久化对照](../../docs/DIALOGUE_EVAL.md)。

## 12 月 24 日原始交接

以下内容保留原版本的启动方式、源码定位和实测记录。涉及版本和后续行动时，以顶部整合记录为准。

**接手点为第七轮代码 [3ba45e3](https://github.com/haloerkay/Echovideo/commit/3ba45e3e0d420a1a8beb19ec28d39547600c2cb9)，分支 `haloerkay/docs-project-handoff-review`。** 写交接时，远程 `main` 仍在第六轮 `4688229`。这份交接随单独的文档提交入库。尚未合并、部署或切换用户流量。本文日期和下文的“昨天”均以 `Asia/Shanghai` 为准。

项目目标是在保留视频社区和 Vue 交互的前提下，用 Python Agent 逐项承接 Java Agent 的用户行为。**本轮已能演示、回归和做隔离业务联调。线上等价替换仍待验证。** 当前最值得修复的是口语视频请求已分类成功、工具参数却被拒绝后无法完成取证的问题。第八轮尚未动工。

[先跑起来](#先跑起来) · [当日变更](#当日变更) · [请求执行路径](#请求执行路径) · [上下文与记忆](#上下文与记忆) · [恢复与写入](#恢复与写入) · [验证结果](#验证结果) · [下一步](#下一步)

## 先跑起来

### 确认接手版本

已有工作区先看本地修改，以下只读命令从仓库根目录执行。`git merge-base` 退出码 0 表示当前提交包含第七轮。若历史是浅克隆，先确认已取到相应提交。后续分支若已有新工作，先看增量。

```sh
git status -sb
git branch -vv
git log -5 --oneline
git ls-remote --heads origin main haloerkay/docs-project-handoff-review
git merge-base --is-ancestor 3ba45e3 HEAD
git diff --stat 4688229..3ba45e3
git diff --stat 3ba45e3..HEAD
```

新工作区可直接克隆交接分支，避免默认检出旧版。

```sh
git clone --branch haloerkay/docs-project-handoff-review https://github.com/haloerkay/Echovideo.git
cd Echovideo
```

### 建立可重复的本地基线

本轮使用 Windows、PowerShell、Python 3.11。以下在没有网站、模型、数据库或发布配置的独立终端执行。服务依赖来自 [requirements.lock](../../echoagent-python/requirements.lock)，含 Windows 的 `tzdata`。首次用 uv 可能需要联网安装依赖，缓存齐全可在 `uv run` 后加 `--offline`。不要用 `python -O`，部分验收依赖断言。

```powershell
Set-Location -LiteralPath echoagent-python
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
function Invoke-AgentCheck {
    & uv run --no-project --isolated --python 3.11 --with-requirements requirements.lock @args
    if ($LASTEXITCODE -ne 0) { throw "检查退出码 $LASTEXITCODE" }
}

Invoke-AgentCheck python scripts/freeze_contracts.py --check
Invoke-AgentCheck python scripts/inspect_routes.py
Invoke-AgentCheck python -m pytest -q --tb=short tests/test_model_eval_v7.py tests/test_preparation_v7.py tests/test_contracts_v7.py
Invoke-AgentCheck python scripts/evaluate_model.py --output "build/scripted-$([guid]::NewGuid()).json"
```

预期依次为契约匹配、49 条路由、45 项通过、脚本模型 19/19。使用已有虚拟环境时，在服务目录安装锁定依赖、设置 `PYTHONPATH=src`，去掉 `Invoke-AgentCheck` 前缀即可。需要完整验收时在同一终端继续执行。

```powershell
Invoke-AgentCheck python -m pytest -q -k v7 --tb=short
Invoke-AgentCheck python -m pytest -q --tb=short
Invoke-AgentCheck python -m ruff check .
Invoke-AgentCheck python -m ruff format --check .
Invoke-AgentCheck python scripts/evaluate.py --output "build/offline-$([guid]::NewGuid()).json"
Invoke-AgentCheck python scripts/crashcheck.py
Invoke-AgentCheck python scripts/smoke.py
Invoke-AgentCheck python scripts/rehearse_cutover.py
```

契约脚本的 `--check` 只核对冻结清单。出错先看导入的 Java 版本、技能文件、UTF-8 和换行差异，保留旧清单用于定位。`crashcheck.py` 故意终止隔离子进程，按父进程的五个场景结果判读。离线分流演练不会切换站点。

### 从界面验证一条完整任务

另开终端，在仓库根目录执行 `python scripts/run_site.py assistant`，Windows 也可用 `py -3.11`。首次需要 Node.js 和 npm 构建前端，本轮使用 Node 24.13.0。打开 [本地助手](http://127.0.0.1:8210/agent)，建议使用独立浏览器窗口。这里是固定演示账号、合成数据和内存库，重启会清空。启动器隔离了业务和模型配置。需要真实文本模型时使用后文的专项脚本。

1. 发送“查视频1001昨天的弹幕数，然后只根据昨天的评论写一条弹幕草稿”。首轮应为 `NEEDS_INPUT`，列出两项供选择，尚未读取反馈或生成草稿。
2. 在同一会话答“第二项”。核对材料只有 `COMMENT`，时间为上海昨天零时至今天零时，右端不含。输出只有一条 `DANMAKU`，状态 `DRAFT`。草稿所需的视频证据仍须校验。
3. 打开“查看过程”，检查实际执行的工具、证据和终态。旧补答关系不能重复消费。这个例子可同时发现误拆任务、范围扩大、来源与输出混淆及自动发布问题。

静态预览 `preview` 只看社区页面。完整站点先用 `python scripts/run_site.py dev --check` 检查本机依赖和端口，再按[启动手册](../../docs/START.md)准备独立业务环境。该检查不会验证中间件或凭据。完整站点有消费消息与写入能力，勿连接生产设施。

## 当日变更

### 区分既有背景和本次开发

以下是当天仓库第一父链的代码里程碑。前六轮是本轮开始时已存在的基础。旧交接中的 382 项 Python 测试、旧行号和“第七轮待执行”均属于第六轮快照。当前实现以本分支源码、测试和逐轮实测为准，无需依赖工作区之外的交接文件。

| 提交 | 当时的交付 | 回查入口 |
| --- | --- | --- |
| `8020b12`、`3927423` | 固定上游契约，建立 Python 服务、领域证据和迁移检查 | [早期设计](../../docs/echoagent-python/README.md) |
| `6c9d629`、`b08c1bf` | 完整网站树入库，打通 Vue、本地助手和完整站点入口 | [第二轮](../../docs/STATUS.md) |
| `fe1af05` | 持久化交付、范围记忆、可回退的账号分流 | [第三轮](../../docs/ROUND3.md) |
| `a6d73c3` | 多轮业务追问、报告续接、互动草稿和跨服务验证 | [第四轮](../../docs/ROUND4.md) |
| `8a1aa53` | 区间统计、视频片段、个人记忆与追踪 | [第五轮](../../docs/ROUND5.md) |
| `4688229` | LangGraph 检查点、反馈续权、冻结批次发布幂等 | [第六轮](../../docs/ROUND6.md) |
| `3ba45e3` | 动态意图与任务选择、多轮对照、长对话、个人记忆、模型和网站联调 | [第七轮](../../docs/ROUND7.md) |

### 第七轮交付清单

`4688229..3ba45e3` 共改动 **75 个文件，新增 8,949 行，删除 380 行**，含测试、JSON 报告和文档。按目录为根 README 1 个、docs 12 个、Python 服务顶层 3 个、scripts 11 个、src 29 个、tests 19 个。可用 `git diff --name-status 4688229..3ba45e3` 查看精确清单。没有修改 `EchoVideo/` 下的 Java 网站、Java Agent 或 Vue 源码。Java 联调夹具放在 Python 服务的脚本目录。

| 工作 | 本轮做了什么 | 最直接的回归入口 |
| --- | --- | --- |
| 意图和任务选择 | 区分帮助、讨论、正文引文、数据请求、复合任务、跨账号与弱线索。改写后的选择可跨安全恢复点保留，准备阶段消耗计入预算 | [准备与恢复](../../echoagent-python/tests/test_preparation_v7.py) |
| 取材和交付 | 解析限定、排除、冲突、画面和时间。分离草稿取材与输出，明确数量支持 1 至 10 条。修正部分视频编号被当作时间的情况 | [材料范围](../../echoagent-python/tests/test_feedback_sources_v7.py) · [草稿范围](../../echoagent-python/tests/test_draft_scope_v7.py) |
| 对话 | 先建立双端逐轮对照，再重做主题延续、换题、改写、原文复述、按字节压缩和可选持久化节选 | [上下文](../../echoagent-python/tests/test_context_v7.py) · [节选](../../echoagent-python/tests/test_chat_digest_v7.py) |
| 记忆 | 支持相邻声明、显式批量保存、来源更正与删除、可选后台整理、相关性筛选和回环向量补充 | [学习](../../echoagent-python/tests/test_learning_v7.py) · [批量](../../echoagent-python/tests/test_memory_batch_v7.py) · [队列](../../echoagent-python/tests/test_memory_queue_v7.py) |
| 实测与可移植性 | 新增多轮、记忆和真实文本模型对照，登录与重启联调，扩展 MySQL 检查，补齐 Windows 时区依赖与 UTF-8、CRLF 契约检查 | [模型脚本测试](../../echoagent-python/tests/test_model_eval_v7.py) · [契约测试](../../echoagent-python/tests/test_contracts_v7.py) |

### 目录和职责

- [Python Agent](../../echoagent-python/README.md) 使用 FastAPI、LangGraph、HTTPX 和 SQLAlchemy。包版本仍为 `0.6.0`，运行受理策略为 `echovideo-python-v7`，普通对话投影版本为 `echovideo-v7`。三者用途不同。
- [Java 网站](../../EchoVideo/src/main/java) 持有身份、视频访问控制、业务数据与实际发布事务。Python 通过 [business.py](../../echoagent-python/src/echoagent/business.py) 调用业务桥。
- [Java Agent](../../EchoVideo/agent) 是在库对照端。变动该模块前读 [AGENTS.md](../../EchoVideo/agent/AGENTS.md)。[Vue 前端](../../EchoVideo/front) 复用现有 HTTP 和 SSE。`EchoVideo/` 是普通 Git 目录，克隆要保留完整源码、技能和素材。
- [功能对照](../../docs/PARITY.md) 记录实现差异和待验项。[配置表](../../echoagent-python/README.md) 列出服务环境变量。[追踪](../../docs/TRACE.md) 用于诊断，业务事实以受权数据及证据为准。

## 请求执行路径

排查时先拿到同一运行的 `runId`、`sessionId` 和 `X-Trace-ID`。下面的 HTTP 路径均省略 `/api/agent`，需要当前账号的 Bearer 身份。只保存脱敏标识和必要字段。源码路径相对 [echoagent-python/src/echoagent](../../echoagent-python/src/echoagent)。

| 顺序 | 读哪里 | 要确认的问题 |
| --- | --- | --- |
| 1. 受理 | [app.py](../../echoagent-python/src/echoagent/app.py) → [Service.create](../../echoagent-python/src/echoagent/service.py) → [Ledger.admit](../../echoagent-python/src/echoagent/ledger.py) | `POST /runs` 返回 202 和 `Location`。同账号同幂等键同请求体复用原运行，冲突返回 409。核对会话单活、模型修订、策略指纹和截止时间 |
| 2. 确定目标 | [workflow.prepare](../../echoagent-python/src/echoagent/workflow.py) → [planning.resolve](../../echoagent-python/src/echoagent/planning.py) | 先尝试 `memory.direct` 和 `dialogue.repeat`。再处理越权、引文、任务选择和 [native_dialog.resolve](../../echoagent-python/src/echoagent/native_dialog.py) 的补答或上下文。检查用户实际选择的子句 |
| 3. 冻结范围 | [native_plan.freeze](../../echoagent-python/src/echoagent/native_plan.py) · [feedback/scope.py](../../echoagent-python/src/echoagent/feedback/scope.py) · [draft_plan.py](../../echoagent-python/src/echoagent/draft_plan.py) | 确认视频、日期、来源、片段、允许的技能和工具。材料种类与输出种类分别解析。模型计划不适用时，可走 query、history、video、interaction 等领域路径 |
| 4. 执行 | [workflow.model / tool](../../echoagent-python/src/echoagent/workflow.py) · [Session](../../echoagent-python/src/echoagent/native.py) · [catalog.validate](../../echoagent-python/src/echoagent/catalog.py) | 普通聊天按需装配上下文与偏好。模型提出调用，宿主先预检整批再执行。反馈走独立的[等待与分阶段流程](../../echoagent-python/src/echoagent/feedback/README.md) |
| 5. 交付 | `Session.finish` → `workflow.decide` → `Service` / `Ledger.deliver` | 模型路径的业务结论须有匹配证据。回答与澄清互斥，澄清不能夹带证据或产物。交付前重新校验权限和引用。检查快照、消息、证据、事件及终态的一致性 |

**选择任务。** 同一视频最多列出四个独立目标。用上轮 `sessionId` 和最新待补答的 `replyToRunId` 创建新一轮，使用新幂等键。普通补答窗口为 24 小时，任务选择还要求上海自然日未变。`_select` 复核原句、编号和视频，只复用选中的原始子句。材料组合、两日对比可属于一个目标。现阶段没有自动串行执行所有子任务的能力。

**意图确认。** `ECHO_MODEL_FIRST` 默认关闭。配置文本模型并开启后，`_interpret` 对部分口语线索先检查唯一目标、权限与可冻结条件，再发一次无工具分类请求。只可确认宿主给定的候选或请求澄清。无效响应、提议工具或服务不可用时回到澄清。`preparationCalls` 计入运行消耗，恢复时不能重置。

**工具纠错。** 每批 1 至 4 个调用，按批次开始时的技能授权统一预检。`read_skill` 和依赖它的新工具须分批调用。可纠正的 `catalog.Rejected` 会清空被拒参数，仅保留关联信息和受控错误路径，整批不执行。`Session.correction` 允许两次输入纠错，超限为 `TOOL_FAILURE_LIMIT`。重复已完成调用可触发 `NO_PROGRESS`，缺少必要业务证据为 `EVIDENCE_REQUIRED`。改动时配套跑 [test_native_tools.py](../../echoagent-python/tests/test_native_tools.py)，详见[原生工具约束](../../docs/NATIVE.md)。

**预算。** [model.py](../../echoagent-python/src/echoagent/model.py) 的默认前台决策上限为 8 轮，文本工作上下文上限为 16 次请求、64,000 计量单位，单次模型超时 30 秒。缺失用量时涉及序列化请求字节和输出上限估算。实际账单需另核对，勿把内部计量直接当成提供商计费 token。

## 上下文与记忆

### 同一会话中“前面说过什么”

[dialogue.py](../../echoagent-python/src/echoagent/dialogue.py) 决定可用链和提问类型，[chat_window.py](../../echoagent-python/src/echoagent/chat_window.py) 负责预算，[chat_digest.py](../../echoagent-python/src/echoagent/chat_digest.py) 负责可选持久化。先检查模型实际收到的历史，再判断回答错误发生在哪一步。

| 场景 | 现行规则 |
| --- | --- |
| 关联链 | 同账号、同会话、前序引用一致且轮号连续。遇工具结果、业务权限、敏感内容、记忆引用、失败或断链停止扩展。换题清除旧话题影响 |
| 默认历史 | 最多向前查 24 对、32,768 字节。最近最多 4 对。存在更早内容时，显式回顾、累计 8 对或达到 5,632 字节可触发压缩。故事续写可保留开篇设定 |
| 预算 | 节选最多 1,800 字节，连近期问答共 6,000 字节。按紧凑 UTF-8 JSON 计量，当前输入、系统提示和偏好单独计算 |
| 改写与逐字复述 | 改写要求上轮完整可用。指定轮次的逐字复述从常规窗口取原回答，零模型调用。原文不可用时澄清，不能拿节选补全文字 |
| 持久化 | `ECHO_CHAT_SUMMARIES=1` 且账号记忆模式 `ON` 时，符合条件的连续追问或回顾最多检查 64 对、98,304 字节。按四对分块，每个会话一份带轮次、指纹和遗漏标记的本地节选。实际发给模型仍限 6,000 字节 |

`workflow.model` 发出请求前和 `Ledger.deliver` 事务中都要复核引用及节选。清空、撤权、删除和更正后，应检查后续改写、复述等派生回答是否仍可用。回归见[撤权传播](../../echoagent-python/tests/test_digest_revocation_v7.py)和[交付前重启](../../echoagent-python/tests/test_context_recovery_v7.py)。

### 跨会话“用户允许记住什么”

[记忆说明](../../docs/MEMORY.md)详列接口和冲突决策。排错时分别核对账号设置、来源、当前条目版本、是否分享到模型、最终引用，避免把“保存成功”和“本轮应使用”混为一谈。

| 环节 | 开关与代码 | 行为边界 |
| --- | --- | --- |
| 主动保存 | `ECHO_MEMORY_ENABLED` 默认 1，仍检查本人设置。[memory.py](../../echoagent-python/src/echoagent/memory.py) · [memory_learning.py](../../echoagent-python/src/echoagent/memory_learning.py) | 支持明确单条声明和“请记住刚才这两条”等相邻 2 至 4 条声明。缺失、冲突或否定时阻止部分写入。手工维护的内容受保护 |
| 更新与删除 | [memory_sources.py](../../echoagent-python/src/echoagent/memory_sources.py) | 可识别的单值属性可沿原 ID 更新版本。删除较早的来源会话保留已有更新，删除最新有效来源会移除相应提取条目。手工条目独立保留。历史引用按当前授权和版本判断 |
| 自动整理 | `ECHO_MEMORY_AUTO_EXTRACT` 默认 0，`ECHO_MEMORY_BACKGROUND` 默认 0。[memory_queue.py](../../echoagent-python/src/echoagent/memory_queue.py) | 新账号默认不自动提取。后台开关只改变处理时机，需账号 `mode=ON` 且 `autoExtract=true`。每批最多 16 项，批内先处理较新的更正，提交时复核来源、指纹和授权。主动保存保持同步 |
| 分享偏好 | `ECHO_MODEL_PREFERENCES` 和 `ECHO_MODEL_SCOPED_PREFERENCES` 均默认 0。[memory_recall.py](../../echoagent-python/src/echoagent/memory_recall.py) | 普通聊天最多 4 条、4,096 字节。主题或当前视频偏好还需范围开关和有效授权。明确拒用记忆时不得携带偏好 |
| 向量补充 | `ECHO_MEMORY_EMBEDDING_PORT` 与 `ECHO_MEMORY_EMBEDDING_MODEL` 默认未配。[memory_semantic.py](../../echoagent-python/src/echoagent/memory_semantic.py) | 保留词项命中，符合条件时从最多 12 条本人 `USER/self` 偏好中增补至多 1 条。仅访问受信的本机回环服务，超时 0.8 秒，默认最低余弦 0.90、分差 0.05。向量不落库。匹配服务故障退回词项，授权失败仍生效 |

**建议回放。** 用同一测试账号在 A 会话主动保存学校，B 会话主动更正学校，再建手工偏好。观察 `GET /runs/{id}/memory-jobs`、`GET /runs/{id}/memory` 与 `GET /memories`。重启后依次删除 A、B，应先保留新版，最后只剩手工偏好。另测模型调用期间撤权。[并发回归](../../echoagent-python/tests/test_memory_races_v7.py)覆盖中途修改和删除，[语义回归](../../echoagent-python/tests/test_memory_semantic_v7.py)覆盖拒绝携带、歧义和失败回退。

## 恢复与写入

[Store](../../echoagent-python/src/echoagent/store.py) 使用单写者，Uvicorn 只开一个 worker。默认内存 SQLite 不能验证重启。使用独立文件库或隔离的 MySQL，区分演示身份、网站绑定、Java Agent 库和 Python Agent 库。外部报告库要保持原存储绑定。检查点不能保存原始网站令牌、模型密钥或完整规划对话。

| 观察到的状态 | 处理路径 |
| --- | --- |
| `NEEDS_INPUT` | 上一运行已经结束。用户补充信息后创建关联的新运行。重复、过期或非最新待补答关系会冲突 |
| `QUEUED` 且业务身份需恢复 | 原账号重登，在时限内按原请求体和原 `Idempotency-Key` 再次提交。没有可复用键的业务排队请求可报 `AUTH_CONTEXT_EXPIRED` |
| `RUNNING` 中断 | 先看 [Service.restore / recover / reconnect](../../echoagent-python/src/echoagent/service.py) 和 [checkpoints.py](../../echoagent-python/src/echoagent/checkpoints.py)。可恢复的是冻结的指标或历史读取、待校验交付结果。业务账号重登后可通过原运行 SSE 订阅唤醒，仅读详情不会唤醒。没有安全检查点时返回 `RUNNER_LOST`，避免重复模型调用 |
| `WAITING_OPERATION` | 仍是原运行。看 [feedback/recovery.py](../../echoagent-python/src/echoagent/feedback/recovery.py) 和 `GET /runs/{id}/analysis`。需要续权时由原账号调用 `POST /runs/{id}/analysis/resume`，复核原范围、版本和已消耗预算 |
| `EXECUTION_POLICY_CHANGED` | 对照 `ledger.policy` 和 `Service.restore`。升级前排空在途任务。旧策略排队、未封存的旧等待任务或缺失有效策略时，不能按新语义重做规划。已封存任务也须通过兼容性、权限、版本和预算检查 |
| SSE 断流 | `GET /runs/{id}/events` 用最后已收序号作为 `Last-Event-ID` 续读。核对序号连续、终态只有一个末尾 `DONE`，再对照 `GET /runs/{id}`。检查代理是否关闭 SSE 缓冲 |

**发布是独立事务。** `ECHO_ALLOW_PUBLISH` 默认 0。只有用户另行确认才进入 `POST /runs/{id}/creator-draft/confirm`。若处于 `PUBLISHING` 且结果未知，先查网站回执和原草稿，保留同一批次的条目 ID、顺序、原文、播放位置及证据。禁止自动重发、换版本重投或重建草稿绕过幂等。核对 [interaction.py](../../echoagent-python/src/echoagent/interaction.py)、[发布手册](../../docs/PUBLISH.md) 和[账号分流手册](../../docs/ROLLOUT.md)。同一账号只交给一个 Agent 写入，切换账号路由不会迁移旧会话或回执。

## 验证结果

### 如何读这些数字

下表前四行在整理交接时使用第七轮代码复跑，后续各行来自当日已保存的专题验证记录。各组有重叠，分母含义不同，不能加总推算完成百分比。

| 检查 | 结果 | 判读与证据 |
| --- | --- | --- |
| Python | 全量 711/711，交接快速集 45/45 | 711 中原有 382、第七轮 329。Ruff 检查与格式均通过，147 个文件 |
| 契约与路由 | 49/49 方法和路径，8 个技能、21 个工具的冻结描述匹配 | [清单](../../echoagent-python/src/echoagent/baseline.json)未覆盖全部响应字段与错误语义 |
| 离线行为与脚本模型 | [行为断言](../../docs/EVALUATION.md) 33/33，脚本模型 19/19 | 前者关联 24 个场景、7 个工程项，后者使用固定回答。两者都不能评价真实回答质量 |
| 中断与切换 | [硬退出](../../docs/CRASHCHECK.md) 5/5，回环 HTTP、SSE 冒烟和离线灰度回退演练通过 | 包括在途模型失败、交付前恢复、只读恢复、取消、删除。没有切换真实流量 |
| 真实文本模型 | Qwen2.5-0.5B-Instruct 由 15/19 提高至 18/19，推理 19 次降至 17 次 | [调整前](../../docs/round7-model-before.json) · [调整后](../../docs/round7-model-after.json) · [复核笔记](../../docs/ROUND7-MODEL.md)。同组问题用于调整，画面是合成数据 |
| 语义召回 | BGE 默认门槛命中相关 1/7，无关误带 0/9 | [向量回放](../../docs/ROUND7-RECALL.md)唯一命中来自词项。0.60 时为 3/7 和 0/9，0.55 时为 4/7 和 1/9。未做独立留出验证或线上延迟测试 |
| Java 网站 | 9 个测试类 35/35，另做登录、两次进程中断和撤权验证 | [实测与命令](../../docs/ROUND7-BUSINESS.md)用真实 Spring MVC、JWT、MySQL 8.0.45。重新登录后一次恢复且未重复取数，一次视频撤权后停止。Redis 为内存替身。独立 FFmpeg 取帧测试使用真实编解码，MinIO 读取为替身 |
| Java 对照与 Vue | 上下文 32 通过、2 跳过，个人记忆 76 通过、1 跳过。Vue 197/197，构建成功 | [测试范围](../../docs/ROUND7.md)仅涵盖选定 Java 类，跳过的三项需要真实模型。Vue 仍有 15 条 ESLint 警告和构建提示 |
| Python 持久化 | 独立 MySQL 8.0.45 通过单写者、12 路并发幂等、重启、更正及按来源删除 | [check_mysql.py](../../echoagent-python/scripts/check_mysql.py) 会写数据。`ECHO_CHECK_DATABASE` 只指向新建的 `echo_test_*` 空库，勿和 Java、网站或其他对照复用 |

### 双端对照还有哪些差异

- [多轮逐项结果](../../docs/round7-turns.json)来自 [compare_turns.py](../../echoagent-python/scripts/compare_turns.py)。8 组会话 35 轮，Python 自身行为断言 35/35。两端状态、错误码和停止原因同时一致 30/35，双方都有可比回执时证据一致 8/11。14 轮普通聊天两端都澄清，无法据此判断故事质量。
- **日期和来源要逐字段验。** 两处日期追问，Python 按最新明确日期重查，Java 沿用旧日期。未给区间的评论反馈，Python 默认从受理前七天起，Java 对照从 1970 年起。两边演示数量可能相同。先核对视频、上海日期、起止、来源、完整性和追问关系，再核对数字。第六轮取材示例 4/8，当前 Python 回归 8/8。
- [记忆逐项结果](../../docs/round7-memory.json)来自 [compare_memory.py](../../echoagent-python/scripts/compare_memory.py)。两端更正和按来源删除结果一致，作业类型与两处历史引用可用性不同。Java 使用 [MemoryDemo.java](../../echoagent-python/scripts/fixtures/MemoryDemo.java) 提供两条固定声明和演示授权，只能据此判断存储流程。
- [双端复现步骤](../../docs/ROUND7.md#多轮对照)使用 JDK 17、仓库内打包的 Java Agent 和独立演示端口 18471。两端使用新会话，跨上海零点时重跑。持久化对照需两个新库，Java 侧本轮用 `utf8mb4_bin` 通过 V1 至 V36。默认排序规则曾触发 V7 外键不兼容，保留原迁移。网站身份实验另用 [BridgeSite.java](../../echoagent-python/scripts/sessioncheck/BridgeSite.java) 和 [check.py](../../echoagent-python/scripts/sessioncheck/check.py)。

### 复现尚未修复的真实模型失败

先查看 `docs/round7-model-after.json` 的 `objective.failures` 与 `turns` 中 `key=spoken`。用户输入为“视频1001开头那段在演啥”。`classification=true`，`preparation_calls=1`，共 3 次模型调用。额外参数导致提案被拒，`tools=[]`、`video_evidence=[]`，最终 `FAILED / EVIDENCE_REQUIRED`。失败项为 `terminal` 和 `tool_plan`。拒绝无效提案和不交付无证据结论是正确的保护行为。

如已准备好[固定版本和独立推理环境](../../docs/ROUND7-MODEL.md)，在 `echoagent-python` 下用两个终端。第一个终端的 Python 需另有 PyTorch 和 Transformers，替换示例路径。本轮本机临时权重已清理，仓库没有模型文件。等待终端 A 显示 `Ready` 后，在终端 B 直接运行 uv 并查看退出码。完成后在 A 按 Ctrl+C 停止本机服务。

```powershell
# 终端 A
python scripts/fixtures/qwen_server.py --model-dir 'D:\models\Qwen2.5-0.5B-Instruct' --port 18477
```

```powershell
# 终端 B
$report = "build/qwen-$([guid]::NewGuid()).json"
uv run --no-project --isolated --python 3.11 --with-requirements requirements.lock python scripts/evaluate_model.py --local-port 18477 --model Qwen2.5-0.5B-Instruct --output $report
$LASTEXITCODE
if (Test-Path -LiteralPath $report) {
    $result = Get-Content -Raw -Encoding utf8 -LiteralPath $report | ConvertFrom-Json
    $result.objective
    $result.turns | Where-Object { $_.key -eq 'spoken' }
}
```

[evaluate_model.py](../../echoagent-python/scripts/evaluate_model.py) 只新建报告。0 表示客观检查通过，1 表示有失败项，2 表示参数或输出路径问题。无端口时走固定替身。实测使用贪心解码、最多 192 个新 token，仅本机回环。核对本机端口实际服务后再标注模型版本。原 JSON 的 `semantic_quality=NOT_ASSESSED` 说明程序没有给回答正确性打分。

Codex 对照原文还发现，`recap` 找到了人物、蓝伞和灯塔，也添加了原文没有的手电筒。`related` 收到了正确偏好，但虚构了地点附近的路线。前者需查原文和节选，后者需区分个人喜好和外部事实。保留这两种失败作为语义回归样例，尚无独立评审打分。

## 下一步

以下是建议顺序和验收方法。尚未运行第八轮实验，也没有调整默认阈值或引入新的生产依赖。

### 第一项工作 · 口语任务的工具纠错

1. **先冻结评测。** 保留 19 轮作为开发回归，另建不参与调提示的留出集。覆盖口语片段、同义改写、画面和留言混用、引文与否定、跨视频诱导、缺少权限、复合选择、跨日补答。逐条预标期望动作、目标、时间、允许证据和禁止调用。修改前跑一遍并保存脱敏报告。
2. **分段定位。** 依次看 `planning._interpret`、`native_plan.freeze`、`Session.start`、`catalog.validate`、`Session.correction`、`Session.finish`。对 `spoken`，预期先 `read_skill(name="video-content")`，再 `analyze_video_content(video_id=1001)`，最后核对视频证据。先用替身复现“额外字段 → 重提合法调用”和“持续无效 → 安全结束”。
3. **最小改动。** 优先试验只回传当前步骤允许的参数结构和已冻结条件，限定重新提案次数。继续预检完整批次。不得直接删除未知字段后执行原提案、改换视频、自动发布、伪造证据或把拒绝计作成功。若研究由宿主发起只读恢复，单独记录触发条件、重新授权、调用预算和实际执行者。
4. **给出可复核的比较。** 分别报告分类正确、首次合法调用、纠错后取证、终态成功、合理澄清和越权拒绝，附调用次数、延迟与失败样例。旧用例目标是实际取得 1001 的证据。留出集应显示改善，负例不得新增未经授权或超范围的调用。授权、预算、取消、重启和唯一交付需继续通过。

### 后续优先级

| 顺序 | 推进方向 | 建议验收依据 |
| --- | --- | --- |
| 第八轮第二阶段 | 长对话事实和记忆 | 构造 30、60、100 轮有更正、换题、撤权、删除及重启的会话，标明每个事实的原轮次。分开统计模型看不到的遗漏、看到却答错、新增无依据事实和正确表达未知。超出设计窗口的样本单列 |
| 同阶段 | 偏好召回 | 分开校准集和验证集，加入近义、同词异义、知识问答和拒用记忆。报告相关命中、误带、范围泄漏和延迟。先保留 0.90，依据独立结果再决定是否调整 |
| 第八轮第三阶段 | 真实多模态 | 选用有权处理的媒体，对照[视频实现](../../echoagent-python/src/echoagent/video/README.md)与[反馈流程](../../echoagent-python/src/echoagent/feedback/README.md)。人工标注画面、音频、时间戳和原始留言，分别核对取帧、转写、引用和结论 |
| 第九轮 | 基础设施故障 | 在隔离站点逐项注入 Redis 过期和断连、MinIO 不可用、队列重投、网关与网站共同重启。对照身份复验、业务读取次数、产物可见性、SSE 终态和写入回执 |
| 第十轮 | 替换验收 | 固定同一业务快照比较双端，列明保留的口径差异。再看延迟、消耗、故障恢复和回退。真实写入、流量切换及部署分别确认授权 |

### 下次交接应留下什么

在新记录中写明基线与提交、配置差异、数据来源、模型版本、分组分母、失败与跳过项、回退方法以及尚未验证的环境。报告放在新路径，保留本轮 JSON。提交前检查 `git diff --check`、`git status -sb` 和实际暂存清单，排除凭证、会话原文、数据库、模型权重及本地构建产物。更新本页的接手点和第一项可执行任务，让下一位维护者能从失败样例继续工作。
