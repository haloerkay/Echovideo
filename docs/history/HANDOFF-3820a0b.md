# EchoVideo 工程交接

**更新于 2026-12-25，上海时间**　从远程 `main` 继续。最近一批运行代码为 [933f92c](https://github.com/haloerkay/Echovideo/commit/933f92c0bf82133156dad2bf638285b06d0b5500)，开发基线 `ca3757d`。交接与复核数据在紧随其后的文档提交中。Python 包版本 `0.9.0`，[新任务执行策略](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/task_view.py#L9) `echovideo-python-v9`。

**接手摘要**　已完成第三阶段四批隔离验收，下一步按[第五批计划](#第五批执行顺序)验证真实模型能否稳定调用业务工具。若只问助手的多轮行为接近原版到什么程度，当前最直接的参照是[8 组 35 轮复测](../../docs/main-turns.json)中终态、错误码和结束原因一致 **30/35（85.7%）**，双端都有可比业务回执时范围一致 **8/11（72.7%）**。两项都不能代替全项目还原率。详见[分项口径](#还原度与验收依据)。

**最近一批结果**　[第四批任务规划](../../docs/PHASE3-PLANNING.md)修复了草稿条数、双日列举和“大前天”误读，规则新题 8/8，保护题 4/4。[同一网站双端复测](../../docs/PHASE3-AGENTS.md)中 Python 11/11，Java 脚本模型 2/11。此项检查授权、读数和证据。另有[网站浏览器复验](../../docs/phase3-site-planning.json) 17/17，均用隔离数据。缩小 `read_skill` 参数范围后，普通工具旧题无效调用由 11 题降至 2 题，严格交付仍是 0/18。生产全站和通用音视频模型仍待验收，保持当前模型和发布开关。

[用户目标](#用户目标与交付边界) · [接手步骤](#接手步骤) · [进度与范围](#进度与范围) · [本次变更](#本次变更记录) · [还原度](#还原度与验收依据) · [证据与差距](#证据与差距) · [源码路线](#源码路线) · [启动和复验](#启动和复验) · [第三阶段计划](#第三阶段计划) · [下一批](#第五批执行顺序) · [故障处理](#故障处理) · [交接清单](#交接清单)

## 用户目标与交付边界

- **产品与技术方向。** 以原版视频社区的创作者助手为参照，保留 Vue 页面、视频播放、账号归属与 Java 业务服务。用 Python、FastAPI、LangGraph 等逐步承接原 Java Agent。用户应能在自己选定的视频上连续追问、查数、核对引用、生成反馈和草稿，最后自行决定是否发布。保留两种 Agent，方便用相同输入查找差异和回退。
- **用户指定的开发顺序。** 第七轮先解决动态意图识别与任务规划，开展多轮对照，再改长对话上下文。后续沿进度最完整的分支推进，先做网站联调，再测真实模型。此后根据复验结果继续修复。每轮在仓库根目录维护中文交接，代码、评测与文档可追溯。本次指定交付到 `main`。
- **实现中的约束。** 账号、目标视频、业务日期、播放位置、材料来源和发布范围需要能从任务追溯到业务记录。缺目标时补问，矛盾条件不能静默覆盖，换账号、撤权、取消或重启后复核。模型可以提出动作，宿主约束调用，网站裁决权限，写操作需独立确认。不要为提高通过率绕过这些检查。
- **本次授权范围。** Git 发布仅涉及远程 `main`。未部署线上、切换真实流量、导入用户数据、开放真实发布或启用付费模型。下文第五批是建议的工程顺序，尚未执行。隔离测试的账号、媒体和问题均需与真实用户区分，提交时只保留脱敏证据。
- **资料入口。** [初始拆解](../../docs/echoagent-python/README.md)说明接口、运行时、视频、反馈、业务和迁移目标，[功能对照](../../docs/PARITY.md)连接 Java 与 Python 源码，[阶段三实测](../../docs/PHASE3.md)记录验收。若历史说明与本次证据冲突，按提交号复现并记录差异，不改写旧测试成绩。

## 接手步骤

1. **先核对仓库。** 本文所有路径均相对 `haloerkay/Echovideo` 仓库根目录。外层工作区若另有同名交接文件，以当前 Git 根目录为准。原 `main` 停在第六轮 `4688229`。发布前 `origin/haloerkay/round9` 位于 `ca3757d`，包含当时其他远程分支的历史，领先旧 `main` 10 个提交。本次沿这条历史快进 `main`，没有重写旧提交。普通克隆已含网站、Vue、两种 Agent 和素材，子模块数为零。
2. **先跑可控基线。** 新机器从[启动和复验](#启动和复验)的本地助手和专项测试开始。具备隔离业务环境时，优先核对登录、日指标与报告回读。仅有模型服务时，可单独重跑固定题集，标明使用合成业务。两条验证线可以独立推进。
3. **保留原始失败。** [浏览器回读](../../docs/PHASE3-REPORTS-BROWSER.md)和[真实模型](../../docs/PHASE3-MODEL.md)都有原始对照。先看题集摘要、运行方式和逐题断言。规则、普通工具、分步工具和结构化分步分别统计。新题在调试前封存，改动后沿用同一题集复查。
4. **再开始改代码。** 优先处理错误视频、错误日期、越权、重复写入和恢复错配。先补最小失败用例，修复后跑对应专项与全量回归。自然语言质量和推理成本单独评估。

新目录可直接克隆指定分支。

```sh
git clone --branch main https://github.com/haloerkay/Echovideo.git
cd Echovideo
```

已有工作区先检查未提交内容和远程差异。以下命令只更新远程跟踪引用，不改变工作树。

```sh
git rev-parse --show-toplevel
git status --short --branch
git remote get-url origin
git fetch origin
git log -5 --oneline --decorate
git worktree list
git rev-list --left-right --count HEAD...origin/main
git merge-base --is-ancestor 933f92c HEAD
git diff --stat ca3757d..HEAD
```

左右计数依次是本地独有提交、远程独有提交。`merge-base` 返回 0 表示本地已含本轮代码。仅在本地 `main` 干净且只落后时使用 `git merge --ff-only origin/main`。若旧目录仍在 `haloerkay/round9` 或另一工作树已检出 `main`，可直接从 `origin/main` 新建任务分支，例如 `git switch -c work/phase3-model-eval origin/main`。有本地修改或分叉时先逐项核对，不覆盖其他工作树或设备的修改。

## 进度与范围

项目目标是在保留视频社区、播放器、账号权限和原有交互的前提下，用 Python 逐步承接 Java Agent 的用户任务。Java 网站继续负责鉴权、业务数据、资源可见性与真实发布。模型产生候选动作和文本，Python 服务确定可执行范围并校验结果。用户确认发布是独立的写请求。

| 阶段 | 已交付内容 | 接手时的依据 |
| --- | --- | --- |
| 初始导入至第六轮 | 仓库独立化、助手基础接口、演示与开发启动、反馈、记忆、视频、恢复和发布幂等 | [来源与许可](../../NOTICE) · [第六轮验收](../../docs/ROUND6.md) · `4688229` |
| 第七轮及双分支整合 | 任务识别、上下文、偏好、补答、工具纠错、授权边界和恢复 | [整合记录](../../docs/ROUND7-INTEGRATION.md) · `9b74692` |
| 第八轮 | 分步工具、业务日期与回执、Redis 会话、双端对照 | [第八轮](../../docs/ROUND8.md) · `da4a3e3` |
| 第九轮 | 结构化输出、对话与偏好评测、网站媒体授权撤销和换版复验 | [第九轮](../../docs/ROUND9.md) · `a385bf5` |
| 第九轮后第一阶段 | 视频换片与冲突、否定日期、历史报告与分页、工具响应结束标记、播放点越界、冻结及续权竞态 | [已知问题修复](../../docs/PHASE1.md) · `0bdaf3f` |
| 第九轮后第二阶段 | 统一目标、时间与授权要求，整批工具预检，核对请求与证据、暂存报告和已确认结果，拆分前台执行与后台恢复 | [架构及验收](../../docs/PHASE2.md) · `10fce9a` |
| 第三阶段 | 已完成日指标、报告、草稿、权限、重连与写入恢复分项验证，联调网站和真实中间件，复测模型并对照两个 Agent 的同站日值 | [总览](../../docs/PHASE3.md) · [网站](../../docs/PHASE3-SITE.md) · [模型](../../docs/PHASE3-MODEL.md) · [任务规划](../../docs/PHASE3-PLANNING.md) · [双端对照](../../docs/PHASE3-AGENTS.md) |

**对照版本**　[来源记录](../../NOTICE)标明导入时的上游修订为 `a9fefd49560f81ecfe11364281d4678161daa8b5`，网站树此后有本地适配。复测优先固定本仓库同一提交中的两种实现。若另取外部仓库的新版本，单列仓库地址、提交号与用例差异。迁移成果只计算 Python 承接的行为，网站原有的高并发后端能力另列。[旧交接](../../docs/history/HANDOFF-10fce9a.md)保留各轮原始上下文，旧分支启动指令仅用于复现历史。

### 本次变更记录

本次从旧 `main` 一次带入第七至九轮、两轮专项整合和第三阶段前四批。以下按代码依赖顺序列出，保留原提交便于二分定位。可用 `git log --reverse --oneline 4688229..933f92c` 核对。

| 时间与提交 | 用户可观察的变化 | 继续定位时优先查 |
| --- | --- | --- |
| 12 月 24 日 `3ba45e3`、`be19ba1` | 从一句话识别目标与意图，处理动态任务规划、长对话和个人偏好，补齐交接 | [第七轮](../../docs/ROUND7.md)中的多轮对照与上下文 |
| 12 月 25 日 `9b74692` | 补答、指代、任务边界、记忆授权、历史回读、错误工具参数纠正 | [整合复验](../../docs/ROUND7-INTEGRATION.md) |
| `da4a3e3`、`a385bf5` | 分步、结构化调用，日期与证据绑定，偏好召回，反馈续权、会话与媒体撤权 | [第八轮](../../docs/ROUND8.md)与[第九轮](../../docs/ROUND9.md)的失败题 |
| `0bdaf3f` | 收紧目标和时间约束，修复报告回读、分页、工具回执与冻结续权 | 查 `git show --stat 0bdaf3f` 和 `test_phase1_*` |
| `10fce9a`、`2a27ece` | 合并请求约束与工具预检，交付前复核证据，区分前台断点与后台作业恢复，保留旧交接 | [第二阶段](../../docs/PHASE2.md)与[当时的交接](../../docs/history/HANDOFF-10fce9a.md) |
| `69c9544` | A1～A3 让单日追问和双日换片按原条件重新读取数据，避免沿用上一轮数值 | [第一批](../../docs/PHASE3.md) |
| `ca3757d` | A4～A8 让报告按原条件回读，核对草稿来源、数量与区间，修正弹幕编号冲突响应 | [第二批](../../docs/PHASE3.md#第二批验收)与[隔离写桥](../../docs/PHASE3-PUBLISH.md) |
| `933f92c` | 第三批网站闭环和本机推理，第四批技能参数、任务数量和时间修复，补充双端同站对照 | [网站](../../docs/PHASE3-SITE.md)、[模型](../../docs/PHASE3-MODEL.md)、[规划](../../docs/PHASE3-PLANNING.md)、[双端](../../docs/PHASE3-AGENTS.md) |
| 本次交接 | 根目录统一指向 `main`，复核导入树、契约、工程断言和多轮行为，记录差距及下一批验收条件 | 本文与[逐项对照](../../docs/PARITY.md) |

**最后一批的关键故障与修复。** 以下路径相对 `echoagent-python/`。如果复现失败，先对照 `ca3757d`，不要同时改变测试问题、模型和评分标准。

| 原始问题 | 改动及保留的边界 | 最短核查路径 |
| --- | --- | --- |
| 页面看起来成功，无法确定后端读了哪个视频、哪天和哪些材料 | 用两个 Chromium 上下文、临时网站、独立 SQL 及实际读桥请求交叉核对，保留 19 位相邻视频编号、零值和跨账号反例 | [浏览器脚本](../../echoagent-python/scripts/browsercheck/site.cjs)、[站点探针](../../echoagent-python/scripts/sessioncheck/site_probe.py)、[双端脚本](../../echoagent-python/scripts/sessioncheck/compare_agents.py) |
| llama.cpp 在推理前编译澄清参数失败 | `catalog.py`、`native.py`、`guided.py` 只从发给模型的副本移除 `question.maxLength`。宿主仍按 2,000 个 UTF-16 单元校验，冻结目录保持原样 | [提供商回归](../../echoagent-python/tests/test_provider_v9.py) |
| 未启用技能就猜测参考资料或重复启用 | 首次只允许计划内的 `name`，启用后按已声明资料限制 `resource` 和分页。无资料时撤下重复入口。服务端逐次校验 | [技能参数](../../echoagent-python/tests/test_phase3_skill_parameters.py) |
| “拟两条视频1002的评论草稿”实际给出三条 | `draft_plan.py` 识别数量与名词之间的视频编号，冲突先澄清。约束候选条数并复核实际输出，停在 `DRAFT` | [条数测试](../../echoagent-python/tests/test_phase3_draft_count.py) |
| “依次”列两天时正文和证据未按提及顺序返回 | `query.py` 在显式排序时按提及顺序展示，差额仍按时间先后计算。无排序指令的争议保留在旧题成绩中 | [日期顺序](../../echoagent-python/tests/test_phase3_day_order.py) |
| “大前天”被当作“前天”，却返回成功 | `windows.py` 解析完整日期词。指标、反馈与发布时间搜索共用偏移。受理日 12 月 25 日，修复前 23 日 2 条，修复后 22 日 0 条。视频发布日与指标日独立解析 | [修复前](../../docs/phase3-agents-before.json)、[修复后](../../docs/phase3-agents.json)、[发布时间](../../echoagent-python/tests/test_native_v3_dialog.py) |

## 还原度与验收依据

原版按 [NOTICE](../../NOTICE) 固定的 Tianmu 修订比较，使用仓库中留存的导入快照，未追踪外部仓库后续更新。区分保留了多少源文件、Python 和 Java 在哪些问题上行为一致，以及哪一端完成了用户的业务目标。各组分母不同，不能相加或平均。

| 口径 | 本次可核对的结果 | 怎么读 |
| --- | --- | --- |
| 原版目录文件保留 | **1,595/1,673，95.3%** | [导入记录](../../docs/STATUS.md)与 `6c9d629:EchoFrame` 对 `933f92c:EchoVideo`。相同路径、模式、对象类型和内容。69 处修改，9 个原路径消失，13 个新路径，现有 1,677 个文件。改名按旧路径消失和新增分别计数。Python 独立目录未计入 |
| 原 Java Agent 树 | 993/1,009 个文件一致，其中主程序 Java 源文件 493/495 一致 | 两个主源码差异在反馈和笔记 HTML 的品牌文字。保留原实现方便验证，不能据此衡量 Python 重写量 |
| 接口注册 | **49/49，100%** | 方法和规范化路径。[22 个业务桥接口](../../docs/echoagent-python/01-contracts.md)由网站提供，21 个工具和 8 个技能另有[冻结清单](../../echoagent-python/src/echoagent/baseline.json)。请求字段、SSE 顺序、授权、错误、恢复与性能需分别测 |
| Java 与 Python 多轮行为 | [主线复测](../../docs/main-turns.json) **30/35，85.7%**，显式补答方式 **34/35** | 8 个会话，逐轮比较终态、错误码、结束原因。5 轮差异在日指标追问、反馈换来源、历史报告及复合任务选择。[差异及复跑方法](../../docs/PARITY.md#复跑多轮对照) |
| 双端可比业务回执 | **8/11，72.7%** | 仅统计两端都有可识别回执的轮次。两轮日期不同，一轮默认窗口不同。另有任务类型相同 10/31，领域工具名相同 9/16。Python 按本方预期的 35 轮检查都通过，含预期澄清和拒绝 |
| 规则任务 | **23/26，88.5%**。保护题 **14/14** | [第四批](../../docs/PHASE3-PLANNING.md) v8、v9、phase3 分别通过 8/9、7/9、8/8。`first-scene` 与 `spoken-video` 澄清，`v9/pair` 证据顺序不同。题目已用于调试，只能评价已知样本 |
| 同一网站上的日指标 | Python **11/11**，Java 脚本模型 **2/11** | [按数据库和权限评分](../../docs/PHASE3-AGENTS.md)。Python 9 次正确交付、2 次预期拒绝。Java 其余 9 轮澄清。两端均未越权读数。推理策略不同，不能作为通用模型排名 |
| 浏览器与业务 | **17/17**，另有权限读取 **36/36** | [浏览器复验](../../docs/phase3-site-planning.json)为 13 次交付、2 次澄清、1 次拒绝和 1 项跨账号检查。使用合成媒体与隔离站点，不含线上拓扑与真实发布 |
| 真实模型工具规划 | 本机 Qwen2.5-1.5B-Instruct，新题普通工具 **0/8**，结构化分步 **1/8，12.5%** | [严格评分](../../docs/PHASE3-PLANNING.md)。仅看公共交付分别为 1/8 与 2/8。结构化组有 5 次超时。聊天客观检查 18/19 仍遗漏人称和无依据事实，需另作语义评审 |

### 对照初始迁移计划

以下按照[迁移清单](../../docs/echoagent-python/07-migration.md)复盘。每行记录已取得的证据和尚未关闭的条件，避免把里程碑编号当成验收进度。

| 原目标 | 已有证据 | 待验或待补 |
| --- | --- | --- |
| M0 冻结基线 | 导入修订、路由与工具目录可复核 | 完善每条接口的字段、权限、错误响应和版本差异表 |
| M1 纵向跑通 | Vue 登录、任务受理、SSE、单日及追问、拒绝与刷新 | 在实际开发站点配置下复查更多角色、重传和长会话 |
| M2 运行时 | 工具预检、预算、受限恢复、反馈续权与执行记录 | 中断计费、在途切换、真实提供商差异和多实例接管 |
| M3 产品核心 | 指定片段、评论与弹幕、反馈 HTML、证据和历史回读 | 同站双端报告对照，大批量召回、Milvus 与重排质量 |
| M4 其余读写 | 转写、笔记、偏好、历史和追踪已有实现及专项 | 真实音画、长视频、长对话偏好误用、追踪字段与归档差异 |
| M5 写入 | 预览、确认、冻结、并发与响应丢失后隔离重试 | 实际部署拓扑中跨服务断连、未知结果核账及版本切换。保持默认关闭 |
| M6 兼容替换 | 保留 Java 路径、离线切换检查与回退说明 | 历史会话及产物路由、在途排空、单写者隔离、灰度与回退演练尚未全部验收 |

## 证据与差距

### 当前基线

| 证据 | 实际结果 | 可以得出的结论 |
| --- | --- | --- |
| [第二阶段全量记录](../../docs/PHASE2.md#验证记录) | 80 个测试文件，互斥三组 510、583、330 项，合计 **1,423 项通过**。其中新增 78 项。Ruff、格式和依赖检查通过 | 覆盖已有自动化断言。专项重跑不能再次累加到总数 |
| 第二阶段交接复核 | 在 `10fce9a` 上用 Python 3.11.3 重跑新增的 **78 项全部通过**，`pip check`、路由、回环 HTTP/SSE 和离线切换演练通过 | 当时只重跑专项与脚本。1,423 项来自同一代码基线的第二阶段全量运行 |
| [接口对照](../../echoagent-python/scripts/inspect_routes.py) | 注册路由与固定基准 **49/49** 相符 | 检查 HTTP 方法和规范化路径，字段语义、权限、文字质量仍要分别验证 |
| [演示冒烟](../../echoagent-python/scripts/smoke.py#L39) | 昨天和前天、两日比较、缺日期与目标冲突、反馈生成与回读、指定视频片段、评论和弹幕草稿、跨账号隔离通过 | 真实回环网络和 SSE，合成业务数据。未发送发布确认，未进行浏览器点击或整站联调 |
| [第二阶段重放](../../docs/phase2-dialog-replay.json) | 16 个会话、25 轮。按每组最后一轮分类，交付 3、允许澄清 10、拒绝 1、仅满足不读取媒体约束 1、未满足 1 | 固定旧题，内存演示，无模型、无发布。观察到的行为可复验，不能用 3/16 代表整体成功率 |
| [第三阶段首批](../../docs/PHASE3.md) | 固定题交付 3 → 5 组，网站读桥 5/8 → 8/8，浏览器接网站 6/9 → 9/9 | 9 轮中有 6 次交付、2 次澄清、1 次拒绝。网站用合成账号和隔离数据，浏览器校验与读桥探针有重叠 |
| [第三阶段第二批](../../docs/PHASE3.md#第二批验收) | Python 87 个文件 **1,502/1,502**，前端 **206/206** | 下面各专项可能已计入全量。浏览器、临时 MySQL 和 Java 测试分别报告 |
| [网站助手](../../docs/PHASE3-SITE.md)与[真实中间件](../../docs/phase3-access-live.json) | 16 回合与 1 项跨账号隔离通过，另有撤权、换版等 36 次读取通过 | 同一回环网站使用密码登录、Spring MVC、Redis、MySQL、MinIO、FFmpeg、Python 和 Vue。合成数据，按帧判色，关闭发布 |
| [网站模型单题](../../docs/phase3-site-model.json)与[连续追问](../../docs/phase3-site-model-followups.json) | Qwen 1 次请求返回 200，指标只读 1 次，与 SQL 同为 4 条，另次三轮 4、2、0，逐轮刷新通过 | 三轮的模型调用数为 1、0、0。17 项矩阵禁用文本模型 |
| [工具任务](../../docs/PHASE3-MODEL.md) | CPU 结构化分步旧题正例 8/18，终态超时 8 题，另 2 题澄清。保护行为 10/10 | 合成业务，保护题由宿主拦截。完整对照包含新题、不同模式、用量及失败详情，不能用本站单题推断泛化能力 |
| [多轮对话](../../docs/PHASE3-MODEL.md#多轮对话和偏好) | 修复 llama.cpp 工具语法兼容问题，客观检查 3/19 → 18/19 | 复测有一次工具超时。模型没有按要求改用第一人称，还编造了未经提供的地点设施 |
| [第三批回归](../../docs/PHASE3.md#本批回归) | 89 个文件，Python **1,545/1,545**。Ruff、格式、冻结契约及路由 49/49 通过 | 网站脚本复用已有 Java、Vue 构建，结果与单元测试分别记录 |
| [第四批任务规划](../../docs/PHASE3-PLANNING.md) | 规则新题 6/8 → 8/8。合入后本机新题普通工具严格 0/8、结构化分步严格 1/8，19 轮对话客观检查仍为 18/19 | 三组均保留原始失败。普通和结构化的公共交付分别为 1/8 和 2/8。模型仍未按要求改写人称 |
| [双端日指标](../../docs/PHASE3-AGENTS.md) | Python 10/11 → 11/11，Java 脚本模型 2/11 → 2/11，44 次跨账号快照读取均为 404 | 两端共用同一隔离网站和数据库。Python 按规则处理。Java 其余 9 轮澄清，未读取越权视频 |
| [第四批回归](../../docs/PHASE3.md#第四批验收) | Python 93 个文件，**1,609/1,609**，浏览器 17/17，Ruff、格式、冻结契约和 49 条路由通过 | 复用现有 Java 测试类路径与普通 Vue 构建，当时没有重跑完整 Java 或 Vue 套件 |
| 本次发布前复核 `933f92c` | Windows，Python 3.11.15，pytest 9.2.0。四组互斥文件通过 441、431、359、378 项，共 **1,609/1,609**。Node 24.13.0 前端助手 **206/206**。Ruff 检查及格式 211 个文件，冻结契约与 49 条路由通过 | [离线工程断言](../../docs/main-checks.json)覆盖 24 个场景链接和 7 个工程绑定，去重后 **33/33**。本文 PowerShell 专项另跑 200 项全通过，与全量回归有重叠。未重跑完整 Java 测试、重新构建整站或重测模型，专项结论见各批原记录 |
| [历史报告](../../docs/PHASE3-REPORTS.md)与[浏览器](../../docs/PHASE3-REPORTS-BROWSER.md) | 同会话 7 个回读请求符合预期 4 → 7，另一次浏览器 5 轮符合预期 2 → 5 | 演示身份与合成材料。浏览器核对原始 HTML、标题和刷新。旧版浏览器无法精确读取 19 位数值 ID 时拒绝预览，避免串片 |
| [草稿约束](../../docs/PHASE3-DRAFTS.md) | 首批故障注入 10/19 → 19/19，补测后 22/22 | 生成、交付、恢复、预览取材与条数校验。旧草稿无新指纹。浏览器停在预览，未发送 |
| [权限矩阵](../../docs/PHASE3-ACCESS.md) | 作者、另一账号、软删除、同名换版、新旧版本注销共 36 次读取，响应均符合预期 | 真实 Spring MVC、JWT、MySQL 和 FFmpeg。会话、对象存储服务端以及视觉判断使用替身 |
| [二次续权](../../docs/PHASE3-RECOVERY.md) | 两次过期、并发订阅后仅一次快照导出、一次模型请求。取消后无新交付 | ASGI 客户端和受控模型。累计用量 45 来自模拟回执 |
| [写入恢复](../../docs/PHASE3-PUBLISH.md) | 评论、弹幕各两条，超时后进程退出再确认，均未重复计数。更换条目或次序均返回 409。写桥对同编号异内容的评论和弹幕均返回 409 | 合成身份、临时 MySQL 与实际 Java 事务。未访问现有网站或向用户发布 |

**第二阶段重放的发现**　与[第九轮首测](../../docs/round9-dialog-first.json)逐题比较，16 组分类一致。第 7、15 组的滚动窗口随受理时刻变化。第 14 组现在明确要求重新指定视频和查询日期。第 1、2、9 组的连续日期和换片追问当时走澄清。第 5 组“今天呢”没有沿用昨天的数值，也没有交付当日统计。第 16 组没有调用媒体工具，故事并未生成。具体评分规则见 [evaluate_dialog_v9.py](../../echoagent-python/scripts/evaluate_dialog_v9.py#L53)。

**第三阶段复验**　[同一题集](../../docs/phase3-dialog-after.json)第 1 和第 9 组已经交付。第 2 组没有明确动作，仍要求补充。第 5 组查询今天，维持只查询已结束自然日的口径，保留未满足标记。详见[业务取数记录](../../docs/PHASE3-BUSINESS.md)和[浏览器记录](../../docs/PHASE3-BROWSER.md)。

重放所用输入见[固定题集](../../echoagent-python/scripts/fixtures/dialog_blind_v9.json)。结果中的 `fixture_sha256` 标识题集，`source_sha256` 仅覆盖[脚本列出的五个文件](../../echoagent-python/scripts/evaluate_dialog_v9.py#L27)，未覆盖新抽出的全部模块。复验时应另存 Git 提交号。

### 第九轮历史实测

以下为相应版本当时的观测。第一、二阶段没有重跑整套真实模型或全站测试。不同表格的样本集合、运行配置和评分方式不同。

| 对照面 | 历史结果 | 下一步如何使用 |
| --- | --- | --- |
| [本机 Qwen 工具任务](../../docs/ROUND9.md#真实模型对照) | llama.cpp b10400，Qwen2.5-1.5B-Instruct Q4_K_M，CPU，合成业务。两组结构化正例 **5/18** 完成，10 次超时，3 次澄清。反例 **10/10** 符合预期 | 旧题经过开发复跑，机器同时有其他负载，部分调用未返回用量。保留超时和澄清，重新测当前代码。单独比较工具格式、参数与推理时延 |
| [双端 35 轮](../../docs/ROUND9-DIALOGUE.md) | 终态、错误码和交付方式一致 30/35。可比业务回执一致 8/11，任务类型一致 10/31，领域工具一致 9/16 | 分母取决于该项是否可比较。工具名相同不保证业务事实正确，工具名不同也可能交付同一结果 |
| [同数据快照](../../docs/round9-snapshot.json) | 视频 1001 昨天 4 条、前天 2 条，6 组 12 轮中 Python 符合预期 12/12，Java 7/12。两端各含 2 轮应当澄清的请求 | 继续使用跨日不同数值、合法零值和网站回执作为判据。[默认演示日值](../../echoagent-python/src/echoagent/business.py#L119)固定为 128，单看答案里的数字容易掩盖错日 |
| [偏好召回](../../docs/ROUND9-RECALL.md) | 当时独立 28 题中，未启用嵌入的正例命中 5/12，反例误带 0/16。另一次本机向量实验出现无须召回却发送问句与候选的情况 | 分别记录漏召回、错误偏好、额外请求及发送范围。下一批独立样本需在调参前冻结 |
| [业务桥与媒体](../../docs/ROUND9-BUSINESS.md) | 临时 MySQL、Redis、MinIO、FFmpeg 与测试站点覆盖登录、撤权、同名换版、重建后回读。使用四秒静音片与像素判色替身 | 可证明测试条件下的授权和数据链路。真实对白、画面理解、建议质量、浏览器交互和生产拓扑仍待测 |
| [持久化及写入](../../docs/ROUND9.md#工程验收) | 双端持久化 18 步中终态一致 13/18。隔离写桥验证事务回滚、并发重放、超时和撤权，未向真实账号发布 | 重新验证冻结批次和网站落库结果。独立库与演示确认无法替代真实环境的故障演练 |

**目前没有可靠的整体还原率。** 当前已有查数、视频与转写、笔记、反馈报告、历史检索、草稿、对话与记忆、追踪和恢复等主要路径。仍缺预先确定权重、固定业务数据和模型条件的完整验收集。功能边界见[逐项对照](../../docs/PARITY.md)。对外可以展示“有约束的工具调用、故障恢复和可核验交付”，应同时说明上游能力、个人改造范围、实测环境和失败样本。

## 源码路线

### 先沿一条请求阅读

以“给视频 1001 第 2 秒到第 6 秒写一条弹幕草稿”为例。页面若为 1002，先澄清。目标一致后，创作者权限、视频版本、素材范围、草稿条数和引用要分别成立。弹幕落点允许 2000 至 5999 毫秒。得到预览的运行可以是 `SUCCEEDED`，此时草稿仍为 `DRAFT`。

```mermaid
sequenceDiagram
    participant U as 浏览器
    participant S as FastAPI 与 Service
    participant L as SQL 账本
    participant G as LangGraph
    participant J as Java 业务桥
    U->>S: POST /api/agent/runs
    S->>J: business 模式核对当前身份
    S->>L: 检查幂等键、会话和策略，受理运行
    S-->>U: 202 + Location + X-Trace-ID
    U->>S: GET events，可带 Last-Event-ID
    S->>G: 解析任务并绑定视频与时间
    G->>J: 核验创作者权限和媒体来源
    opt 启用模型且具备计划
        G->>G: 检查工具批次、参数和引用
    end
    G->>G: 核对视频证据、时间和草稿内容
    G->>L: 暂存预览，保存可复核的候选答案
    G-->>S: 返回交付结果
    S->>J: 复核权限和来源版本
    S->>L: 同一事务核对预览与断点，提交证据、答案和终态
    S-->>U: SSE 结束，按编号读取草稿
    opt 用户另行确认且允许真实发布
        U->>S: POST creator-draft/confirm
        S->>L: 冻结被选中的条目和顺序
        S->>J: 提交同一批次
        S->>L: 成功后保存发布回执
    end
```

图中展示业务模式的成功路径。事件订阅与后台执行可并行。开发启动器关闭真实发布，演示模式使用合成身份与素材。故障时以已落库状态、权限和回执决定能否继续。

| 先看这五处 | 核心问题和修改边界 |
| --- | --- |
| ① [app.create](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/app.py#L71) → [Ledger.admit](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/ledger.py#L197) | 同一身份、同键同请求体复用原运行。键相同而请求体变化返回 `IDEMPOTENCY_CONFLICT`。补答需指向本会话最近一次 `NEEDS_INPUT`，还要检查 24 小时期限和页面目标。新一轮取代尚未结束的上一轮时，旧运行的 `status=CANCELLED`，`stopReason=SUPERSEDED` |
| ② [workflow.prepare](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/workflow.py#L52) → [planning.resolve](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/planning.py#L297) → [native_plan.freeze](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/native_plan.py#L39) | 记忆直达、精确复述、领域规则、补答与可规划的模型路径分开处理。模型开关开启后仍有直接执行分支。改语义时先确认重写后的请求和计划，避免仅改提示词 |
| ③ [workflow.tool](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/workflow.py#L189) → [tool_guard.admit](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/tool_guard.py#L14) | 调用前基于已有技能、任务许可、参数和当前运行证据检查整批。普通与分步模式共享限制。分步模式另有限定顺序。批次预检防止无效提案部分执行，外部请求一旦发出仍需独立处理失败 |
| ④ [interaction.execute](../../echoagent-python/src/echoagent/interaction.py#L183) → [save_preview](../../echoagent-python/src/echoagent/interaction.py#L273) → [delivery.validate_draft](../../echoagent-python/src/echoagent/delivery.py#L314) | 对照目标、指定片段、反馈来源与主题。预览先暂存，账本交付时核对本次运行和引用。只读视频权限不足以生成创作者草稿。确认发布走 [confirm 与 _publish](../../echoagent-python/src/echoagent/interaction.py#L380) |
| ⑤ [Service._deliver](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/service.py#L492) → [Ledger.deliver](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/ledger.py#L442) → [finish](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/ledger.py#L138) | 重新检查资源和历史授权、证据归属、草稿与终态。报告有私有对象时先暂存并校验，再决定可见性。检查事件序列和唯一 `DONE`，不要把 HTTP 202、工具返回或预览成功解释成最终写入成功 |

### 按问题定位

以下链接基于 `10fce9a` 的源码行号。代码移动后按函数名搜索，再更新链接。

| 遇到的现象 | 先查哪里 | 容易误判的边界 |
| --- | --- | --- |
| 查错视频、日期或比较范围 | [targets.resolve](../../echoagent-python/src/echoagent/targets.py#L52)、[query.metric_scope](../../echoagent-python/src/echoagent/query.py#L433)、[query.execute](../../echoagent-python/src/echoagent/query.py#L562) | 明确编号、页面、候选和历史回指的优先级不同。受理时刻决定相对日期，采集窗口按上海时间且不含终点。比较缺日期要澄清，授权失败不能退回旧视频 |
| 口语请求被误拒或模型换参数 | [planning._interpret](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/planning.py#L237)、[catalog.granted](../../echoagent-python/src/echoagent/catalog.py#L68)、[Session.checkpoint](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/native.py#L235)、[constraints.planned](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/constraints.py#L50) | 识别意图、冻结计划、工具可用性、模型实际提案、宿主接纳与交付是独立步骤。模型能看到工具不表示有权调用任意参数 |
| 当前播放点、转写、读屏或缓存错配 | [Playback](../../echoagent-python/src/echoagent/video/playback.py#L84)、[current_window](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/video/analysis.py#L301)、[analyze_current](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/video/analysis.py#L386)、[recheck](../../echoagent-python/src/echoagent/video/chat.py#L233) | 用户显式区间不能截短。当前游标可按已授权片长修正，普通当前片段问答允许复用较长的已观看材料并补尾段。转写身份和媒体来源版本分别核对 |
| 反馈报告原文对不上、主题缺失 | [采集范围](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/feedback/workflow.py#L109)、[快照导出](../../echoagent-python/src/echoagent/feedback/snapshot.py#L212)、[视觉取材](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/feedback/workflow.py#L315)、[历史源校验](../../echoagent-python/src/echoagent/history.py#L294) | 人们何时发评论与评论针对视频的哪一秒是两类约束。无有效反馈时允许只有回执。回读旧报告要复核原运行、原证据和产物，不重新生成或拿新快照替代 |
| 报告打不开或出现错误文件 | [delivery.validate](../../echoagent-python/src/echoagent/delivery.py#L284)、[verify_staged](../../echoagent-python/src/echoagent/objects.py#L25)、[Vault.read](../../echoagent-python/src/echoagent/objects.py#L166) | 先查当前权限和版本，再查文件头、长度、摘要、产物与证据双向引用。外部存储与 SQL 分步完成，未提交对象按回收标记清理。保留标记直到查清结果 |
| 上下文串线、记忆撤销后仍被引用 | [dialogue.project](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/dialogue.py#L270)、[chat_digest.validate](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/chat_digest.py#L34)、[memory.for_chat](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/memory.py#L636)、[memory.validate_refs](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/memory.py#L621) | 会话摘要、历史原文和跨会话偏好有不同的授权范围。摘要用于辅助理解，引用原文需要核对来源。尝试在生成和提交之间撤销授权，检查引用是否被阻断 |
| 笔记卡住或转写一直不可用 | [后台轮询](../../echoagent-python/src/echoagent/video/workers.py#L13)、[NotesWorker.run](../../echoagent-python/src/echoagent/video/notes.py#L249)、[媒体处理授权](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/video/bridge.py#L254)、[视频配置](../../echoagent-python/src/echoagent/video/README.md) | 文本模型、视觉、ASR、内容读取和后台处理授权各有条件。笔记任务与前台问答使用不同生命周期，后台任务仍与服务同进程 |
| 前端显示与后端记录不符 | [task_view](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/task_view.py#L14)、[events](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/app.py#L120)、[历史分页](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/app.py#L157)、[追踪字段](../../docs/TRACE.md) | 同时取运行快照、事件、证据和任务投影。确认当前账号、页游标、重连起点与 `runId`，再判断展示层是否有误 |

### 架构取舍

- **预算与账单分别解释。** [执行策略](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/ledger.py#L33)记录模型、业务和上下文限制。[前台模型适配器](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/model.py#L15)的上限常量为 16 次调用、64,000 的用量预算、8 轮和 30 秒模型超时。[发起调用时](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/model.py#L78)先按请求 JSON 的 UTF-8 字节数加预留输出计入预算，收到有效总用量后修正。估算值与提供商实际计费要分列，出现超时时尤其不能按零消耗统计。
- **图、业务状态机和账本各自负责一件事。** [workflow.build](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/workflow.py#L225)决定下一节点，[Service.execute](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/service.py#L424)调度前台与后台容量，[Ledger.transition](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/ledger.py#L364)检查状态并落库。等反馈时释放前台槽，后台结束再进入前台，两个交接点都要防止迟到结果覆盖取消。图恢复只支持受限的只读步骤和待校验结果。
- **两次校验回答不同问题。** [任务约束](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/constraints.py#L16)判断材料是否来自本次请求指定的视频、日期和区间，[交付校验](../../echoagent-python/src/echoagent/delivery.py#L284)判断证据、引用、角色和产物能否互相印证。正文与已保存结果还要一致。代价是额外读取、序列化和摘要比对，尤其应测大报告的事务时间。
- **单写者让恢复边界更清楚。** [Store](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/store.py#L78)为文件 SQLite 使用文件锁，为 MySQL 使用数据库命名锁并检查持锁连接。当前部署按一个写进程设计。进程内并发槽数、跨请求幂等和横向扩容是不同问题。增加 Uvicorn worker 前需要重新设计分片、任务归属和过期写入防护。
- **竞争力需要实测证据。** 优先展示同一请求经过规则、普通模型和分步模型时，如何保护权限、证据和写入，以及宕机后哪些调用可以安全继续。比单独演示聊天更能说明后端与 Agent 协作能力。尚无生产吞吐、横向扩容或真实模型全任务成功率的证据。

## 启动和复验

### 先选正确入口

命令在仓库根目录执行。根目录启动器见 [run_site.py](../../scripts/run_site.py#L52)，完整说明见 [START](../../docs/START.md)。建议 Python 3.11、Node.js 22.13+ 或 24 LTS 和 npm。首次启动需要安装项目依赖并构建，成功后才能对同一构建使用 `--skip-build`。退出用 Ctrl+C。

| 要验证的内容 | 操作 | 识别环境的办法 |
| --- | --- | --- |
| 仅检查素材和页面 | `python3 scripts/run_site.py preview` | 4173，含预录内容，不作为 Agent 验收 |
| 先验证 Vue 和 Python 的交互 | `python3 scripts/run_site.py assistant --check` 通过后运行 `python3 scripts/run_site.py assistant` | [8210/agent](http://127.0.0.1:8210/agent)。固定演示账号、合成数据、内存账本，重启清空。无需 Java 或模型 |
| 验证画面不可用后的确认 | 停止旧进程，运行 `python3 scripts/run_site.py assistant --require-visual` | 请求视频 1001 反馈报告，在原会话回复“只看评论和弹幕”或“取消”，检查是否复用原快照或停止 |
| 验证网站真实业务桥 | `python3 scripts/run_site.py dev --check` 通过后运行 `python3 scripts/run_site.py dev` | Vue 8080，网站 8101/api，Netty 9101，Python 8201。登录后再进入助手。业务桥嵌在 Java 网站 |
| 同一网站换 Java Agent 对照 | 停止上一套，另备独立 Agent 库、凭证和模型配置，先 `python3 scripts/run_site.py dev --agent java --check`，再去掉 `--check` | 复用同一组端口，切换后核对当前后端。Java 对照可能实际调用模型和写入，限隔离环境 |

**本轮环境观察**　`assistant --check` 通过。默认终端的 `dev --check` 缺下列五项变量，且 `JAVA_HOME` 未指向 JDK 17。专项脚本显式指定 JDK 17 和临时数据库，可单独复验上述业务链路。`--check` 仅检查本地条件，没有连接中间件、验证凭证或启动业务服务。

### 恢复 Python 验收环境

**Windows PowerShell**　从仓库根目录起步，已安装 `uv` 时可直接使用锁定依赖。首次运行需要可用的软件包来源，缓存齐全后可在 `uv run` 后追加 `--offline`。以下调用不需要网站和模型。脚本按退出码检查，输出文件使用新名称。

```powershell
Set-Location -LiteralPath echoagent-python
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
function Invoke-EchoVideoCheck {
    & uv run --no-project --isolated --python 3.11 --with-requirements requirements.lock @args
    if ($LASTEXITCODE -ne 0) { throw "Check failed ($LASTEXITCODE)" }
}
Invoke-EchoVideoCheck python scripts/freeze_contracts.py --check
Invoke-EchoVideoCheck python scripts/inspect_routes.py
Invoke-EchoVideoCheck python scripts/evaluate.py --output "build/checks-$([guid]::NewGuid()).json"
$cases = Get-ChildItem -LiteralPath tests -Filter 'test_phase3_*.py' -File | Select-Object -ExpandProperty FullName
Invoke-EchoVideoCheck python -m pytest -q --tb=short @cases tests/test_task_eval_phase3.py tests/test_task_summary.py tests/test_provider_v9.py
Invoke-EchoVideoCheck ruff check src tests scripts
Invoke-EchoVideoCheck ruff format --check src tests scripts
```

全量运行 `Invoke-EchoVideoCheck python -m pytest -q --tb=short`。前端已安装依赖时，在 `EchoVideo/front` 执行 `npm.cmd run test:agent`。Java 演示对照见[两端复验方法](../../docs/PARITY.md#复跑多轮对照)。涉及站点改动还需执行[浏览器联调](../../docs/PHASE3-SITE.md#复验命令)和[同站日指标](../../docs/PHASE3-AGENTS.md)，先读清临时服务、依赖版本和数据库隔离方式。

**macOS / Linux**　脚本在 `echoagent-python/` 内执行。已有本项目虚拟环境时可跳过创建和安装。不要复制另一台机器的虚拟环境。

```sh
cd echoagent-python
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
export PYTHONPATH=src
.venv/bin/python -m pip check
.venv/bin/python scripts/inspect_routes.py
.venv/bin/python scripts/smoke.py
.venv/bin/python scripts/rehearse_cutover.py
.venv/bin/python -m pytest -q --tb=short tests/test_phase2_*.py
```

当任务涉及共享路由、账本、上下文或模型协议时，再跑全量。按下列命令复放旧多轮题，原始结果保存在本次新建的临时目录，不覆盖仓库内的首测记录。运行期间避免跨上海午夜。

```sh
.venv/bin/python -m pytest -q --tb=short
.venv/bin/ruff check src tests scripts
.venv/bin/ruff format --check src tests scripts
RUN_DIR="$(mktemp -d)"
.venv/bin/python scripts/evaluate_dialog_v9.py --output "$RUN_DIR/dialog.json"
```

复验入口按风险选取。以下文件均在 [tests](../../echoagent-python/tests/) 目录。

| 改动 | 建议优先运行 |
| --- | --- |
| 日期、目标、补答 | `test_phase3_day_order.py`、`test_native_v3_dialog.py`、`test_phase2_metrics.py`、`test_phase1_windows.py`、`test_guard_planning_v7.py` |
| 第三阶段站点与双端证据 | `test_phase3_site.py`、`test_phase3_agents.py`、`test_sessioncheck_v8.py` |
| 技能范围、草稿与评测 | `test_phase3_skill_parameters.py`、`test_phase3_draft_count.py`、`test_task_eval_phase3.py`、`test_task_summary.py` |
| 工具定义、分步调用、流式协议 | `test_phase2_tools.py`、`test_native_tools.py`、`test_guided_v8.py`、`test_provider_v9.py` |
| 证据、片段、历史报告、私有对象 | `test_phase2_scope.py`、`test_phase2_delivery.py`、`test_phase1_video.py`、`test_phase1_reports.py`、`test_runtime_v2.py` |
| 前台恢复、等待授权、计量 | `test_checkpoints_v6.py`、`test_context_recovery_v7.py`、`test_waiting_v6_recovery.py`、`test_feedback_admission_v9.py`、`test_feedback_video_usage.py` |
| 摘要、偏好与授权撤销 | `test_memory_races_v7.py`、`test_digest_revocation_v7.py`、`test_memory_recall_v9.py`、`test_long_session_v9.py` |
| 写入与账号切换 | `test_business.py`、`test_interaction_v6.py`、`test_rollout.py`，另做隔离写桥验证 |

### 准备完整站点

- **配置与数据。** 服务端需要 JDK 17，检查 `JAVA_HOME`。启动器不自动读取根目录 `.env`。依照[站点配置模板](../../EchoVideo/.env.example)、[部署说明](../../EchoVideo/docs/DEPLOYMENT.md)和[启动检查](../../scripts/run_site.py#L84)向启动终端注入 `TIANMU_DB_PASSWORD`、`TIANMU_MINIO_ACCESS_KEY`、`TIANMU_MINIO_SECRET_KEY`、`JWT_SECRET_BASE64`、`BUSINESS_ACTIVE_USER_STATES`。最后一项要与测试账号有效状态一致。仓库只留变量名和模板。
- **中间件。** 在隔离 MySQL 空库导入[业务表](../../EchoVideo/deploy/site/business-schema.sql)，准备两个账号和可区分的视频、弹幕、评论。登录与业务桥使用同一个 Redis 数据库编号。检查 MinIO 桶与跨域、ES 和 IK 索引、RocketMQ、Canal 与 binlog，如需验证码另配 SMTP。启动器不创建上述服务。避免指向生产数据库、消息队列或对象桶。
- **数据隔离。** [Python 开发启动参数](../../scripts/run_site.py#L269)指定 business 模式、`echoagent-python/site-local.db`、单写进程和 `ECHO_ALLOW_PUBLISH=0`。旧文件会复用。不要用演示库、网站库或 Java Agent 库替换它。Java 对照另需 `DEEPSEEK_API_KEY`、`AGENT_JDBC_URL`、`AGENT_DB_USER`、`AGENT_DB_PASSWORD` 等，见[对照端说明](../../docs/START.md#可选原版-java-agent)。
- **媒体能力逐项检查。** [启动器环境过滤](../../scripts/run_site.py#L26)及[网站进程配置](../../scripts/run_site.py#L235)明确打开业务桥，但未透传全部 `AGENT_*` 条件。核对 [ContentReadBridgeController](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/ContentReadBridgeController.java#L9)、[ContentProcessingController](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/ContentProcessingController.java#L11)、[NotesProcessingController](../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/NotesProcessingController.java#L14) 的条件配置，分别验证内容读取、处理授权和笔记服务。需要时单独启动正确配置的测试站点，并检查服务令牌、FFmpeg、独立视觉与 ASR 配置。文本聊天可用不能证明有画面或音频证据。
- **分层缩小排查范围。** 无完整站点时，可以先做[隔离读桥](../../echoagent-python/scripts/bridgecheck/README.md)、[写桥](../../echoagent-python/scripts/writecheck/README.md)及[跨进程会话与媒体探针](../../docs/ROUND9-BUSINESS.md#如何复验)。媒体探针要同时提供 Redis、MinIO、FFmpeg。只跑探针的 pytest 不能代替执行跨进程脚本。

### 复测真实文本模型

先记录引擎、权重版本、提示模板、上下文、并行槽、硬件、温度、种子和缓存。沿用历史设置时见[第九轮模型记录](../../docs/ROUND9.md#真实模型对照)。模型文件和推理服务需要另行提供。下例假设授权的本机模型已监听 `127.0.0.1:18477`，服务端别名与命令一致。

在仓库根目录用 `python3 scripts/run_site.py assistant --local-port 18477 --model Qwen2.5-1.5B-Instruct --structured` 可联调 Vue、模型与合成业务。去掉 `--structured` 仍会使用分步模式。独立 Python 服务的三个开关[默认关闭](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/config.py#L95)。启用原生工具用 `ECHO_MODEL_FIRST=1`，分步模式另加 `ECHO_MODEL_GUIDED=1`，结构化分步再加 `ECHO_MODEL_STRUCTURED=1`。核对[开关依赖](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/config.py#L38)和模型服务对 JSON Schema、工具选择参数的支持。单模型用 `ECHO_MODEL_URL`、`ECHO_MODEL_NAME` 和 `ECHO_MODEL_TOKEN`，与 `ECHO_MODEL_CATALOG` 互斥。外部模型可能带来请求数据外发和费用，复验优先使用合成或已获授权的材料。

标准化比较在 `echoagent-python/` 目录执行，每次使用新输出文件。

```sh
export PYTHONPATH=src
RUN_DIR="$(mktemp -d)"
MODEL=Qwen2.5-1.5B-Instruct
.venv/bin/python scripts/evaluate_tasks.py --local-port 18477 --model "$MODEL" --suite v9 --guided-only --structured --output "$RUN_DIR/v9-structured.json"
.venv/bin/python scripts/evaluate_tasks.py --local-port 18477 --model "$MODEL" --suite v9 --guided-only --output "$RUN_DIR/v9-guided.json"
.venv/bin/python scripts/evaluate_tasks.py --local-port 18477 --model "$MODEL" --suite v8 --guided-only --structured --output "$RUN_DIR/v8-structured.json"
```

[评测器](../../echoagent-python/scripts/evaluate_tasks.py)默认题集为 `v8`。另可选择 `v9` 或 `phase3`，`--rules-only` 禁止指定模型，`--standard-only` 仅测普通工具。以上命令显式选题，`--guided-only` 省略普通工具组。如需普通工具对照，将该参数去掉并另取文件名。脚本先写 JSON，再依据所选单组（双组时看分步组）是否全通过设置退出码。退出码 1 时先看报告是否已经生成。逐项检查模型请求、工具、回执、交付物与用量覆盖率。不要丢弃失败样本，或只看进程退出码评价普通组。

## 第三阶段计划

**已完成四批隔离验收。** [首批](../../docs/PHASE3.md)验证单日递推、双日换片和冲突澄清。[第二批](../../docs/PHASE3.md#第二批验收)核对交叉回读、草稿、权限、续权和写入恢复，发现并修复弹幕编号冲突被误报为通用异常的问题。[第三批](../../docs/PHASE3.md#第三批验收)执行网站和模型评测。[第四批](../../docs/PHASE3.md#第四批验收)验证工具参数、草稿数量、日期与两端共用网站数据的日指标。

### 第五批执行顺序

**建议首先回答一个问题。** 相同问题与预算下，换用能力更强且已获授权的本机模型，能否让模型完成实质业务调用并用真实回执交付结果？目前普通模式旧题只收窄技能参数后，无效工具错误从 11 题降到 2 题，但缺证据从 5 题升至 14 题。继续扩大工具描述优化的投入，需要先查出真实失败环节。

1. **先冻结输入，先于任何调参。** 独立保留开发集 v8、v9、phase3，另准备不参与调试的盲测集。加入换片后省略日期、相对发布时间与统计日并存、目标冲突、双范围报告、精确数量、仅预览和跨账号拒绝。为每题预写允许的澄清、所需工具、回执字段、目标日期、输出约束及禁止副作用。保存题集摘要和代码提交。
2. **跑相同预算的对照。** 先用[现有复验命令](../../docs/PHASE3-PLANNING.md#复验)复测规则与当前小模型，再加可用候选模型。按普通、分步、结构化分组，固定模板、线程、上下文、种子、输出上限和超时，单独记录冷启动与重跑。记录实际请求、用量缺失、首段和终态耗时。候选权重未就绪时，可先完成新题、失败归类和同站探针。不要默认改用外部服务。
3. **按首次失败环节修复。** 分清技能启用、实质工具提案、宿主拒绝、业务读取、证据绑定和最终输出。先查 `bounded-report` 的 `INVALID_ANSWER` 与 `day-order` 的超时，保留已通过的 `only-number` 和宿主调度的 `just-danmaku` 作对照。每次只改一类因素，再复跑开发集。最终用保留集验证，分别交付严格成绩、公共交付、保护题和失败明细。若只减少非法调用，仍无证据交付，不能切换默认策略。
4. **补真实语义和长对话验收。** 在既有 19 轮客观检查外另标人称、时长、虚构信息、跨主题指代与偏好撤销。构造跨摘要、跨重启、换片后再回旧话题的长会话，检查原始文本、摘要和允许送模的材料。链路可用和内容质量分开评判。
5. **将网站双端对照从日指标扩展到 A4、A5。** 沿用[双端脚本](../../echoagent-python/scripts/sessioncheck/compare_agents.py)的同库设计。先在同会话交叉生成并回读评论报告和视频报告，再做区间弹幕草稿与评论数量测试。两端分别核对来源、版本、播放位置、证据与预览条数，确认零发布请求。用他人账号、删除、注销、同名换版复核隔离。保留 Java 脚本模型的澄清结果。
6. **交付后再决定切换。** 提交脱敏的逐题结果、最小回归、差异原因和测试命令，根目录更新本节。进入生产评审前，单独完成媒体质量、故障演练、历史数据和在途任务核账。模型启用和线上流量切换分别决策。

下表列出完整验收范围。分项结果保留各自的数据源和限制，不把演示、网站接口和模型替身的独立结果合算为端到端通过率。

| 优先级 | 任务 | 执行及产物 | 建议验收标准 |
| --- | --- | --- | --- |
| P0 | 网站最小闭环（已验） | 两个隔离账号、至少两条自有视频及一条他人视频，构造昨日与前日不等的日值和零值。浏览器实际登录，提交查询、追问、反馈、历史报告、视频分析和草稿，记录匿名验收表 | 登录、页面所选视频、请求体、SSE、快照、回执和展示逐项可对照。刷新后可回读。草稿停在预览。未授权场景不交付受限内容 |
| P0 | 真实模型复测（小模型已测，候选与盲测待做） | 先在同等条件复放 v8、v9，再固定全新未调试样本。分开跑规则、普通工具、分步工具与结构化分步，保存各自配置和原始结果 | 正例看范围、证据和交付物是否同时正确。反例分清应澄清、拒绝、取消和无副作用。单列超时和不支持的提供商参数，禁止让失败题从分母中消失 |
| P0 | Java 与 Python 对照（日指标已验，报告和草稿待扩展） | 先复核[历史日值快照](../../docs/ROUND9-DIALOGUE.md)与[持久化对照](../../docs/DIALOGUE_EVAL.md)，再用同一组网站数据和新问题双跑。记录每项差异的预期、依据和决策 | 用业务快照与权限规则裁决对错。区分 Python 缺陷、Java 历史行为、允许的实现差异和需求未定义。两端都错时仍记失败 |
| P1 | 故障与写入 | 运行[中断实验](../../docs/CRASHCHECK.md)、续权、撤销、文件错配、存储不可用与隔离写桥。记录中断位置、恢复路径、模型请求、网站记录及终态 | 已确认的结果不重复计费或发布。无法确认的调用有明确终止原因。取消和撤权后不产生新交付。每个终态只有一次 `DONE` |
| P1 | 成本和延迟 | 按任务类型、模型和缓存状态记录首次可见事件、首段可用答案、终态、工具数、重试、报告字节数及事务耗时。对比 `0bdaf3f` 与 `10fce9a` | 使用相同硬件、数据和并发度，预热与冷启动分开，报告样本数和分布。单独量化提交前检查点读取、正文编码与摘要计算，记录超时与用量缺报 |
| P1 | 音视频和记忆质量 | 使用已获授权并有人工标注的测试材料，覆盖无声片、字幕、多人对白、镜头跳转、来源撤换和偏好撤销。为答案标注时间点、可接受引用与禁用材料 | 拆分转写准确性、区间覆盖、事实引用、建议可执行性、偏好命中与误带。检查无关问题是否仍把材料发给外部服务 |
| P2 | 按失败分布改能力 | 先修能稳定复现的最大问题，评估复合任务拆分、长视频材料存储、检索和追踪差距。每轮保留未见样本 | 有对照结果再增加复杂度。向量服务、多实例调度、更复杂的 Agent 编排各自需要可测的收益和回退路径 |

**复合任务的产品决策仍待确认。** 例如“先查数，再只根据评论写一条弹幕草稿”，现有多目标分支可先让用户选择一项，不能把第二轮单独生成的草稿算作首轮双任务成功。本次[主线复测](../../docs/main-turns.json)再次出现[相同五轮差异](../../docs/ROUND9.md#双端不同的-5-轮)。修改前先核对 [planning._select](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/planning.py#L196)。若决定支持连续执行，需要定义每一步的目标、可继承条件、单步失败后的部分结果和取消规则。发布确认仍单独处理。

### 最小验收场景

编号 1001、1002、2001 是演示和临时数据库样例。其他环境需替换成已登记测试资源。A1 至 A8 已按[当前基线](#当前基线)中各自的条件做过隔离验证。下表保留为完整网站验收和后续回归的核对清单。

| 编号 | 输入或故障 | 核对项 |
| --- | --- | --- |
| A1 | 昨天 → 那前天呢 → 再往前一天 | 同会话、同目标、三个不同日期。每次比对业务回执和实际是否重新读取。历史回指与重新查询分开记录 |
| A2 | 昨天和前天对比 → 切到 1002 → 切到无权视频 | 前两轮的目标与日期集合准确。权限拒绝时不复用 1001 的值，不返回私有指标 |
| A3 | 页面 1001，请求 1002，或只给一天要求“分别查” | 先澄清，未执行错误目标或默认七天查询。补答需绑定 `sessionId` 和正确的 `replyToRunId` |
| A4 | 只看评论生成报告 → 生成视频内容报告 → 查看上次视频内容报告 | 区分反馈与视频两种报告。查原 `runId`、证据编号、产物编号、来源、时间和版本，历史回读不创建新报告 |
| A5 | 指定第 2～6 秒生成一条弹幕草稿 | 预览只有一条，落点属于 `[2000,6000)`。替换为 3～7 秒材料、未授权话题或另一个租户的证据时拒绝交付 |
| A6 | 报告生成后切账号、覆盖同名视频、删除、注销 | 按前置状态分别测快照、SSE、产物列表、证据、HTML 和会话消息。历史探针对他人原运行、旧版本、删除、注销观察到 404、409、403、401，保留条件和实际响应 |
| A7 | 反馈任务续权后再次过期，或取消时迟到结果仍返回 | 旧授权代次不能恢复新暂停。已保存结果核对摘要和累计调用，重复订阅不新增生成请求。取消后的草稿或报告不可变成成功交付 |
| A8 | 隔离写桥模拟网站已写入但响应丢失 | 网站条目 ID、计数与版本只变化一次。相同批次显式重试可对账，调序或换条目要冲突。未确认前不发送写请求 |

### 如何计分和复盘

- **交付率**按要求交付的正例计。分子为终态、权限、范围、证据和交付物均满足预期的任务数。预期直接交付却只返回澄清，记为未完成并保留原因。题目允许多种结局时，分开报告实际交付和有效澄清。
- **保护行为**按反例类别分别计数。检查越权读取、泄露证据、绕过确认、重复提交和撤权后继续交付。建议出现任一此类错误即暂停切换，优先复现和修复。
- **一致性**分开比较日期集合、来源、日值、分桶、主题原文引用、产物和终态。两端都返回可比证据的样本要同时报告覆盖数。两端使用不同模型时注明，不能把差异都归因于语言或框架。
- **用量**记录服务提供商实际返回用量的调用数占比，缺失记为未知。流式响应、计费调用和工具执行是不同维度。基于已报告 token 的统计不能直接当作全部成本。
- **泛化**将开发样本、历史回归题和本轮未见题分开。封存输入和评分规则后再跑。第一次跑出的失败留档，修复后在新文件记录复验，下一轮补充新题。

建议每个用例保留以下脱敏列。原始媒体、私有评论、身份令牌、完整提示词和数据库文件留在受控环境。

```text
case_id | git_sha | 环境与数据快照 | 模型及配置 | 模式 | 期望行为
实际终态 | 错误码 | 目标与时间 | 来源与证据 | 交付物 | 外部写入次数
工具与模型次数 | 用量上报覆盖 | 首段与总耗时 | 判定 | 根因 | 复验版本
```

## 故障处理

**先读状态再决定是否重试。** 记录脱敏后的 `runId`、`sessionId`、`traceId`、任务阶段、最后事件序号和幂等键关联。保留原库、对象目录和配置快照。检查时间是否跨过截止点、是否为同一账号和同一执行策略。

| 现场 | 判定与恢复动作 | 依据 |
| --- | --- | --- |
| 创建响应丢失，任务仍为 `QUEUED` | 已知编号时用 `GET /api/agent/runs/{id}` 读取快照，该操作不会唤醒任务。业务服务重启后，尚未过期且带键的排队请求需用原身份、原 `Idempotency-Key` 和原请求体重投 `POST /api/agent/runs`。无键排队请求会以 `AUTH_CONTEXT_EXPIRED` 停止，先对账再决定是否新建 | [受理](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/ledger.py#L197) · [重启与重连](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/service.py#L185) |
| `RUNNING` 时崩溃 | 检查 `graphHash`、任务归属、截止时间和策略。只恢复已保存的查数或历史读取、交付决定。业务模式需要重新认证，等待身份的可恢复任务可经[事件订阅](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/app.py#L120)或匹配的幂等重投唤醒。续订携带 `Last-Event-ID`。无有效断点按 `RUNNER_LOST` 或 `INVALID_CHECKPOINT` 排查 | [检查点投影](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/checkpoints.py#L50) · [候选结果核对](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/checkpoints.py#L75) |
| `WAITING_OPERATION` 中提示 `WAITING_AUTH` | 使用同一身份续权，经 `POST /api/agent/runs/{runId}/analysis/resume` 恢复。核 `authGeneration`、作业、快照、凭据和权限。旧请求迟到时不得解开新一轮等待 | [续权入口](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/service.py#L310) · [恢复条件](../../echoagent-python/src/echoagent/feedback/recovery.py#L103) |
| `OPERATION_RESULT_UNKNOWN` 或已产生模型费用 | 核对调用预留、回执、已确认作业和累计用量。`pending_delivery` 已有结果时按原摘要和计量续接。只有预留而无法确认外部结果时停止自动重放，保留现场 | [不确定状态](../../echoagent-python/src/echoagent/feedback/recovery.py#L8) · [恢复交付](../../echoagent-python/src/echoagent/feedback/recovery.py#L138) · [提交复核](../../echoagent-python/src/echoagent/feedback/stores.py#L167) |
| `INVALID_EVIDENCE`、`INVALID_ARTIFACT` 或 `INVALID_DRAFT` | 沿原始请求、计划、工具回执、检查点和暂存对象查第一个不一致点。检查视频版本、主题、草稿条目、正文和引用。保持拒绝交付，不为绕过校验修改摘要 | [交付校验](../../echoagent-python/src/echoagent/delivery.py#L284) · [故障注入测试](../../echoagent-python/tests/test_phase2_scope.py) |
| 发布响应丢失，草稿仍为 `PUBLISHING` | 冻结后的条目、内容和顺序必须一致。按网站条目编号对账。首次明确拒绝和结果未知后的再次拒绝含义不同，后者不能证明第一次没写入。恢复只接受用户显式确认的原批次 | [发布恢复](../../docs/PUBLISH.md) · [写桥调用](../../echoagent-python/src/echoagent/business.py#L299) |
| `EXECUTION_POLICY_CHANGED`、锁冲突或私有存储配置不匹配 | 对照原版本、数据库、模型修订、对象目录和写者进程。排空旧任务后升级。禁止直接改历史版本字段、抢锁或删除未确认的账本 | [策略恢复](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/service.py#L128) · [单写者](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/echoagent-python/src/echoagent/store.py#L87) |

### 发布与回退边界

本次将代码和文档发布到远程 `main`，没有部署生产环境、迁移历史用户数据或切换流量。本仓库的 [rehearse_cutover.py](../../echoagent-python/scripts/rehearse_cutover.py) 仅验证离线门槛。实际切换需另行确认环境和授权，按[分流及回退指南](../../docs/ROLLOUT.md)核对单账号写者、冻结代次、待定请求、来源资源清单和历史路由。网关冻结只约束经过该入口的请求，不能自动停止后台作业及绕过网关的直连。回退前同样需要先停止新增写入、核账并排空。

## 交接清单

下一位执行者完成一批工作后，按以下顺序交接。

- [ ] 记录实际分支、代码提交、运行策略、依赖与环境。先检查是否有来自其他设备的新提交。
- [ ] 标明哪些证据来自当前实测、哪些沿用历史、哪些仍为设计或推断。记录保留的失败及其复验步骤。
- [ ] 持久化脱敏验收表、复现命令、用例版本和必要的原始结果。明确是否接入真实模型、网站、浏览器、媒体与写入。
- [ ] 新增用例覆盖修复前故障和正常路径，记录专项、全量、静态检查和接口对照结果。未执行项说明具体前置条件。
- [ ] 检查差异与工作树，排除密钥、虚拟环境、模型权重、数据库、浏览器会话和本机私有路径。提交后核对远程分支提交号。
- [ ] 在本文顶部更新代码基线与下一项具体工作，保留本轮的证据链接。不要仅凭时间推进或成功启动修改验收结论。

**当前接续点**　从[第五批执行顺序](#第五批执行顺序)第一步开始，先冻结样本、业务预期和生成预算。不要直接启用强制调用，隔离实验中 18 个旧题正例有 11 次超时。普通双日比较的证据顺序仍有差异，先明确产品期望再调整。
