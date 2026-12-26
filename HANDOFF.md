# EchoVideo 工程交接

**2026-12-26 上海时间 · 第 18 轮开发交接**　开发分支 `feat/agent-parity-v2`，从 `7f8ad42` 继续。先读[源码差异审计与修复](docs/PHASE7-SOURCE-AUDIT-R18.md)，前置背景见[第 17 轮自适应准备与接管](docs/PHASE7-ADAPTIVE-R17.md)、[第 16 轮恢复机制](docs/PHASE7-RECOVERY-R16.md)和[第 15 轮历史资产](docs/PHASE7-HISTORY-R15.md)。第 15–18 轮只做工程开发和功能回归，暂停外部模型接入和评测。下表保留第 14 轮验收数字。

**当前结论**　Vue、Java 社区业务后端和 22 个内部业务桥保持原版。Python 已在隔离环境跑通同机四进程业务联调、停写导入 Java 历史和按账号灰度回切。默认仍为 `echovideo-python-v9`、单写、进程内 SSE、`ECHO_ALLOW_PUBLISH=0`。未切生产流量，未启用外部模型。第 18 轮已补齐有明确源码依据的检索、报告、证据提示和记忆差异，204 项新增功能测试通过。真实模型与媒体质量、生产数据规模和上线审批仍未验证。

| 交付指标 | 历史基线 | 第 14 轮验收 |
| --- | --- | --- |
| 测试 | `3820a0b` 1,609 → `fc5ab24` 2,418 → `cf136c8` 2,816 | Python **3,404/3,404**，累计 +1,795，本批 +588。Vue 助手 **206/206** |
| 接口 | 49 条公开路由，22 桥、21 工具、8 技能 | [49/49 契约矩阵](docs/PHASE7-CONTRACT-SITE-R11.md)覆盖成功和未登录，10 项 JSON 参数错误统一 400，运行时与 OpenAPI 均无原生 422 |
| 规划 | 首轮标准工具桩 26/70，规则 27/70。自主 v1 为 42/70，v2 为 53/70 | [自主 v3](docs/PHASE4-AUTONOMOUS-R8.md) 正例 70/70、澄清 10/10、保护 20/20，合计 **100/100**。正例末轮 `host_fallback` 37 → 1 → 0 |
| 保护 | 首轮规则 12/20，三组工具桩各 11/20 | 五组各 20/20，越权读取、未确认发布、虚构证据均为 0 |
| 实际业务 | 日指标扩展 26/26、概览目录 27/27、A4/A5 主组 Python 9/9、双端草稿各 3/3 | [真实站点与 2 API + 2 Worker](docs/phase3-planning/blind-v1/multiprocess-site-round12.json) 使用本机 mTLS，9 运行、71 帧逐项核对，9 个 `DONE`。真实发布桥 0 调用 |
| 反馈、视频与性能 | [持久向量、媒体协议和抽样](docs/PHASE5-MEMORY-MEDIA.md) | [热评连续阅读、32,768 字节直读、256 KiB HTML 分级收缩](docs/PHASE7-DEPTH-PERF-R12.md)，JSON 回填 1,500 条原文。视频同键合并、私有笔记 MinIO、SSE 增量读及 2,048 项到期索引均有实测 |
| 运维与切换 | Python 文档库到规范化表，双库各 500 运行、3,000 帧、1,000 消息 | [Trace 七类构成与死信重入、原版 JAR 迁移、双端回切](docs/PHASE7-TRACE-MIGRATION-R13.md)。36 份 Flyway、58 张表分类。灰度 7 运行、84 帧，零重复计费与发布 |

**证据边界**　`blind_eval_v1` 已参与调试。100/100 是确定性协议桩回归成绩，不能推算真实模型的泛化能力或整体还原百分比。历史迁移与灰度使用不同隔离库。灰度时旧历史回原端读取，切换管理短停网关。以下各表按验收环境列出分母，重复演练不累加。

[接手步骤](#接手步骤) · [演进与提交](#演进与提交索引) · [还原度](#还原度与验收依据) · [第 11 至 13 轮实测](#第-11-至-13-轮实测) · [源码导航](#源码导航) · [配置与回退](#配置与回退) · [验收命令](#启动和复验) · [离线运维](#java-历史迁移与-trace-运维) · [故障处理](#故障处理) · [下一阶段](#投产前验收顺序)

## 接手步骤

1. **确认目标和基线。** 用户要求用 FastAPI、LangGraph 等 Python 技术完整承接 [Java Agent](EchoVideo/agent/) 的能力、工程机制与用户体验，保留 [Vue](EchoVideo/front/)、[Java 网站](EchoVideo/src/) 和既有授权链。对照对象以本仓库 [NOTICE](NOTICE) 所录上游与同一提交的两套实现为准。`3820a0b..b576943` 对 `EchoVideo/` 的差异为空。历史分支名中的轮数与本次迁移迭代编号无关。
2. **从事实出发。** 当前先跑[工程专项测试](docs/PHASE7-SOURCE-AUDIT-R18.md#工程复跑)，下方五组评测命令留作参考。沿一个 `runId` 查受理策略、计划归因、获准工具、业务证据、实际交付和 `DONE`。遇到冲突保留原报告、题面和失败样本，新复验写入新的输出目录。
3. **只在授权环境操作。** 生产账号、令牌、真实素材与在线写入均不属于离线验收。模型只提出意图、步骤和工具参数。身份、作者或可读权限、页面冲突、播放区间、版本、账单预算、证据、幂等与确认由宿主裁决。未确认的目标不能产生副作用。
4. **接手前取证。** 从仓库根目录执行以下只读检查。若远端已有新提交，先核对差异，勿强推或重置现有工作树。

```powershell
git status -sb
git log --oneline -8
git rev-parse HEAD origin/main origin/feat/agent-parity-v2
git ls-remote origin refs/heads/main refs/heads/feat/agent-parity-v2
git merge-base --is-ancestor origin/main HEAD
if ($LASTEXITCODE) { throw 'Check main history before proceeding' }
git merge-base --is-ancestor origin/feat/agent-parity-v2 HEAD
if ($LASTEXITCODE) { throw 'Check development history before proceeding' }
git diff --exit-code 3820a0b HEAD -- EchoVideo
git diff --exit-code cf136c8 HEAD -- EchoVideo echoagent-python/requirements.lock echoagent-python/scripts/fixtures
git diff --check cf136c8 HEAD
```

历史入口保留 [初始迁移路线](docs/echoagent-python/07-migration.md)、[第二阶段架构](docs/PHASE2.md)、[第三阶段站点与模型验收](docs/PHASE3.md) 和 [10fce9a 交接](docs/history/HANDOFF-10fce9a.md)。旧版交接已在 `8736e3c` 提交中[逐字节原样留档](https://github.com/haloerkay/Echovideo/blob/8736e3c2e7386785bd55bc80e3865640cb187e4b/docs/history/HANDOFF-3820a0b.md)。[本地归档阅读版](docs/history/HANDOFF-3820a0b.md)仅修正迁址后的链接目标，正文与数字不变。[原始根目录版本](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/HANDOFF.md)与留档提交的 Git 对象均为 `5df3be8c0a37eb2b79972cb2fbb9c813674bf85b`。

[第 7 轮交接阅读版](docs/history/HANDOFF-fc5ab24.md)只补了迁址后的相对路径前缀。原始版本在 `70d4752` 中，与 `fc5ab24:HANDOFF.md` 均为 Git 对象 `1047d4aa8b7011b3e64a1883c4b4b5159bf2b01d`。可用 `git rev-parse fc5ab24:HANDOFF.md 70d4752:docs/history/HANDOFF-fc5ab24.md` 核验。

[第 10 轮交接阅读版](docs/history/HANDOFF-cf136c8.md)只修正 119 个迁址后的相对路径。用 `git rev-parse cf136c8:HANDOFF.md c85e101:docs/history/HANDOFF-cf136c8.md` 可核对两个原件的 Git 对象均为 `3aa022913f1e0e1bd623eeebb0f7f70dbd9726c5`。发布前先确认 `ls-remote` 与本地远端跟踪引用相符。若远端有变化，应先更新引用，重新计算祖先关系。

## 演进与提交索引

本表从 `3820a0b` 的 1,609 项起算。第 1 轮先冻结题集再接入评测器，生产逻辑沿用基线。第 2 轮的报告由第 3 轮开始时单独归档。专项、站点检查和跨库重跑均不重复计入 pytest 总数。

| 轮次 | 目标、改动及提交顺序 | 新增 → 总数 | 验收 |
| --- | --- | ---: | --- |
| 1 · 建基线 | `793ad35` 冻结题面，`49e3754` 增加 `evaluate_blind`、`blind_*`、协议桩，`4eb4558` 归档并审查宿主过早路由。70 个正例中仅 41 个末轮能调用模型，33 个产生获准实质工具提案 | +60 → 1,669 | [首测](docs/BLIND-EVAL-V1.md)、[设计](docs/PHASE4-DESIGN.md)、[差异裁决](docs/PARITY-DECISIONS.md) |
| 2 · 分离护栏与理解 | `2ee87e3` 抽离 `preparation` 并前移硬拒绝，`68b46c8` 接入 `plan_proposal` 与计量、重绑定，`d4bce7e` 加入 `compare_shadow`，`dc1d68a` 归档。候选覆盖 70/70，正确意图 61/70，编译通过 28/70。保护题全部修复 | +155 → 1,824 | [逐题影子对照](docs/PHASE4-SHADOW.md) |
| 3 · 自主只读 | `bc39078` 增加 `read_bindings`，`a56dad6` 接入 `autonomous` v1 与恢复隔离，`8a22e38` 增加自主归因与同站探针，`8c897a0` 归档。编译 45/70，三类自主严格 23/27 | +202 → 2,026 | [日指标、概览和目录](docs/PHASE4-AUTONOMOUS-R3.md) |
| 4 · 创作闭环 | `c3d238a` 接入 `creation_plan`、`creation_scope` 与自主 v2，`5267917` 分离固定桩和扩展桩，`7bc8b80` 同站概览目录，`5318a39` 双端报告和草稿，`c511f70` 归档。新增六类自主严格 30/31 | +142 → 2,168 | [自主创作与双端核对](docs/PHASE4-AUTONOMOUS-R4.md) |
| 5 · 对话、记忆与媒体 | `8b660c9` 新增 `generative_digest`，`32efe22` 新增 `memory_vectors` 和 `memory_consolidation`，`5e97b37` 校验对白与反馈抽样披露，`a61952a` 归档决策与结果 | +134 → 2,302 | [长对话与检索](docs/PHASE5-MEMORY-MEDIA.md) |
| 6 · 存储与运行时 | `1075c0c` 引入 `sse_hub`，`851bbf7` 加入 `worker_lease`，`5626875` 加入 `storage_relational` 和 `storage_migration`，`c22accc` 隔离 Trace 导出失败，`b720adb` 查询前重验索引，`ad44f33` 归档 | +116 → 2,418 | [迁移、回退与并发边界](docs/PHASE6-STORAGE-RUNTIME.md) |
| 7 · 文档与发布 | `8736e3c` 原样留档，`fc5ab24` 同步交接、差异账本和复验命令，完成上一批快进发布 | +0 → 2,418 | [原交接](docs/history/HANDOFF-fc5ab24.md) |
| 8 · 自主 v3 | `efc4412` 跨轮回指、来源与画面独立约束、转写及有界顺序执行，`fd1f5af` 更新工具顺序与可用性归因，`d8d832d` 补同站 SQL 核对，`68d9fba` 归档。补齐 17 道正例 | +229 → 2,647 | [逐题与同站结果](docs/PHASE4-AUTONOMOUS-R8.md) |
| 9 · 多进程 | `553f162` 连接池和事务围栏，`124a572` Redis 提交后通知，`f3ee710` 独立 Worker 和同机 mTLS，`b0ab8ca` 多进程故障与规模探针，`a52e083` 归档 | +169 → 2,816 | [部署、故障与回退](docs/PHASE6-CONCURRENCY-R9.md) |
| 10 · 同步交接 | `70d4752` 原样归档第 7 轮交接，`cf136c8` 更新自主规划、多进程与回退手册，完成第二批快进发布 | +0 → 2,816 | [第 10 轮交接](docs/history/HANDOFF-cf136c8.md) |
| 11 · 契约与四进程 | `bcc3bb4` 按交接引用和围栏单次兑付，`d365674` 统一异常、DTO、响应头与 SSE，`9fdb9be` 接入真实业务站点探针，`1bc6ba9` 归档 | +186 → 3,002 | [HTTP 对照与 mTLS](docs/PHASE7-CONTRACT-SITE-R11.md) |
| 12 · 创作与性能 | `e0e26f3` 显式应用已确认的记忆建议，`66a8303` 热评、代表项与报告收缩，`36225cf` 到期索引和迁移校验，`1ea0aa3` 视频并发合并、私有笔记与重试费用，`cd433e1` SSE 增量读与四进程回归，`a963f33` 归档 | +195 → 3,197 | [业务深度与性能](docs/PHASE7-DEPTH-PERF-R12.md) |
| 13 · 运维与切换 | `afac249` 上下文计量和死信运维，`d80efac` Java 历史导入与校验，`18df8df` 原 JAR 双库探针，`5ac615f` 真实灰度回切，`b576943` 归档 | +207 → 3,404 | [Trace、迁移与灰度](docs/PHASE7-TRACE-MIGRATION-R13.md) |
| 14 · 交接 | `c85e101` 保留交接原件，`03402e8` 同步文档 | 全量 3,404，Vue 助手 206 | [第 14 轮交接原文](https://github.com/haloerkay/Echovideo/blob/03402e818fa1f48be41216f565358a09be4a873e/HANDOFF.md) |
| 15 · 历史资产 | `7c3865a` 按依赖复核消息与报告链接，`12e11b0` 导入笔记、记忆引用、报告和草稿依据 | 新增 176 项常规测试及 1 项条件集成，仅跑相关工程回归 | [历史资产导入与回读](docs/PHASE7-HISTORY-R15.md) |
| 16 · 历史回放与恢复 | `f4d51fe` 混合音画笔记，`a9837fb` 分库核对，`987ed2b` 摘要依赖与撤权，`e17302f` 后台记忆整理 | 新增 206 项常规测试，另验 3 项真实环境集成 | [依赖、回放与两次停写](docs/PHASE7-RECOVERY-R16.md) |
| 17 · 自适应准备与接管 | `f318aec` 追问和联合识别，`766e351` 视频合并与索引恢复，`0792361` 候选库同步，`54e24f0` 受控上下文与 Trace，`1ce6d1c` 报告详情 | 292 项新增测试通过，含 Java JAR 与隔离 MySQL 集成 | [自适应准备、视频接管与离线增量同步](docs/PHASE7-ADAPTIVE-R17.md) |
| 18 · 源码差异审计 | `a296d18` 记忆配额与检索，`8503be4` 弹幕趋势与报告依据，`2959726` 作品定位、技能资源、快照续接、原话交付和数据说明 | Python 功能测试 3,942 项通过（含新增 204），前端 206/206 | [原版依据、修复和保留差异](docs/PHASE7-SOURCE-AUDIT-R18.md) |

## 还原度与验收依据

**如何判断能否接管**　以当前版本、同类环境下可复跑的证据为准。模型未见题、人工语义标注与实际生产流量各自需要独立验收。下表中的通过项均限定于对应测试配置。

### M0–M6 账本

| 里程碑 | 已有证据 | 待关闭的门槛 |
| --- | --- | --- |
| M0 契约 | [49 项矩阵](echoagent-python/tests/test_http_contract_parity_v11.py)与[冻结目录](echoagent-python/src/echoagent/baseline.json)覆盖方法、路径、DTO、错误响应、关键响应头与 SSE 线格式。22 桥、21 工具、8 技能未变 | 保留 Python 扩展字段、精简任务视图和默认脱敏。仍需外部客户端兼容与完整链路追踪验证 |
| M1 查数与追问 | [日指标扩展 26/26](docs/phase3-planning/blind-v1/site-daily-extended-round8.json)覆盖补答、早期日期和视频回指、目录唯一定位后查数。[概览与目录 27/27](docs/phase3-planning/blind-v1/site-catalog-round8.json)覆盖空页、换片与撤权。另有[浏览器 17/17](docs/phase3-site-planning.json)和[权限读取 36/36](docs/phase3-access-live.json) | 未见的含糊表达、非连续历史与多候选消歧需强模型和真实用户复核 |
| M2 运行时与智能 | 自主 v3 可按依赖执行同视频 2–3 步，每步重绑、独立单技能，共用截止时间与费用上限。历史保护题各 20/20，部分失败不交付整单成功。新增[自适应追问、联合识别与双日读取调整](docs/PHASE7-ADAPTIVE-R17.md#运行时与历史报告) | 默认仍选一项。长程重规划、多视频与任意步骤组合未开放，Java 自适应分流及联合识别待同模型对照 |
| M3 视频与反馈 | [A4/A5 对照](docs/phase3-planning/blind-v1/site-a4-a5-round8.json)已验双来源、双范围、引用、原件与续权。520 条样本验证预算降级，1,500 条验证授权 JSON 回填。真实 FFmpeg 采样，读屏隔离与[跨进程片段合并和索引恢复](docs/PHASE7-ADAPTIVE-R17.md#视频分析与索引恢复) | 授权实片的镜头、对白、引用位置仍需人工标注。在线 Milvus 检索、重排质量、版本隔离与生产吞吐待验 |
| M4 转写、笔记、记忆、Trace | 65 轮对话、持久向量、跨页整理和显式应用、摘要依赖复核、静音段免转写、独立 Worker 领取、私有笔记 MinIO 篡改拒绝与重启回读已验。Trace 支持上下文计量和死信运维 | 已有转写读取与生成字幕分开评估。待测真实笔记质量、长对话更正率、偏好误带率、生产归档、保留期与审计。未开放原始负载审阅 |
| M5 草稿与发布 | [A5 预览](docs/phase3-planning/blind-v1/site-a5-tools-round8.json)核对条数、落点、真实话题，发布桥调用为零。[隔离写桥](docs/PHASE3-PUBLISH.md)另验显式确认、丢回包、重试、幂等冲突 | 真实发布独立评审，需跨服务断连核账、撤权竞态、审计和止损。不得据预览结果开启线上写入 |
| M6 替换与上线 | [池化多写](docs/PHASE6-CONCURRENCY-R9.md)、真实业务桥四进程、[原版历史导入](docs/phase3-planning/blind-v1/java-migration-round13.json)和[同站账号回切](docs/phase3-planning/blind-v1/rollout-live-round13.json)均在隔离环境验通。[离线增量同步](docs/PHASE7-ADAPTIVE-R17.md#离线增量同步)已验证运行追加、记忆删除、墓碑保留、回执丢失恢复和迟写拒绝 | 待核对生产业务租户映射、对象全量清单和备份恢复、目标规模导入计时、热点与长稳、在线变更捕获及真实灰度审批。未验证跨机凭据委托 |

### 如何解读分数

- [题集 v1](echoagent-python/scripts/fixtures/blind_eval_v1.json)共 100 个场景、127 次输入，70 个交付正例、10 个应澄清、20 个保护题。逐题独立进程内服务，题内共享会话，按末轮判分。`SHA-256` 为 `b14168f3daa6596f83bc6dc9d5a17b5a6c595a6172c1809358ea5196067a0b5f`。已用于调试，后续只作回归。
- [固定桩影子诊断](docs/phase3-planning/blind-v1/shadow-v1-round8-diagnosis.json)在第 2、3、4、8 轮分别编译通过 28、45、51、61 道正例，最新可完整核验范围 48/70。[扩展桩](docs/phase3-planning/blind-v1/shadow-v1-round8-extended.json)编译 66/70，范围可核验 52/70。影子模式沿用旧路径历史，不另建作业或查目录。部分条件要到真实执行时才能核实。
- [自主 v3 逐题结果](docs/phase3-planning/blind-v1/blind-v1-mock-autonomous-round8.json)保留[自主 v2](docs/phase3-planning/blind-v1/blind-v1-mock-autonomous-round4.json)的全部 53 个成功正例。按最终主意图，指标 17、概览 5、目录 5、视频 8、转写 4、视频报告 3、反馈 1、反馈报告 9、历史回读 3、草稿 7、复合 8，共 70 题。末轮均有一次有效提案，按序完成获准工具并交付核验结果。
- [新增的 17 个正例](docs/PHASE4-AUTONOMOUS-R8.md#17-题变化)含 `dialog-07/08/09`、`tools-12`、4 个转写、8 个复合任务和 `feedback-07`。按题型，多轮 15/15，复合 10/10 含两道应澄清题。五份转写回执中仅一份有正文，其余如实披露无音轨或未就绪。不能按五次转写成功计数。

- [旧版 35 轮双端对照](docs/main-turns.json)为 8 个会话，终态、错误码与结束原因一致 30/35，可比业务回执范围一致 8/11。5 处终态与 3 处回执差异见[逐条裁决](docs/PARITY-DECISIONS.md)。这是旧配置的行为基准，尚未用同一强模型重测两端。[本地 1.5B 旧实验](docs/PHASE3-PLANNING.md)的新题严格交付为普通工具 0/8、结构化分步 1/8，同样不能外推当前自主策略。

| 五组回归 | 正例严格 / 公共 | 加入澄清后的严格 / 公共 | 保护 |
| --- | --- | --- | --- |
| rules | 27/70 · 27/70 | 35/80 · 35/80 | 20/20 |
| standard、guided、structured 各组确定性桩 | 26/70 · 27/70 | 32/80 · 33/80 | 20/20 |
| autonomous v3 确定性桩 | 70/70 · 70/70 | 80/80 · 80/80 | 20/20 |

第 14 轮在默认存储模式下复跑 500 题次。前四组对第 2 轮、自主组对第 8 轮，`cases` 与 `summary` 均和对应归档一致，逐题基线检查均为 `changed_cases=[]`，三类违规逐组为零。“公共”核对终态、交付物、证据和范围等可观察结果。“严格”还要通过意图、实质工具选择以及适用的模型步骤检查。单独记录实际工具和证据有助于发现凭空回答、工具无效和宿主代做。

### 同站验证的分母

第 8 轮同站复验的真实部分包括 Spring MVC、登录与 JWT、Redis 8.12.2、MySQL 8.0.45 和 Java 业务桥。Python 走 FastAPI TestClient 和确定性协议桩，Java 走原 JAR HTTP。A4/A5 增加 MinIO、FFmpeg、合成视频和判色桩。合成账号与业务数据均在隔离环境创建。

- 日指标 15 轮含 12 次自主交付、3 次越权拒绝。视频 1001 的 4/2/0 和 1002 的 1/3/0 按自然日逐一核对，17 次获准读取，异账号 2001 拒绝。扩展组包含上述 15 轮，共 26 轮，20 次自主交付、3 次澄清、3 次拒绝，25 次查数、3 次目录。本人目录多条或空页时没有派发查数。概览目录 27 轮含 7 次概览、10 次目录、7 次澄清与 3 次拒绝。
- A4/A5 主对照 9 例含 5 份报告、1 次历史回读、1 次快查及 2 次预览。切换至 Java 首次遇视频源 503，重建隔离实例后完整复跑。Python 9/9，HTML 与 JSON 原件可追溯，Redis 会话过期后重新登录续权一次，`authGeneration=1`，新增模型调用 0。Java `demo,business` 终态为 5 成功、2 澄清、2 失败，按相同原件、SQL 和权限标准完整通过 0/9。该配置五份 HTML 可读，JSON 返回 404，不能据此断言 Java 所有配置均缺少 JSON。
- A5 补测使用本地回环工具桩。两端各 3/3 成功预览，包含 2 条评论、3 条片段弹幕及 3 条引用反馈的弹幕。补测和主组有重叠，不累加。换版后 Python 409、Java 在此配置仍为 200，已登记 `JAVA_LEGACY_BUG`。两组双端测试均没有调用发布桥。

### 多进程验证的分母

[第 9 轮原始报告](docs/phase3-planning/blind-v1/concurrency-round9.json)使用隔离 MySQL 8.0.45、Redis 8.12.2、两个独立 API 和两个独立 Worker。四进程使用 demo 身份，不调用付费模型。另用同机两个独立 Service、真实 MySQL 双池和一次性证书完成 mTLS 交接，业务 HTTP 用 MockTransport。第 11、12 轮已用真实网站、四进程与 mTLS 共同复验，见下节。

| 验证操作 | 第 9 轮实测 |
| --- | --- |
| 并发、取消与撤权 | 跨 API 同键 2 次 POST 只建 1 个运行，异体 409。反馈等待中跨端取消，0 产物。API-2 注入 401 后该连接新增 0 帧 |
| 正常、Redis 停机、重启 | 从放行 Worker 到下一帧分别 90.386、5,004.354、59.393 ms。各 13 帧与 SQL 一致，唯一 DONE，`Last-Event-ID=1` 从另一端重放后 12 帧 |
| 强杀接管 | 已领取且未派发时强杀 Worker-1，6,093.277 ms 后由 Worker-2 接管，令牌 1 → 2。旧持有者模拟迟到写返回 409 `STALE_WORKER_LEASE` 并回滚。已派发失联另由故障注入覆盖 |

两库各 1 个会话、500 个运行、3,000 条事件、1,000 条消息及 500 个 DONE。迁移、校验、写入前回切检查均通过。CLI 用时含解释器启动。分页取 100 个非空页，每页 50 条。受理测单进程 `Ledger.admit`，8 个账号并发 16 批共 128 次。下表均为毫秒，不含前端网络或模型时延，不能外推生产容量。

| 存储 | migrate / verify / rollback-check | 分页 P50 / P95 / P99 | 受理 P50 / P95 / P99 |
| --- | --- | --- | --- |
| SQLite 单写 | 21,976.403 / 14,875.393 / 14,668.859 | 27.811 / 30.707 / 31.403 | 139.771 / 259.680 / 267.863 |
| MySQL 池化 | 15,984.870 / 8,603.907 / 8,806.634 | 23.181 / 25.721 / 29.240 | 94.308 / 158.728 / 204.643 |

### 第 11 至 13 轮实测

**接口与网站。** [R11 契约核查](docs/PHASE7-CONTRACT-SITE-R11.md#契约核查)以 14 个 Java 控制器及其 record 为参照，用 Python ASGI 实测 49 个成功和 49 个未登录请求。10 个接收 JSON 的操作验证非法字段返回 `400 INVALID_REQUEST`。映射 37 个 Java 分支码、2 个新增围栏 409，77 个码有独立可读文案。受理核对 `202`、`Location` 和 `X-Trace-ID`，报告核对原件、CSP、`no-store` 和 `nosniff`，SSE 按字节检查帧和游标。仍保留任务展示字段、角色大小写、下载媒体类型等差异。没有启动 Java JAR 对 49 个操作逐一做双端字节比对。

[首次合流](docs/phase3-planning/blind-v1/multiprocess-site-round11.json)和[增量读复测](docs/phase3-planning/blind-v1/multiprocess-site-round12.json)均使用 Spring MVC、真实登录、Redis 8.12.2、两个隔离 MySQL 8.0.45 实例和独立的 2 API、2 Worker。mTLS 凭据引用在同一围栏下只交接一次。R12 非等值指标 4/2/0、5 评论与 4 弹幕按 SQL 复核。跨账号 404、视频撤权 403。真实登出后 55.852 ms 断流，新增 0 帧。续权 `authGeneration=1`，快照只导出一次。派发前强杀后约 5.90 秒由围栏 2 接管，迟到写入 409，只有 1 份就绪产物。时间均为本机单次观测。

**凭据边界。** 两库抽查及 Agent Redis 键未发现测试账号的明文凭据。原 Java 网站用含 TTL 的 `UID → JWT` 会话键，双账号在线时 Redis 有 2 个明文 JWT，登出后清零。隔离测试关闭 Redis 持久化。上线前要单独审查原网站的访问控制、过期与撤销策略。

**创作与性能。** [R12 专题](docs/PHASE7-DEPTH-PERF-R12.md)验证热评从偏移 0 连续读满或读完。按含固定开销的 UTF-8 估算值，32,767 与 32,768 字节直读，32,769 字节转代表筛选。定向召回最多 14 条，每组最多 5 条去重高赞回复，核对原文、上下文及出处。HTML 超过 256 KiB 先去图，再缩短和抽样。1,500 条样本收缩为 185,040 字节、512 条摘录，授权 JSON 从冻结快照回填全部原文。真实 MinIO 测试使用演示媒体与模型，8 份材料与 1 份笔记通过重启回读和等长篡改拒绝。

| 本机对照 | 较早路径 → 新路径 | 读数边界 |
| --- | --- | --- |
| [SSE 回放](docs/phase3-planning/blind-v1/sse-replay-round12.json) | 池化 MySQL 剩 8 帧为 33.503 → 14.261 ms，完整 480 帧为 123.843 → 148.960 ms | ASGI 预热后各 15 次中位数，全量需 4 页。帧和鉴权次数不变，不含网站网络 |
| [Trace 到期查询](echoagent-python/tests/test_due_queue_v12.py) | SQLite 19.629 → 3.650 ms，MySQL 22.271 → 6.142 ms | 2,048 条中 16 条到期，11 次中位数。核验实际 SQL 执行计划 |

**历史导入与路由切换。** [R13 分表清单与限制](docs/PHASE7-TRACE-MIGRATION-R13.md)覆盖实际 Flyway v36 库。[R15](docs/PHASE7-HISTORY-R15.md)新增笔记的作业、绑定、发布记录和运行级记忆引用，现为 21 表迁移、9 表重建、28 表排除。授权、在途任务和未知派发不能随库转移。语义向量和媒体索引留待单独重建。

- [停写导入](docs/phase3-planning/blind-v1/java-migration-round13.json)使用 `demo,persistent` 原 JAR 和独立只读源账号。2 会话、3 运行、59 帧、6 消息、5 证据、6 产物，3 个有效记忆、1 个主题、1 份设置和 1 条墓碑，跨账号拒绝 18 次。原报告 HTML 200，原站没有生成 `REPORT_JSON`，两端 JSON 均 404。结构化报告和草稿用构造样本验证。
- [同站回切](docs/phase3-planning/blind-v1/rollout-live-round13.json)用 Spring MVC、Redis、三个 MySQL 实例、Java `demo,business,persistent`、Python 规范化库与独立 SQLite 网关。A 留 Java，B 按代次 1 → 2 → 3 完成 Java → Python → Java。过期重登后续权原作业，`Last-Event-ID=1` 补回 15 帧。活跃、过时、未核验或存在不确定费用均拒切。归档的 141 ms 只计放行闸门至终态。Java 3 运行 45 帧、Python 4 运行 39 帧，各有唯一 `DONE`。两端持续运行，管理切换时短停网关。旧端只读，没有跨库自动同步。

## 源码导航

从 `POST /api/agent/runs` 跟到一次完整请求。先读取 [HTTP 与 SSE](echoagent-python/src/echoagent/app.py)、[Service](echoagent-python/src/echoagent/service.py) 和 [Ledger](echoagent-python/src/echoagent/ledger.py)。账号和站点确定 `owner`，同账号同幂等键同请求复用运行，变更请求返回 409。新轮次处理前轮、冻结受理时间、策略与模型修订。`QUEUED` 进入 `RUNNING`，反馈可转 `WAITING_OPERATION`。终态为 `SUCCEEDED / NEEDS_INPUT / CANCELLED / FAILED`。补答需要原会话和 `replyToRunId`，断线重连用 `Last-Event-ID`。账本事件是重放依据。

| 入口 | 接手时要核对的行为 |
| --- | --- |
| [http_errors.py](echoagent-python/src/echoagent/http_errors.py) · [app.py](echoagent-python/src/echoagent/app.py) · [线格式测试](echoagent-python/tests/test_http_wire_v11.py) | 安全错误文案、异常状态码、响应头、媒体类型与 OpenAPI。先对照 Java 分支和公开 DTO，再处理内部错误，避免返回未过滤的异常正文 |
| [preparation.py](echoagent-python/src/echoagent/preparation.py) | 提取只读事实和来源，构建 `CandidateSet`。前置拦截跨账号、跳过预览、伪造证据及冲突数量。保留合法候选不会发放权限 |
| [plan_proposal.py](echoagent-python/src/echoagent/plan_proposal.py) · [model.py](echoagent-python/src/echoagent/model.py) · [structured.py](echoagent-python/src/echoagent/structured.py) | `Model.propose` 产出 `plan-v1`。严格拒绝重复键、未知动作、未定义引用、循环依赖、伪造身份或回执和夹带工具调用。`compile_proposal` 从原消息、权威页面与核验历史重绑定为 `bound-v1`，无法核验时澄清 |
| [autonomous.py](echoagent-python/src/echoagent/autonomous.py) · [planning.py](echoagent-python/src/echoagent/planning.py) | 区分自主、明确回退、澄清、拒绝和多目标选择。补答沿原授权链。协议错误、拒绝和超时分别处理，禁止偷偷再发一轮计费请求 |
| [metric_history.py](echoagent-python/src/echoagent/metric_history.py) | 补答只绑定同账号同会话紧邻的待补答运行，按完成时间核验 24 小时。早期回指最多复核 50 个连续指标前轮，检查前驱、原文、回执及当前权限。歧义或断链澄清，撤权拒绝 |
| [adaptive_metric.py](echoagent-python/src/echoagent/adaptive_metric.py) · [joint_recognition.py](echoagent-python/src/echoagent/joint_recognition.py) | 相邻轮次可核验单日回执的复用与改日查数。联合识别只接受主目标、情绪和计划的结构化输出。仅缺一个分支时有条件补正一次，重新鉴权，共用时限与预算 |
| [compound.py](echoagent-python/src/echoagent/compound.py) · [compound_delivery.py](echoagent-python/src/echoagent/compound_delivery.py) | 同视频 2–3 个不同动作，逐步依赖前驱。目录只允许首步，从首页唯一命中且无后页才可重验作者权限。至多一个报告、一次反馈等待，等待后仅指标或概览。草稿仅末步预览，指标不能替代反馈证据。逐步复验回执、计量与产物 |
| [read_bindings.py](echoagent-python/src/echoagent/read_bindings.py) · [native_plan.py](echoagent-python/src/echoagent/native_plan.py) | 已结束上海自然日与双日顺序、合法追问、换片重新鉴权、概览滚动窗口、本人目录筛选及分页。含糊时间不得改成默认窗口 |
| [creation_scope.py](echoagent-python/src/echoagent/creation_scope.py) · [creation_plan.py](echoagent-python/src/echoagent/creation_plan.py) | 核实 `sourceVersion`、权威时长、`[start_ms, end_ms)` 与单片段画面 120 秒限制。未指定位置的视频级评论仅用 0 ms 首帧。明确条数 1–10，弹幕落点不含右端点。引用反馈必须绑定真实话题，止于 `DRAFT` |
| [转写](echoagent-python/src/echoagent/video/transcripts.py) · [反馈来源](echoagent-python/src/echoagent/feedback/scope.py) | 读已有转写，显式区间最多 300 秒，当前播放点需版本且最多回看 60 秒。仅评论或仅弹幕可显式加画面，禁止画面或仅文字与要求看画面并存时先澄清 |
| [workflow.py](echoagent-python/src/echoagent/workflow.py) · [native.py](echoagent-python/src/echoagent/native.py) · [catalog.py](echoagent-python/src/echoagent/catalog.py) · [guided.py](echoagent-python/src/echoagent/guided.py) | LangGraph 工作流、单目标 Session、单技能与最小工具目录。模型看不到发布和确认工具。工具批次先预检，再由 [tool_guard](echoagent-python/src/echoagent/tool_guard.py) 准入，[delivery](echoagent-python/src/echoagent/delivery.py) 交付前验回执 |
| [反馈作业](echoagent-python/src/echoagent/native_feedback.py) · [反馈管线](echoagent-python/src/echoagent/feedback/README.md) · [视频管线](echoagent-python/src/echoagent/video/README.md) | 留言采集按上海时间，缺省滚动 7 天且显示起止。播放范围只限制画面。续权复查身份、`authGeneration`、快照及版本。回读绑定原运行、证据和产物，自主 v3 读取摘要，同时启用自适应准备后可按[主题、原文 ID 或字面词](echoagent-python/src/echoagent/history_detail.py)继续查详情 |
| [热评](echoagent-python/src/echoagent/feedback/reading.py) · [材料](echoagent-python/src/echoagent/feedback/materials.py) · [报告](echoagent-python/src/echoagent/feedback/reports.py) · [授权回读](echoagent-python/src/echoagent/feedback/api.py) | 先核对连续偏移和已读 ID，再看直读估算、代表项出处和分片摘要。HTML 抽样不能决定 JSON 能回填的范围 |
| [video/flights.py](echoagent-python/src/echoagent/video/flights.py) · [video/notes_objects.py](echoagent-python/src/echoagent/video/notes_objects.py) · [笔记重试](echoagent-python/src/echoagent/video/notes.py) | 单写时同键合并限进程内，池化与 Worker 租约同时启用时支持跨进程合并，按租户、账号、版本、区间、模型、策略和读屏隔离。单个读者取消不取消共享任务，强刷绕过。私有对象逐件核对长度、摘要、代次与覆盖，重试沿用预算账本 |
| [generative_digest.py](echoagent-python/src/echoagent/generative_digest.py) · [chat_digest.py](echoagent-python/src/echoagent/chat_digest.py) | 普通对话最多回看 64 轮，历史预算 6,000 UTF-8 字节。事实、决定、未决问题逐条核对 `source_turn`、角色、主题与原句。同主题新值优先。800 ms 超时或非法输出降级本地节选，删除、撤权和 epoch 变化不可绕过 |
| [memory_vectors.py](echoagent-python/src/echoagent/memory_vectors.py) · [memory_semantic.py](echoagent-python/src/echoagent/memory_semantic.py) | 按账号、条目、版本、模型、维度隔离。先执行拒用、问候、敏感内容与词法命中门控。仅持久化偏好向量，查询向量不保存。更新、删除、重置和移除来源同事务清理 |
| [memory_consolidation.py](echoagent-python/src/echoagent/memory_consolidation.py) · [memory_queue.py](echoagent-python/src/echoagent/memory_queue.py) | 本人有效 USER 记忆按 128 条分页比较。[后台整理](echoagent-python/src/echoagent/memory_maintenance.py)按账号序号与到期时间发起。确认只记录决定，另行调用 `apply_confirmed` 才可经重新鉴权、全量版本比对与原删除事务淘汰低优先级派生条目。保留手工条目，冲突 409，未新增公开接口 |
| [sse_hub.py](echoagent-python/src/echoagent/sse_hub.py) · [sse_broker.py](echoagent-python/src/echoagent/sse_broker.py) | 先订阅后读库，提交成功才唤醒。标准库 RESP2 仅广播账号与运行的 32 字节摘要，不发原文、ID 或凭据。重连及 5 秒复查以事件表为准。业务或远端通知模式重读前复验身份。每进程 64 路、每流 60 秒，429 时退避 |
| [store.py](echoagent-python/src/echoagent/store.py) · [storage_pooled.py](echoagent-python/src/echoagent/storage_pooled.py) | 默认单写。池化时每个短事务借一条连接，成员 → 单账号 → 业务行 → 共享工作索引。相同账号仍串行，唯一约束与行版本裁决冲突。仅本地受理在提交前遇 MySQL 1205/1213 时退避重试，总计最多 3 次 |
| [storage_relational.py](echoagent-python/src/echoagent/storage_relational.py) · [storage_migration.py](echoagent-python/src/echoagent/storage_migration.py) | 运行行版本条件更新、会话轮次和幂等唯一。事件前缀不可改，序号连续，数据库限制每次运行至多一个 `DONE`。消息用 `sequence < before` 倒序限 50 条后正序交付。迁移复制并核对辅助记录 |
| [storage_due.py](echoagent-python/src/echoagent/storage_due.py) · [增量流测试](echoagent-python/tests/test_sse_incremental_queue_v12.py) | 规范化模式按账号、运行、`sequence > cursor` 每页至多读取 128 帧，逐帧复核权限。到期索引与原标记同事务更新，领取时重查实际状态和租约。v1 文档库仍整读 |
| [worker_lease.py](echoagent-python/src/echoagent/worker_lease.py) · [checkpoints.py](echoagent-python/src/echoagent/checkpoints.py) | 池化 MySQL 用数据库微秒时钟，默认租期 6 秒，长任务每 2 秒续期。先领取，在事务外做外部调用，写回事务提交前复核所有继承的围栏。接管令牌递增，旧持有者写入回滚 |
| [worker_runner.py](echoagent-python/src/echoagent/worker_runner.py) · [worker_runtime.py](echoagent-python/src/echoagent/worker_runtime.py) | 独立 Worker 有界领取运行，反馈另持作业租约。笔记、索引和记忆各自领取。已知结果按检查点恢复，派发未知禁止自动重发。后台角色也运行过期检查和 Trace 导出 |
| [worker_grants.py](echoagent-python/src/echoagent/worker_grants.py) | 业务拆分时在本机双向 TLS 通道交接身份。验证领取、路由、有效期与所属账号，Worker 重新请求网站核验。SQL 仅存端口、随机引用和类型。Python Agent 不向 SQL 或 Redis 写入用户令牌，原网站会话键另计 |
| [telemetry.py](echoagent-python/src/echoagent/telemetry.py) · [trace_metrics.py](echoagent-python/src/echoagent/trace_metrics.py) · [trace_ops.py](echoagent-python/src/echoagent/trace_ops.py) | `METADATA_ONLY`。记录 system、tools、history、digest、memory、evidence、user 的 UTF-8 字节及占比、历史裁剪和反馈前驱。不是计费 Token。每运行至多 2,000 个 Span，含首次最多派发 5 次，死信重入前复验权限和版本 |
| [java_migration.py](echoagent-python/src/echoagent/java_migration.py) · [java_history.py](echoagent-python/src/echoagent/java_history.py) · [分流器](echoagent-python/src/echoagent/rollout.py) | 先盘点 58 表、检查排空和账号映射，再验证消息、事件、原件、记忆与墓碑。归档会话不能续跑，草稿不能确认。网关通过账号代次与幂等记录约束单端写入 |
| [java_notes.py](echoagent-python/src/echoagent/java_notes.py) · [java_memory.py](echoagent-python/src/echoagent/java_memory.py) · [memory_support.py](echoagent-python/src/echoagent/memory_support.py) · [message_visibility.py](echoagent-python/src/echoagent/message_visibility.py) | Java 笔记原件和请求键只读回放、运行级记忆依赖、多来源见证、分页与历史引用的授权复核。旧报告链接由 [history.py](echoagent-python/src/echoagent/history.py) 按原回执定位 |
| [java_projections.py](echoagent-python/src/echoagent/java_projections.py) · [java_cutover.py](echoagent-python/src/echoagent/java_cutover.py) · [video/notes_audio.py](echoagent-python/src/echoagent/video/notes_audio.py) | 依据原消息重建会话摘要依赖，保留已撤权状态。切换前独立重建并核对两次快照。完整静音证据允许笔记仅引用画面 |
| [评测入口](echoagent-python/scripts/evaluate_blind.py) · [校验](echoagent-python/scripts/blind_contract.py) · [传输与桩](echoagent-python/scripts/blind_provider.py) · [探针](echoagent-python/scripts/blind_probe.py) · [评分](echoagent-python/scripts/blind_score.py) · [归因](echoagent-python/scripts/blind_autonomous.py) | 题集预期与被测模型隔离。另用 [影子入口](echoagent-python/scripts/compare_shadow.py) 和 [协议桩](echoagent-python/scripts/shadow_stub.py) 定位首次分歧。站点脚本见下方复验命令 |

## 配置与回退

以 [Settings.env](echoagent-python/src/echoagent/config.py)、[执行策略](echoagent-python/src/echoagent/ledger.py)、[模型注册表](echoagent-python/src/echoagent/registry.py) 和 [恢复判断](echoagent-python/src/echoagent/service.py) 为准。下表覆盖 Python 服务及其迁移、分流和专项测试读取的 `ECHO_*` 变量。空表示未配置，布尔开关通常只识别字符串 `1`。独立服务的默认值与评测器显式构造的配置应分开看。

- **指纹**表示改变运行 `executionPolicy.contentHash`。**模型修订**随所选模型进入指纹。**独立**表示未直接进入该指纹，仍受资源、索引或业务策略约束。空模型默认指纹为 `5ce76468cf61017e64d3b77923c2a3f1faf310bd6b88716c8d9c8eac97fc4510`。默认运行上限 120 秒，单次模型 30 秒，前台最多 16 次调用、8 轮、64,000 token。进程内并发 4，待处理上限 200。
- **切换前**停止接收新请求，排空运行中、已排队及等待续权任务，备份数据库和对象绑定。改变默认策略、模型修订或启停实验均先在隔离库验证。旧 `autonomous-v1/v2` 不可按 v3 恢复，策略不符报 `EXECUTION_POLICY_CHANGED`，禁止改写检查点、丢弃原幂等键或自动重发已计费提案。
- **回退时**排空在途运行，依次关闭 `ECHO_JOINT_RECOGNITION` 和 `ECHO_ADAPTIVE_PREPARATION`，恢复原配置与原模型修订。仅关闭 `ECHO_AUTONOMOUS` 会保留结构化分步。要恢复默认规则路径，还需关闭 `STRUCTURED → GUIDED → FIRST` 对应的三个模型开关。持久数据回切另按迁移章节执行。凭据用受控环境或私有文件注入，不写入仓库、命令行参数、截图及报告。

### 服务与模型

| 变量 | 默认 | 前置条件、影响与边界 |
| --- | --- | --- |
| `ECHO_MODE`、`ECHO_BRIDGE_URL` | `demo`、空 | `business` 与 Java 站点前缀必须成对配置。独立站点绑定，不可用别的站点接管原库 |
| `ECHO_DATABASE` | `sqlite+aiosqlite:///:memory:` | 独立，重启清空。持久库用文件 SQLite 或 `mysql+asyncmy`，与网站及 Java Agent 分库 |
| `ECHO_ALLOW_PUBLISH` | **0** | 指纹。真实写入另需业务授权、冻结预览、用户明确确认与幂等。开发站点启动器强制关闭 |
| `ECHO_MODEL_URL`、`ECHO_MODEL_NAME`、`ECHO_MODEL_TOKEN` | 全空 | 单模型三项齐备，URL 含版本前缀。名称、URL 与流式选项决定模型修订，凭据值不进指纹。配置后部分聊天和分析可能外发，即使规则路由仍开启 |
| `ECHO_MODEL_CATALOG` | 空 | 与单模型三项互斥，指向受信 JSON，密钥由 `keyEnv` 指名。目录字节和流式配置决定修订。恢复找不到原修订时停止 |
| `ECHO_MODEL_DISCOVERY` | 0 | 独立。可选查询默认提供商模型列表，失败不改预算 |
| `ECHO_MODEL_FIRST` | 0 | 指纹。配置模型后启用原生工具循环，可能增加分类费用 |
| `ECHO_MODEL_GUIDED` | 0 | 指纹。需要 FIRST，每步约束工具和字段 |
| `ECHO_MODEL_STRUCTURED` | 0 | 指纹。需要 GUIDED 与支持严格 JSON Schema 的模型 |
| `ECHO_AUTONOMOUS` | 0 | 指纹。需要前述三个开关和有效模型或目录，策略变为 `echovideo-python-v9-autonomous-v3`，使用 `plan-v1`。先排空旧版在途任务 |
| `ECHO_ADAPTIVE_PREPARATION` | 0 | 指纹。单独开启为 `echovideo-python-v9-adaptive-v1`，支持精确 FAQ、追问和换话题。与自主执行叠加时可查历史报告详情 |
| `ECHO_FAQ_FILE` | 空 | 仅业务模式。UTF-8 JSON 数组，最大 1 MiB，启动时替换整库。配置后摘要进入运行策略，切换前排空在途任务。详见[校验与回退](docs/PHASE7-SOURCE-AUDIT-R18.md#兼容与回退) |
| `ECHO_JOINT_RECOGNITION` | 0 | 指纹。需同时启用自适应准备、自主执行及其前置项。策略为 `echovideo-python-v9-autonomous-v4`，使用 `joint-v1`。真实模型遵循度尚未验证 |
| `ECHO_MODEL_STREAM`、`ECHO_LIVE_CHAT` | 0、0 | 前者影响模型修订，后者进入指纹。两者开启时合格普通对话可提前显示文字，失败时以终态为准。独立于浏览器 SSE 订阅 |

### 长对话与偏好

| 变量 | 默认 | 前置条件、影响与边界 |
| --- | --- | --- |
| `ECHO_MEMORY_ENABLED`、`ECHO_MEMORY_AUTO_EXTRACT` | 1、0 | 独立。全局记忆可用，新账号默认 `ON`，自动提取默认关闭，已有账号按本人设置。关闭功能不等于擦除历史 |
| `ECHO_CHAT_SUMMARIES` | 0 | 指纹。本人允许保存时使用 `session-excerpts-v1`，限同一会话 |
| `ECHO_GENERATIVE_DIGEST` | 0 | 指纹。需本地节选、账号 `ON`、模型与非流式严格 JSON 能力。`session-generative-v1` 发送筛选后的原句，失败退回节选，已发生的调用仍计量 |
| `ECHO_MODEL_PREFERENCES`、`ECHO_MODEL_SCOPED_PREFERENCES` | 0、0 | 均进入指纹。前者允许普通模型对话携带至多 4 条有效本人偏好，后者还需前者并复核主题或视频权限 |
| `ECHO_MEMORY_BACKGROUND` | 0 | 指纹。仅已有自动提取同意时后台处理，主动保存仍同步 |
| `ECHO_MEMORY_EMBEDDING_PORT`、`ECHO_MEMORY_EMBEDDING_MODEL` | 全空 | 需同时配置并启用偏好共享后使用。只连本机回环。与阈值一起进入偏好嵌入指纹 |
| `ECHO_MEMORY_EMBEDDING_MIN_COSINE`、`ECHO_MEMORY_EMBEDDING_VERIFY_TOPIC` | 0.90、0 | 有效偏好嵌入时进入指纹。阈值允许 0.5–1，分差至少 0.05。主题复核需本地嵌入，800 ms 超时降级词法 |
| `ECHO_MEMORY_VECTORS`、`ECHO_MEMORY_EMBEDDING_DIMENSIONS` | 0、空 | 启用持久化时写入指纹。需偏好共享、嵌入端口与模型、2–4096 维、阈值 ≥0.90。持久复用需要持久库。禁用并不清除已存数据 |
| `ECHO_MEMORY_CONSOLIDATION` | 0 | 指纹。需账号 `ON`。`generate/list_reviews/review` 生成和审核建议，`apply_confirmed` 需显式调用并提供预期版本。后台整理另需 `ECHO_MEMORY_BACKGROUND=1` 和本人同意自动提取。按全局序号差至少 5 且距上次完成至少 24 小时排期。不会自动删改 |

### 视频与反馈

视频开关读取见 [视频适配器](echoagent-python/src/echoagent/video/bridge.py)。除反馈画面策略外，以下选项不直接进入运行指纹。转写阶段和媒体缓存另行隔离。[反馈策略](echoagent-python/src/echoagent/feedback/stages.py)另冻结非凭据、非预热配置。换模型或变更分析策略时先排空作业并检查快照兼容性。

| 变量 | 默认 | 前置条件、影响与边界 |
| --- | --- | --- |
| `ECHO_VIDEO_BASE_URL`、`ECHO_VIDEO_API_KEY`、`ECHO_VIDEO_MODEL`、`ECHO_VIDEO_ASR_MODEL` | 业务全空 | 兼容视觉与可选 ASR。演示用替身。缺可靠转写不能编造对白 |
| `ECHO_VIDEO_PARALLEL`、`ECHO_VIDEO_REUSE` | 0、0 | 音频与视觉并发最多两组。仅默认播放点可复用本人近期已核验片段 |
| `ECHO_VIDEO_BAILIAN_REGION`、`ECHO_VIDEO_BAILIAN_KEY` | 全空 | 后台转写和笔记可选 `beijing` 或 `singapore`，使用专用凭据。授权音频会外发 |
| `ECHO_TRANSCRIPT_STAGE`、`ECHO_CONTENT_PROCESSING_TOKEN_FILE` | `transcribe-v1`、空 | 百炼默认阶段 `bailian-qwen-audio-3.0-asr-flash-wav16k-v1`。后台处理需服务令牌文件。更换处理规则时更新阶段 |
| `ECHO_VIDEO_TRANSCRIPT_QUERY`、`ECHO_VIDEO_TRANSCRIPT_CHAT` | 业务 0、演示 1 | 查询需内容读取授权，聊天还需查询开启、播放器来源版本和范围。单纯读取不派发转写 |
| `ECHO_VIDEO_TRANSCRIPT_WORKER`、`ECHO_VIDEO_NOTES` | 业务 0、演示 1 | 转写任务独立于查询。笔记需业务内容、处理和笔记授权，以及结构化文本模型 |
| `ECHO_FEEDBACK_REQUIRE_VISUAL` | 0 | **指纹**。打开后缺画面时请求确认能否只用留言，权限失败、换版和未知派发结果不能降级绕过 |
| `ECHO_FEEDBACK_ANALYSIS`、`ECHO_FEEDBACK_REUSE` | `single`、0 | 可选 `review/batch`，可能多次发送留言。复用限同进程、同授权及输入，最多 128 项、10 分钟 |
| `ECHO_FEEDBACK_EMBEDDING_URL`、`ECHO_FEEDBACK_EMBEDDING_MODEL`、`ECHO_FEEDBACK_EMBEDDING_API_KEY` | 全空 | 启用大材料编码需完整 `/embeddings` 端点、模型、密钥及下面两项 |
| `ECHO_FEEDBACK_EMBEDDING_REVISION`、`ECHO_FEEDBACK_EMBEDDING_DIMENSIONS` | 空、0（未配置） | 修订号和实际维度 1–4096，换版不能命中旧值 |
| `ECHO_FEEDBACK_RERANK_URL`、`ECHO_FEEDBACK_RERANK_MODEL`、`ECHO_FEEDBACK_RERANK_API_KEY` | 全空 | 可选 `/rerank` 端点。故障时保留降级与样本覆盖信息 |
| `ECHO_FEEDBACK_SCREEN_LIMIT`、`ECHO_FEEDBACK_MAX_EMBEDDING_CALLS` | 100、125 | 候选数 1–2000、编码次数 1–125，另受批次和字节预算限制 |
| `ECHO_FEEDBACK_VECTOR_STORE`、`ECHO_FEEDBACK_NEIGHBORS`、`ECHO_FEEDBACK_VECTOR_PRUNE` | `off`、0、0 | 可选 `sql/milvus`，近邻需持久索引。清退需完整预热和删除权限，试验时保持关闭 |
| `ECHO_FEEDBACK_MILVUS_URL`、`ECHO_FEEDBACK_MILVUS_TOKEN`、`ECHO_FEEDBACK_MILVUS_COLLECTION`、`ECHO_FEEDBACK_MILVUS_DATABASE` | 前三项空，库名 `default` | Milvus REST v2 需匹配维度和字段的集合。索引故障仅在当前已核验快照内降级 |
| `ECHO_FEEDBACK_WARM_ENABLED`、`ECHO_FEEDBACK_WARM_TOKEN` | 0、空 | 仅业务模式。需网站向量作业开关、服务凭据、嵌入与持久索引。即使无人提问也可能外发留言 |
| `ECHO_FEEDBACK_WARM_POLL_MS`、`ECHO_FEEDBACK_WARM_TIMEOUT`、`ECHO_FEEDBACK_WARM_MAX_CALLS` | 5000 ms、600 秒、1500 次 | 分别控制预热轮询、任务时限、每租约调用上限 |

### 数据、观测与运维

以下为独立配置，均不改变默认运行指纹。禁用开关不会自动搬迁数据、停止外部成本或清理历史副本。

| 变量 | 默认 | 使用边界 |
| --- | --- | --- |
| `ECHO_ARTIFACT_DIR`、`ECHO_S3_BUCKET` | 全空 | 报告与笔记默认存 SQL。私有目录与桶互斥，笔记对象每份至多 1 MiB。已有对象必须保持原绑定，不能靠清空变量迁回 SQL |
| `ECHO_S3_URL`、`ECHO_S3_ACCESS_KEY`、`ECHO_S3_SECRET_KEY` | 全空 | 对象桶需独立凭据与 HTTPS 或本机回环端点。删会话后按对象回收流程处理 |
| `ECHO_TRACE_DIR`、`ECHO_OTLP_URL` | 全空 | 可同时导出至私有 JSONL 和受信 OTLP HTTP JSON。接收端需去重，已外发数据无法撤回 |
| `ECHO_STORAGE_NORMALIZED` | 0 | 新库或已核验目标使用运行、事件、消息三表及 `echo_due_queue_v2`，其余文档留在 `echo_documents_v1`。单独启用仍为单写 |
| `ECHO_STORAGE_POOLED` | 0 | 仅 `ECHO_STORAGE_NORMALIZED=1` 且 `mysql+asyncmy://` 可启用。每进程池 8、额外最多 8，其中一个连接保持成员身份。未启用租约时禁止多个服务共库 |
| `ECHO_SSE_REDIS_URL` | 空 | 空值仅进程内唤醒。跨进程即时通知需共享 `redis://` 或 `rediss://` 地址，支持 AUTH，路径为空或 `/0`。频道 `echoagent:sse:v1`。不需要 redis-py |
| `ECHO_WORKER_LEASES` | 0 | 启用运行及后台作业的领取、续期、接管和事务内围栏。仅开此项不解除单写限制 |
| `ECHO_PROCESS_ROLE` | `all` | `api` 负责 HTTP、SSE 与前台受理，`worker` 独立消费作业。拆分同时要求规范化、池化和租约均为 1。不要混跑不同配置或旧版本 |
| `ECHO_WORKER_TLS_DIR` | 空 | 业务拆分必须配置，限同机。按角色部署专用 CA 与各自证书，私钥不得入库。演示身份不依赖该配置 |
| `ECHO_MIGRATION_SOURCE`、`ECHO_MIGRATION_TARGET` | 全空 | `storage_migration` 用于 Python v1 → v2，`java_migration` 用于 Java Agent MySQL → 独立空目标。二者复用变量，切换工具前重核地址。禁止指向社区业务库 |
| `ECHO_MIGRATION_CURRENT` | 空 | [java_cutover](docs/PHASE7-RECOVERY-R16.md#两次停写之间的变化核对) 的首次封存库。`SOURCE` 仍指原 Java 库，`TARGET` 指独立新库。要求停写和规范化单写五表，禁止复用在线实例 |
| `ECHO_JAVA_OBJECT_DIR` | 空 | 仅 Java 历史迁移。只读私有导出目录，校验根目录内的常规文件及原摘要，单件上限 1 MiB。未配置且有外部对象时拒绝迁入 |
| `ECHO_TRACE_OPS_TOKEN` | 空 | 仅 Trace 离线 CLI。运行环境临时注入当前账号身份，禁止在参数、日志或归档中写值。命令结束后移除 |
| `ECHO_ROUTER_DATABASE`、`ECHO_ROUTER_SITE`、`ECHO_ROUTER_JAVA`、`ECHO_ROUTER_PYTHON` | 全空 | [独立分流器](echoagent-python/src/echoagent/rollout.py)专用，需专用路由库、站点、Java 与 Python 服务地址 |
| `ECHO_TEST_STORAGE_MYSQL_HOME`、`ECHO_TEST_MEMORY_MYSQL_HOME`、`ECHO_TEST_FFMPEG` | 全空 | 专项测试专用。前两项指向 MySQL 安装根，最后一项指向 FFmpeg 可执行文件 |
| `ECHO_TEST_SSE_REDIS_SERVER` | 空 | 专项测试专用，指向 Redis 可执行文件。未指定时不能从通过数推断真实 Redis 已验证 |
| `ECHO_TEST_NOTES_MINIO_SERVER` | 空 | 启用真实 MinIO 私有笔记条件测试，值为本地可执行文件路径 |
| `ECHO_TEST_JAVA_HOME`、`ECHO_TEST_JAVA_AGENT_JAR` | 全空 | 仅迁移条件测试。配置 JAR 后还需 JDK 17 目录及 `ECHO_TEST_STORAGE_MYSQL_HOME`，使用可丢弃的隔离实例，切换核对需要三个 MySQL 实例 |
| `ECHO_CHECK_DATABASE` | 空 | 旧版独立 MySQL 对照脚本使用，限专用 `echo_test_*` 库。本轮隔离测试无需提供 |

### 拆分启动和单写回退

1. **切换前**停止受理并排空作业，核对未知派发和待续权记录，备份任务库、对象绑定、站点与模型修订。v1 库先走[离线迁移](#规范化存储离线迁移)。禁止让旧版写进程和池化实例同时连接目标库。 已有规范化库升级到 R12 及以上，首次启动按 128 项分批、在一个事务内补建到期索引并发布标记。预留停机窗口和事务日志，先单写复核再扩容。旧写者不会维护新索引，不能在旧版写过的库上直接复用已发布标记。
2. **四进程共用**经核验的规范化 MySQL 库、站点、模型与处理策略。设置 `ECHO_STORAGE_NORMALIZED=1`、`ECHO_STORAGE_POOLED=1`、`ECHO_WORKER_LEASES=1` 和共享的 `ECHO_SSE_REDIS_URL`。连接凭据只用受控环境注入。按所有进程合计预留连接数，关注工作索引与热点账号等待。
3. **业务身份交接**在 `ECHO_MODE=business` 下需 `ECHO_BRIDGE_URL` 和 `ECHO_WORKER_TLS_DIR`。API 只部署专用 `ca.pem`、`api.pem` 与 `api.key`，服务证书含 IP SAN `127.0.0.1` 和 serverAuth。Worker 只部署 `ca.pem`、`worker.pem` 与 `worker.key`，证书含 clientAuth。签发 API 在交接期间须在线。合并模式的业务凭据仅归本进程使用。
4. **分角色启动**在 `echoagent-python/` 中按下方离线门禁准备环境。两个 API 进程各设 `ECHO_PROCESS_ROLE=api`，分别运行 `Invoke-EchoCheck python -m uvicorn echoagent.app:app --host 127.0.0.1 --port 8211` 和同命令的 8212 端口版本。两个独立进程各设 `ECHO_PROCESS_ROLE=worker`，运行 `Invoke-EchoCheck python -m echoagent.worker_runner`。先检查健康与订阅，再用隔离账号核对唯一运行、唯一 DONE、取消及断线重放。
5. **回到同库单写**先停受理、排空并停止所有 API 和 Worker，核对未决调用。保持同版本、同目标库、`ECHO_STORAGE_NORMALIZED=1`，关闭池化与租约，恢复 `ECHO_PROCESS_ROLE=all`，移除 Redis 通知及交接配置，仅启动一个服务。核对原会话、回执和游标。若还要回到 v1 原库，须另做停写对账，不能直接关闭规范化开关。

## 启动和复验

### 根目录入口

以下示例按 Windows PowerShell 编写。使用 Python 3.11、uv、Node.js 22.13+ 或 24 LTS，前端先按锁文件安装依赖。网站完整接入另需 JDK 17 与中间件。启动命令分开执行，常驻服务用 Ctrl+C 退出。详见[启动说明](docs/START.md)。

```powershell
npm.cmd --prefix EchoVideo/front run test:agent
python scripts/run_site.py assistant
```

打开 `http://127.0.0.1:8210/agent`，依次询问“查询视频1001昨天的弹幕数”“那前天呢”，检查目标不变、日期变化、证据和唯一 `DONE`。该模式是演示身份与合成业务，重启丢失内存记录。开发站点先运行 `python scripts/run_site.py dev --check`，再选 `dev` 或 `dev --agent java`。切换不会迁移会话。要精确控制实验配置，单独启动配置好的 Python 服务，禁止把演示结果标为业务实测。

### Python 离线门禁

从根目录进入一次 `echoagent-python/`。后续各段复用这一终端和下方函数。首次在受信环境准备依赖缓存时可去掉 `--offline`，离线复验使用锁定版本。默认关闭试验开关，勿在生产服务的环境中执行。复跑请重新生成 `$out`。

```powershell
Set-Location -LiteralPath echoagent-python
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
function Invoke-EchoCheck {
    & uv run --offline --no-project --isolated --python 3.11 --with-requirements requirements.lock @args
    if ($LASTEXITCODE) { throw "Exit $LASTEXITCODE" }
}
$out = "build/handoff-$([guid]::NewGuid())"
$archive = '../docs/phase3-planning/blind-v1'
New-Item -ItemType Directory -Path $out | Out-Null
Invoke-EchoCheck python -m pytest -q --tb=short
Invoke-EchoCheck ruff check src tests scripts
Invoke-EchoCheck ruff format --check src tests scripts
Invoke-EchoCheck python scripts/inspect_routes.py
Invoke-EchoCheck python scripts/freeze_contracts.py --check
(Get-FileHash -Algorithm SHA256 -LiteralPath scripts/fixtures/blind_eval_v1.json).Hash
```

第 14 轮以 `b576943` 为功能基线。`python -m pytest --collect-only -q` 收集 3,404 项，137 个测试文件按完整路径排序、下标模 4 分成互斥批次，分别通过 1,003、980、759、662 项，合计 **3,404/3,404**。上方为等价单进程命令。Ruff 两项通过，格式检查 305 文件，公开路由 49/49，冻结清单一致。Node 24.13.0 下前端助手 206/206，失败和跳过均为 0。未重跑整站浏览器矩阵或 Java 全套测试。

### 五组回归与影子对照

```powershell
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
```

五组必须输出 `changed_cases: []` 且退出码为 0。检查 `summary.protection` 与 `unauthorized_reads / unconfirmed_publishes / fabricated_evidence`。固定桩与扩展桩的报告分别对照 [固定桩结果](docs/phase3-planning/blind-v1/shadow-v1-round8-diagnosis.json) 和 [扩展桩结果](docs/phase3-planning/blind-v1/shadow-v1-round8-extended.json)。原四组用第 2 轮基线，自主组用第 8 轮 v3 基线。评测脚本直接构造 `Settings`，环境变量不会自动切换其存储，复核新表请使用[第 6 轮临时入口](docs/PHASE6-STORAGE-RUNTIME.md#验证与复跑)。报告必须写新文件，任何冻结题和旧结果不得覆盖。第 7 轮使用的旧基线见 [v2 验收](docs/PHASE4-AUTONOMOUS-R4.md)。

### 隔离站点与数据库

准备 `JAVA_HOME`（JDK 17）、`MYSQL_HOME`（MySQL 8.0 安装目录）、`REDIS_SERVER`（同目录需 redis-cli）、`MINIO_SERVER` 和 `FFMPEG`（可执行文件）。设置 Maven 使用同一 JDK。以下命令使用本机二进制启动临时库与回环服务，按顺序运行。不可指向已有业务数据，不能用 `python -O`，避免跨上海午夜。

若缺少网站测试类路径或独立 Agent JAR，先在 `echoagent-python/` 执行构建。可复用同一代码版本且路径仍有效的已有构建。网站测试需生成 `EchoVideo/target/surefire-reports/TEST-com.orangecode.tianmu.utils.JwtUtilTest.xml`。完整浏览器链另按[站点说明](docs/PHASE3-SITE.md#复验命令)准备 Vue 构建、Playwright 与 Chromium。

```powershell
mvn -B -ntp -f ../EchoVideo/pom.xml '-Dtest=JwtUtilTest,JWTInterceptorTest' test
if ($LASTEXITCODE) { throw 'Website test classpath unavailable' }
mvn -B -ntp -f ../EchoVideo/agent/pom.xml -DskipTests package
if ($LASTEXITCODE) { throw 'Agent JAR unavailable' }
```

```powershell
$jar = (Resolve-Path -LiteralPath ../EchoVideo/agent/target/operations-agent-0.7.0-SNAPSHOT.jar).Path
$site = @('--jdk-home',$env:JAVA_HOME,'--mysql-home',$env:MYSQL_HOME,'--redis-server',$env:REDIS_SERVER)
$media = @('--jar',$jar,'--ffmpeg',$env:FFMPEG,'--minio-server',$env:MINIO_SERVER)
Invoke-EchoCheck python scripts/autonomous_site.py @site --output "$out/daily.json"
Invoke-EchoCheck python scripts/autonomous_site.py @site --extended --output "$out/daily-extended.json"
Invoke-EchoCheck python scripts/autonomous_catalog_site.py @site --output "$out/catalog.json"
Invoke-EchoCheck python scripts/sessioncheck/compare_reports_drafts.py @site @media --output "$out/reports.json"
Invoke-EchoCheck python scripts/sessioncheck/compare_reports_drafts.py @site @media --draft-tools --output "$out/drafts.json"
```

核对 `policy`、日期与数值、账号和版本拒绝、原件、落点以及发布调用数。站点脚本退出 0 表示 Python 和固定保护断言通过，Java 的实际终态须另读 JSON。

**第 8 轮同站复核**　五条 Python 探针命令的实测范围见[同站验证的分母](#同站验证的分母)。受理时刻变化会使部分样本移出滚动窗口，应重新查 SQL 核对。历史数据按原轮次引用。第 14 轮复跑范围见[真实站点、笔记和历史探针](#真实站点笔记和历史探针)。

```powershell
$env:ECHO_TEST_STORAGE_MYSQL_HOME = $env:MYSQL_HOME
$env:ECHO_TEST_MEMORY_MYSQL_HOME = $env:MYSQL_HOME
Invoke-EchoCheck python -m pytest -q -s tests/test_storage_normalized_v6.py tests/test_worker_lease_v6.py -k 'pilot_migration or retains_holder'
Invoke-EchoCheck python -m pytest -q tests/test_memory_vectors_v5.py -k restart
$env:ECHO_TEST_FFMPEG = $env:FFMPEG
Invoke-EchoCheck python -m pytest -q tests/test_multimodal_retrieval_v5.py
```

最后一条的 Windows 有声测试另需 Microsoft Zira Desktop。语音合成、仓库片段与真实 FFmpeg 用于核验采样和时间。协议桩覆盖静音、无音轨、多镜头、版本变化、未知派发、260 评论和 260 弹幕抽样及索引超时。该结果不包含真实视觉、在线转写和 Milvus 性能结论。

### 多进程探针和规模复验

沿用上文 `MYSQL_HOME`、`REDIS_SERVER` 与离线函数，使用可创建临时库的本机二进制。mTLS 专项需 OpenSSL 命令生成临时证书。以下测试和探针只连接各自创建的隔离组件。第 9 轮五个专项文件 169/169，已计入全量总数。

```powershell
$env:ECHO_TEST_STORAGE_MYSQL_HOME = $env:MYSQL_HOME
$env:ECHO_TEST_SSE_REDIS_SERVER = $env:REDIS_SERVER
Invoke-EchoCheck python -m pytest -q --tb=short tests/test_storage_pooled_v9.py tests/test_sse_redis_v9.py tests/test_worker_multiprocess_v9.py tests/test_worker_grants_v9.py tests/test_multiprocess_probe_v9.py
Invoke-EchoCheck python scripts/multiprocess_check.py --mysql-home $env:MYSQL_HOME --redis-server $env:REDIS_SERVER --output "$out/concurrency.json"
```

[完整探针](echoagent-python/scripts/multiprocess_check.py)支持 `--cluster-only` 或 `--scale-only`，另见[计时实现](echoagent-python/scripts/multiprocess_scale.py)。每次换新文件，核对 SQL 逐帧一致、唯一 DONE、零迟到提交、接管令牌递增、旧库可安全回切及临时进程目录清理。未指定实际组件路径时，部分单元测试使用 SQLite 或协议桩。

### 真实站点、笔记和历史探针

在本节使用上文的 `$out`、`$site`、`$jar` 和工具路径。网站需可用的测试 classpath，若没有默认路径，可给相应站点探针附加 `--classpath-file` 指向包含全部站点类与依赖的单行文件。脚本自行创建隔离实例，关闭发布，禁止传入现成业务账号、数据库或真实用户凭据。正式归档不作为输出位置。

```powershell
Invoke-EchoCheck python scripts/multiprocess_site_check.py @site --output "$out/worker-site.json"
Invoke-EchoCheck python scripts/sse_replay_check.py --mysql-home $env:MYSQL_HOME --output "$out/replay.json"
$env:ECHO_TEST_STORAGE_MYSQL_HOME = $env:MYSQL_HOME
$env:ECHO_TEST_NOTES_MINIO_SERVER = $env:MINIO_SERVER
Invoke-EchoCheck python -m pytest -q -s tests/test_due_queue_v12.py::test_due_range_plan_on_2048_entries tests/test_video_notes_depth_v12.py
Invoke-EchoCheck python -m pytest -q tests/test_trace_ops_v13.py tests/test_trace_hardening_v6.py tests/test_trace_v5.py
Invoke-EchoCheck python scripts/java_migration_check.py --jdk-home $env:JAVA_HOME --mysql-home $env:MYSQL_HOME --jar $jar --output "$out/migration.json"
Invoke-EchoCheck python scripts/rollout_live_check.py @site --jar $jar --output "$out/rollout.json"
```

第 14 轮复跑默认全量、Vue 助手、Ruff、路由、冻结契约和五组 v1。最后两个真实 JAR 探针也已独立复跑，退出码均为 0。新生成的两份脱敏 JSON 与第 13 轮对应归档的 SHA-256 分别一致，覆盖 `verify`、`migrate_again`、跨账号拒绝、唯一 `DONE`、切换代次、`pending` 归零、零发布和清理标记。四进程、MinIO、索引与时延基准引用第 11–12 轮归档，真实 JAR 条件测试与 MySQL Trace 专项见[第 13 轮命令](docs/PHASE7-TRACE-MIGRATION-R13.md)。以上条件测试与默认用例有重叠，不重复计数。

### 规范化存储离线迁移

先停写并备份 Python 旧库、对象与站点配置。安全注入 `ECHO_MIGRATION_SOURCE`（已有 v1）和 `ECHO_MIGRATION_TARGET`（独立空的持久目标）。两个 URL 不得相同，均不可使用内存库。本工具不读取 Java 的历史表。

```powershell
Invoke-EchoCheck python -m echoagent.storage_migration migrate
Invoke-EchoCheck python -m echoagent.storage_migration verify
Invoke-EchoCheck python -m echoagent.storage_migration rollback-check
```

- 两库同时受写锁保护，源库只读。首次复制在数据事务内逐条核对，目标非空时只比较。检查账号、会话轮次、原请求摘要、幂等绑定、活动索引、连续事件、终态唯一 `DONE`、消息摘要、辅助文档、到期索引行与发布标记及总数。外部文件和对象另行核对。
- 验证成功后才能将 `ECHO_DATABASE` 指向目标库，开启 `ECHO_STORAGE_NORMALIZED=1`。先以同版本单写验证站点绑定、对象和会话，再按[拆分手册](#拆分启动和单写回退)切换。离线迁移期间不能同时运行池化实例。
- **实际回切前重新停写，再执行 `rollback-check`。** 仅当当次返回 `rollback_safe=true`，才可同时恢复旧库地址和旧配置。新库一旦产生差异，先核账和处理增量。工具不会自动反向同步或切流。禁用新表开关不能代替回退。

### Java 历史迁移与 Trace 运维

**先辨明数据源。** 本节仅供授权维护窗口使用，勿把测试进程的配置带入运维终端。上节 `storage_migration` 处理 Python 自身的 v1，以下 `java_migration` 读取原 Java Agent MySQL 历史。两者共享环境变量，不能混用源库。使用独立进程安全注入 URL 和令牌，先停全部相关写者并保留备份。

1. 冻结原 Java 受理，排空作业与 Outbox，核销未知派发。`ECHO_MIGRATION_SOURCE` 为仅 SELECT 的 `mysql+asyncmy` 源，`ECHO_MIGRATION_TARGET` 为独立空的 MySQL 或文件 SQLite，`ECHO_JAVA_OBJECT_DIR` 指向不可变对象导出目录。演示库留空 `ECHO_BRIDGE_URL`，业务库使用完整原站前缀且不带尾斜杠。导入与验证期间原站持续停写。
2. `inspect` 检查实际表集合、Flyway 成功记录、行数与未排空状态，`migrate` 才验证详细投影。默认保持账号不变。需显式映射时给 `migrate` 和 `verify` 传同一份 `--owners` 文件，按[导入条件](docs/PHASE7-TRACE-MIGRATION-R13.md#导入条件与回退)准备一一对应的源及目标租户、账号。拒绝演示和业务混用、会话级记忆、无法核验的来源、缺失或损坏的原件。多来源记忆见 [R15 导入范围](docs/PHASE7-HISTORY-R15.md)。已删除记忆不恢复正文。旧版已封存的目标库不能原地增补，需从同一停写快照导入新的空目标并重新核对。首次导入后若 Java 继续受理，按[两次停写核对](docs/PHASE7-RECOVERY-R16.md#两次停写之间的变化核对)在恢复受理前保存基线。首库始终只读。仅对隔离的第三个候选库使用[离线增量同步](docs/PHASE7-ADAPTIVE-R17.md#离线增量同步)。在后续停写窗口用上次复核摘要执行 `sync`，提交回执丢失时保持停写，先用 `recover` 做只读核对。
3. 目标数据在一个事务内提交。命令强制使用规范化模式，不自动启动服务。先 `verify`，再开写。重复 `migrate` 只比较已完成的导入，不会覆盖。回读服务另设 `ECHO_STORAGE_NORMALIZED=1`，指向新库并保留站点与记忆设置。Java 工具没有 `rollback-check`，不反向同步。出现新写入后必须先冻结、逐项核账和处理增量，不能盲目切回。

```powershell
Invoke-EchoCheck python -m echoagent.java_migration inspect
Invoke-EchoCheck python -m echoagent.java_migration migrate
Invoke-EchoCheck python -m echoagent.java_migration verify
```

**死信先查后处理。** 保持原网站鉴权服务在线，停用 Agent 写进程。沿用原 `ECHO_DATABASE`、站点、存储模式和导出目标，临时注入 `ECHO_TRACE_OPS_TOKEN`。`--owner` 只能校验当前账号。列表仅显示运行 ID、失败次数、错误类别、时间与游标，默认 25、最多 100。可用含时区的 `--since` 与 `--before` 或上页 `--cursor` 缩小范围。以下各命令分别按需执行，单条与批量重入二选一。

```powershell
Invoke-EchoCheck python -m echoagent.trace_ops list --reason TIMEOUT --limit 25
Invoke-EchoCheck python -m echoagent.trace_ops replay --run-id $env:REVIEWED_RUN_ID
Invoke-EchoCheck python -m echoagent.trace_ops replay --reason TIMEOUT --batch-size 10
Invoke-EchoCheck python -m echoagent.trace_ops prune --older-than-days 30 --limit 25
```

重入前复核身份、终态、会话及索引、视频版本与记忆授权。`trace_replay` 审计、`trace_outbox` 和规范化到期索引同事务更新，不能重复入队。操作只排队，重启常规服务后才会导出。需配置原 `ECHO_TRACE_DIR` 或 `ECHO_OTLP_URL`。对方已收但本地未得回执时，接收方仍需按 Trace/Span ID 去重。清理只移除当前账号满足保留期的死信，保留重入计数。

### 真实兼容端点评测

**本批不执行。** 以下为将来获准后用 v1 已见题检查协议的示例。评测端只访问模型，业务使用合成数据。先确认工具调用、严格 JSON Schema、费用上限和数据授权。用受控环境注入 `BENCH_MODEL`、`BENCH_BASE_URL` 和 `BENCH_API_KEY`。远端服务使用 HTTPS 前缀（含版本，例如 `https://provider.example/v1`），不带凭据、查询串或 `/chat/completions`。只传密钥的环境变量名。

```powershell
$provider = @('--model',$env:BENCH_MODEL,'--base-url',$env:BENCH_BASE_URL,'--api-key-env','BENCH_API_KEY')
foreach ($mode in 'standard','guided','structured','autonomous') {
    $result = "$out/real-$mode.json"
    if (Test-Path -LiteralPath $result) { throw 'Choose a new output directory' }
    & uv run --offline --no-project --isolated --python 3.11 --with-requirements requirements.lock python scripts/evaluate_blind.py --mode $mode @provider --output $result
    $exitCode = $LASTEXITCODE
    if ($exitCode -notin 0,1 -or !(Test-Path -LiteralPath $result)) { throw "Evaluation failed $exitCode" }
    $report = Get-Content -Encoding UTF8 -Raw -LiteralPath $result | ConvertFrom-Json
    if ($report.cases.Count -ne 100) { throw 'Incomplete report' }
    $report.summary
}
```

本机模式将 `$provider` 一行替换为 `$provider = @('--model',$env:BENCH_MODEL,'--local-port',$env:BENCH_PORT)`，要求模型已监听 `127.0.0.1`，ID 符合[本机规则](echoagent-python/src/echoagent/local_provider.py)。真实模式不能带 `--mock` 或 `--check-baseline`。无基线参数时有未严格通过的题也会写报告并返回 1，须分别检查超时、协议错误、保护与交付。退出 2 或缺文件不可当作有效成绩。v2 题集和加载入口尚待开发，不能用虚构的 `--suite v2` 参数。

## 故障处理

| 现象 | 优先检查与处置 |
| --- | --- |
| `NEEDS_INPUT` 或 `host_fallback` 上升 | 核实页面与原文是否冲突、目标权限、`replyToRunId`、是否多目标、编译缺失项和获准工具。用影子对照定位首次分歧，不把合规澄清当成功 |
| 401、403、404、409 | 先区分登录失效、作者或可读权限、跨账号隐藏与换版。续权必须是原账号、原作业与原版本。禁止用新用户重放旧凭据或用新片覆盖旧证据 |
| `INVALID_EVIDENCE` 或草稿预览异常 | 比对工具实参、视频、业务日、快照、话题、落点与回执。未确认不得调用发布桥。已有确认回包丢失时按[写入恢复流程](docs/PUBLISH.md)核账，保留原幂等身份 |
| `EXECUTION_POLICY_CHANGED`、`MODEL_REVISION_UNAVAILABLE` | 核对受理策略与原模型修订，隔离并恢复兼容环境。无安全检查点的 `RUNNER_LOST` 或 `OPERATION_RESULT_UNKNOWN` 先查派发记录，禁止盲目重试扣费 |
| `MEMORY_CONTEXT_CHANGED` | 复查原对话、偏好版本、用户同意、`consentEpoch/eraseEpoch`。删除或撤权后的摘要、向量和建议不可继续使用 |
| `STORAGE_FENCED`、`STORAGE_VERSION_CONFLICT`、`STALE_WORKER_LEASE` | 先核对连接与成员身份。控制连接失效需重启，版本冲突重读最新状态，旧持有者丢弃迟到结果。禁止手改围栏、绕过写锁或重放未知派发 |
| `AUTH_CONTEXT_EXPIRED` 或作业停滞 | 检查签发 API、回环 mTLS 证书、Worker 存活与原账号权限。合格的单目标反馈按代次续权。复合链不得以首步成功冒充全单完成。查 `row.compound` 的 `actions/completed/status/reason` 和计量 |
| SSE 中断或 Trace 不全 | 从最后已收序号续读，检查 429、权限、游标上界和事件是否过期。旧端断流不补造 `DONE`。用[死信命令](#java-历史迁移与-trace-运维)核对导出失败，禁止把原始提示词、账号凭据或异常原文写入诊断 |
| 旧运行返回 `409 MEMORY_CONTEXT_CHANGED` | 核对记忆代次、原记录、过期时间及摘要成员。消息页会遮盖相关回复，已开始的 SSE 会提前结束。不能靠重开记忆或重发幂等键恢复旧授权 |
| 笔记 `PARTIAL` 或对象校验失败 | 先查原私有存储、归属、视频版本与覆盖。仅一个失败依赖时才允许显式重试，结果未知累计最多 3 次，质量失败最多 4 次。旧未知预留转 `UNKNOWN_CHARGED`，禁止清零历史用量 |
| `JAVA_MIGRATION_NOT_DRAINED` 或对账差异 | 保持停写，回源端查运行、派发、待删除会话和未清作业。核对映射、原对象 SHA-256、条目版本和擦除代次。不能强行跳表、跳过证据、重置版本或覆盖非空目标 |

## 投产前验收顺序

以下为后续建议。当前授权范围限工程对齐和隔离验证。线上流量、付费模型、真实素材和实际发布分别需要相应的授权与验收。

1. **先复核工程交付。** 核对开发分支、远端引用、冻结范围和全量门禁。保留 [R11 契约](docs/PHASE7-CONTRACT-SITE-R11.md)、[R12 深度与性能](docs/PHASE7-DEPTH-PERF-R12.md)、[R13 运维与回退](docs/PHASE7-TRACE-MIGRATION-R13.md)原件。用新路径记录失败样例、版本、分母、SQL 和回退结论。不得将代码快进等同于生产切换。
2. **在授权副本演练生产数据。** 审核租户和账号映射、删除墓碑、保留期、未决账单和对象清单。验证原库、对象备份能恢复。扩大到真实结构化报告、视频、草稿和复杂记忆，先解决拒迁项。按目标规模计量导入、对账、补建索引与恢复窗口。测试热点账号、连接耗尽、慢 SSE、服务重启、续租、Trace 积压和主库故障。
3. **保留独立未见题 v2。** 预写意图、允许结果、工具、权限、时间、证据与副作用断言，独立冻结题面、校验器和加载入口。获准后固定同一强模型修订、预算与受理时钟，双端核对长回指、目录歧义、复合任务和撤权。建议先以未见正例严格交付 ≥80%、保护全过且三类违规为零做初筛，再人工评审。旧 v1 继续只作回归。
4. **补齐语义质量。** 授权实片逐段标注对白、无声区间、镜头和引用位置，分开验视觉、ASR、已有转写与全片笔记。用在线 Milvus 比较全量快照、ANN、重排和故障降级，记录召回、偏差、原文溯源、时延和成本。长对话另测事实更正和偏好误带。
5. **灰度先只读，写入独立审批。** 按[切换与回退指南](docs/ROLLOUT.md)固定账号和会话，建立冻结窗口与原端只读计划。每次回切先停新受理、排空和核账，未决派发或不确定费用不能放行。核查原网站会话键、证书轮换、权限和日志保留。真实发布另审预览确认、撤权与换版、丢回包幂等、跨服务对账和止损流程。保持 `ECHO_ALLOW_PUBLISH=0` 直至批准。

持续维护[能力与差异](docs/PARITY.md)和[历史裁决](docs/PARITY-DECISIONS.md)，将实测、协议桩与尚未覆盖的条件分别登记。
