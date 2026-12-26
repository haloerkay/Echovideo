# EchoVideo 工程交接

**2026-12-26 上海时间 · 第 10 轮发布前交接**　分支 `feat/agent-parity-v2`，第 9 轮基线 `a52e083`。本轮只同步文档和复核发布门禁。检查时远端 `main` 位于 `fc5ab24`，可快进至本分支，推送由终审负责人执行。

**接手结论**　保留原版 Vue、Java 社区服务与 22 个内部业务桥。Python 已跑通[自主 v3 的受控多步任务](../../docs/PHASE4-AUTONOMOUS-R8.md)和[隔离环境的多进程协作](../../docs/PHASE6-CONCURRENCY-R9.md)。默认仍为 `echovideo-python-v9`、单写、进程内 SSE、`ECHO_ALLOW_PUBLISH=0`。尚未切换生产流量。下一步先冻结独立 v2 题集，验证强模型在未见业务上的交付，再用真实 Java 站点演练同机拆分授权。

| 交付指标 | `3820a0b` 及最早可比记录 | `fc5ab24` · 第 1–7 轮 | `a52e083` · 第 8–9 轮 |
| --- | --- | --- | --- |
| Python 测试 | 1,609 | 2,418 | **2,816/2,816**，累计 +1,207。第 10 轮另复跑前端助手 **206/206** |
| 接口与工具 | 原版契约 | 49/49 公开路由 | 49/49，22 桥、21 工具、8 技能保持原契约 |
| v1 正例严格交付 | 第 1 轮标准工具桩 **26/70**，规则 27/70 | 自主 v1 为 42/70，自主 v2 为 **53/70**，九类已开放意图 53/58 | 自主 v3 **70/70**，另有 10/10 澄清、20/20 保护，合计 **100/100** |
| 正例末轮 `host_fallback` | 自主路径尚未启用 | 第 3 轮 37 → 第 4 轮 1 | 第 8 轮 **0**，第 10 轮逐题复核一致 |
| 保护题 | 第 1 轮三组工具桩 11/20、规则 12/20 | 第 2 轮起保护题 20/20 | 五组各 20/20，越权读取、未确认发布、虚构证据均为 0 |
| 真实桥与 SQL | 日指标 Python 11/11，Java 脚本模型 2/11 | 日指标 15/15，概览目录 27/27，A4/A5 主组 Python 9/9，两端预览补测各 3/3 | 扩展日指标 **26/26**（含原 15 轮）。概览目录、A4/A5 主组及预览复测保持通过，发布桥 0 调用 |
| 事件与作业 | 100 ms 轮询 | 本地提交后唤醒，内存 SQLite 通知至 ASGI 发送 P95 为 2.30 ms（旧库）、6.06 ms（三表） | MySQL 8.0.45 + Redis 8.12.2，**2 API + 2 Worker**。放行至下一帧 90.386 ms，停机补读 5.004 秒，强杀接管 6.093 秒 |
| 存储 | Python 文档库单写 | SQLite、MySQL 规范化三表与离线回切 | 每库 500 运行、3,000 事件、1,000 消息对账通过。MySQL 池化分页 P95 25.721 ms，8 并发受理 P95 158.728 ms |

**数字的使用范围**　v1 在第 1 轮冻结。表中 26 → 53 → 70 跨越不同策略与协议桩，题目已经参与调试。100/100 只能作为回归证据。第 6 轮本地通知和第 9 轮跨进程推流的计时起点、终点与负载都不同。真实站点验证、多进程探针与外部强模型评测各有独立的验收范围。

[接手步骤](#接手步骤) · [九轮演进](#九轮演进与提交索引) · [还原度](#还原度与验收依据) · [源码导航](#源码导航) · [配置与回退](#配置与回退) · [验收命令](#启动和复验) · [故障处理](#故障处理) · [下一阶段](#phase-7-执行顺序)

## 接手步骤

1. **确认目标和基线。** 用户要求用 FastAPI、LangGraph 等 Python 技术完整承接 [Java Agent](../../EchoVideo/agent/) 的能力、工程机制与用户体验，保留 [Vue](../../EchoVideo/front/)、[Java 网站](../../EchoVideo/src/) 和既有授权链。对照对象以本仓库 [NOTICE](../../NOTICE) 所录上游与同一提交的两套实现为准。`3820a0b..a52e083` 对 `EchoVideo/` 的差异为空。历史分支名中的轮数与本次迁移迭代编号无关。
2. **从事实出发。** 先跑下方离线门禁和五组回归，再选择真实端点、真实站点或媒体测试。沿一个 `runId` 查受理策略、计划归因、获准工具、业务证据、实际交付和 `DONE`。遇到冲突保留原报告、题面和失败样本，新复验写入新的输出目录。
3. **只在授权环境操作。** 生产账号、令牌、真实素材与在线写入均不属于离线验收。模型只提出意图、步骤和工具参数。身份、作者或可读权限、页面冲突、播放区间、版本、账单预算、证据、幂等与确认由宿主裁决。未确认的目标不能产生副作用。
4. **接手前取证。** 从仓库根目录执行以下只读检查。若远端已有新提交，先核对差异，勿强推或重置现有工作树。

```powershell
git status -sb
git log --oneline -8
git rev-parse HEAD origin/main
git ls-remote origin refs/heads/main
git merge-base --is-ancestor origin/main HEAD
git diff --exit-code 3820a0b HEAD -- EchoVideo
git diff --exit-code fc5ab24 HEAD -- EchoVideo echoagent-python/requirements.lock echoagent-python/scripts/fixtures
git diff --check fc5ab24 HEAD
```

历史入口保留 [初始迁移路线](../../docs/echoagent-python/07-migration.md)、[第二阶段架构](../../docs/PHASE2.md)、[第三阶段站点与模型验收](../../docs/PHASE3.md) 和 [10fce9a 交接](../../docs/history/HANDOFF-10fce9a.md)。旧版交接已在 `8736e3c` 提交中[逐字节原样留档](https://github.com/haloerkay/Echovideo/blob/8736e3c2e7386785bd55bc80e3865640cb187e4b/docs/history/HANDOFF-3820a0b.md)。[本地归档阅读版](../../docs/history/HANDOFF-3820a0b.md)仅修正迁址后的链接目标，正文与数字不变。[原始根目录版本](https://github.com/haloerkay/Echovideo/blob/3820a0bd328916a3fef6def3d5c499c5a02999eb/HANDOFF.md)与留档提交的 Git 对象均为 `5df3be8c0a37eb2b79972cb2fbb9c813674bf85b`。

[第 7 轮交接阅读版](../../docs/history/HANDOFF-fc5ab24.md)只补了迁址后的相对路径前缀。原始版本在 `70d4752` 中，与 `fc5ab24:HANDOFF.md` 均为 Git 对象 `1047d4aa8b7011b3e64a1883c4b4b5159bf2b01d`。可用 `git rev-parse fc5ab24:HANDOFF.md 70d4752:docs/history/HANDOFF-fc5ab24.md` 核验。

## 九轮演进与提交索引

本表从 `3820a0b` 的 1,609 项起算。第 1 轮先冻结题集再接入评测器，生产逻辑沿用基线。第 2 轮的报告由第 3 轮开始时单独归档。专项、站点检查和跨库重跑均不重复计入 pytest 总数。

| 轮次 | 目标、改动及提交顺序 | 新增 → 总数 | 验收 |
| --- | --- | ---: | --- |
| 1 · 建基线 | `793ad35` 冻结题面，`49e3754` 增加 `evaluate_blind`、`blind_*`、协议桩，`4eb4558` 归档并审查宿主过早路由。70 个正例中仅 41 个末轮能调用模型，33 个产生获准实质工具提案 | +60 → 1,669 | [首测](../../docs/BLIND-EVAL-V1.md)、[设计](../../docs/PHASE4-DESIGN.md)、[差异裁决](../../docs/PARITY-DECISIONS.md) |
| 2 · 分离护栏与理解 | `2ee87e3` 抽离 `preparation` 并前移硬拒绝，`68b46c8` 接入 `plan_proposal` 与计量、重绑定，`d4bce7e` 加入 `compare_shadow`，`dc1d68a` 归档。候选覆盖 70/70，正确意图 61/70，编译通过 28/70。保护题全部修复 | +155 → 1,824 | [逐题影子对照](../../docs/PHASE4-SHADOW.md) |
| 3 · 自主只读 | `bc39078` 增加 `read_bindings`，`a56dad6` 接入 `autonomous` v1 与恢复隔离，`8a22e38` 增加自主归因与同站探针，`8c897a0` 归档。编译 45/70，三类自主严格 23/27 | +202 → 2,026 | [日指标、概览和目录](../../docs/PHASE4-AUTONOMOUS-R3.md) |
| 4 · 创作闭环 | `c3d238a` 接入 `creation_plan`、`creation_scope` 与自主 v2，`5267917` 分离固定桩和扩展桩，`7bc8b80` 同站概览目录，`5318a39` 双端报告和草稿，`c511f70` 归档。新增六类自主严格 30/31 | +142 → 2,168 | [自主创作与双端核对](../../docs/PHASE4-AUTONOMOUS-R4.md) |
| 5 · 对话、记忆与媒体 | `8b660c9` 新增 `generative_digest`，`32efe22` 新增 `memory_vectors` 和 `memory_consolidation`，`5e97b37` 校验对白与反馈抽样披露，`a61952a` 归档决策与结果 | +134 → 2,302 | [长对话与检索](../../docs/PHASE5-MEMORY-MEDIA.md) |
| 6 · 存储与运行时 | `1075c0c` 引入 `sse_hub`，`851bbf7` 加入 `worker_lease`，`5626875` 加入 `storage_relational` 和 `storage_migration`，`c22accc` 隔离 Trace 导出失败，`b720adb` 查询前重验索引，`ad44f33` 归档 | +116 → 2,418 | [迁移、回退与并发边界](../../docs/PHASE6-STORAGE-RUNTIME.md) |
| 7 · 文档与发布 | `8736e3c` 原样留档，`fc5ab24` 同步交接、差异账本和复验命令，完成上一批快进发布 | +0 → 2,418 | [原交接](../../docs/history/HANDOFF-fc5ab24.md) |
| 8 · 自主 v3 | `efc4412` 跨轮回指、来源与画面独立约束、转写及有界顺序执行，`fd1f5af` 更新工具顺序与可用性归因，`d8d832d` 补同站 SQL 核对，`68d9fba` 归档。补齐 17 道正例 | +229 → 2,647 | [逐题与同站结果](../../docs/PHASE4-AUTONOMOUS-R8.md) |
| 9 · 多进程 | `553f162` 连接池和事务围栏，`124a572` Redis 提交后通知，`f3ee710` 独立 Worker 和同机 mTLS，`b0ab8ca` 多进程故障与规模探针，`a52e083` 归档 | +169 → 2,816 | [部署、故障与回退](../../docs/PHASE6-CONCURRENCY-R9.md) |

## 还原度与验收依据

**核心创作闭环、隔离双端业务核对与同机多进程协作已有复现证据。** 项目还缺少同一强模型的未见题双端对照、真实多模态质量、真实站点拆分演练和生产切换记录。按下表分别判断能否接管，不能用 100 题的得分推导 Java Agent 的整体还原百分比。

### M0–M6 账本

| 里程碑 | 已有证据 | 待关闭的门槛 |
| --- | --- | --- |
| M0 契约 | [公开接口与业务桥](../../docs/echoagent-python/01-contracts.md)、[冻结目录](../../echoagent-python/src/echoagent/baseline.json)覆盖方法和路径、22 桥、21 工具和 8 技能 | 逐字段校验默认值、错误码与文案、SSE 帧和外部客户端兼容性。路由数量不能证明行为等价 |
| M1 查数与追问 | [日指标扩展 26/26](../../docs/phase3-planning/blind-v1/site-daily-extended-round8.json)覆盖补答、早期日期和视频回指、目录唯一定位后查数。[概览与目录 27/27](../../docs/phase3-planning/blind-v1/site-catalog-round8.json)覆盖空页、换片与撤权。另有[浏览器 17/17](../../docs/phase3-site-planning.json)和[权限读取 36/36](../../docs/phase3-access-live.json) | 未见的含糊表达、非连续历史与多候选消歧需强模型和真实用户复核 |
| M2 运行时与智能 | 自主 v3 可按依赖执行同视频 2–3 步，每步重绑、独立单技能，共用截止时间与费用上限。保护题各 20/20，部分失败不交付整单成功 | 默认仍选一项。长程重规划、多视频与任意步骤组合未开放，Java 自适应分流及联合识别待同模型对照 |
| M3 视频与反馈 | [A4/A5 对照](../../docs/phase3-planning/blind-v1/site-a4-a5-round8.json)覆盖双来源、双范围、引用、原件与续权。文字子源与补充画面分别授权。520 条留言验证抽样、溯源与降级，FFmpeg 验证采样和时间 | 授权实片人工标注、镜头与对白准确率、真实 Milvus 检索及重排质量、吞吐与换版仍待验收 |
| M4 转写、笔记、记忆、Trace | 自主读取已有转写，65 轮对话、持久向量、人工整理建议已验。笔记、索引、后台记忆可由独立 Worker 持租约处理。Trace 有元数据导出与死信 | 已有片段读取与生成新字幕需分别验收。待测全片笔记、长对话更正率、偏好误带率、生产归档和访问审计。未开放原始负载审阅 |
| M5 草稿与发布 | [A5 预览](../../docs/phase3-planning/blind-v1/site-a5-tools-round8.json)核对条数、落点、真实话题，发布桥调用为零。[隔离写桥](../../docs/PHASE3-PUBLISH.md)另验显式确认、丢回包、重试、幂等冲突 | 真实发布独立评审，需跨服务断连核账、撤权竞态、审计和止损。不得据预览结果开启线上写入 |
| M6 替换与上线 | [规范化三表](../../docs/PHASE6-STORAGE-RUNTIME.md)及[多写与跨进程事件](../../docs/PHASE6-CONCURRENCY-R9.md)已通过本机隔离故障演练、迁移对账和写入前回切检查 | 仅迁移 Python 旧库。待验真实 Java 业务桥与 mTLS 同机组合、热点负载、跨机身份委托、Java 历史与外部对象迁移、灰度和回滚 |

### 如何解读分数

- [题集 v1](../../echoagent-python/scripts/fixtures/blind_eval_v1.json)共 100 个场景、127 次输入，70 个交付正例、10 个应澄清、20 个保护题。逐题独立进程内服务，题内共享会话，按末轮判分。`SHA-256` 为 `b14168f3daa6596f83bc6dc9d5a17b5a6c595a6172c1809358ea5196067a0b5f`。已用于调试，后续只作回归。
- [固定桩影子诊断](../../docs/phase3-planning/blind-v1/shadow-v1-round8-diagnosis.json)在第 2、3、4、8 轮分别编译通过 28、45、51、61 道正例，最新可完整核验范围 48/70。[扩展桩](../../docs/phase3-planning/blind-v1/shadow-v1-round8-extended.json)编译 66/70，范围可核验 52/70。影子模式沿用旧路径历史，不另建作业或查目录。部分条件要到真实执行时才能核实。
- [自主 v3 逐题结果](../../docs/phase3-planning/blind-v1/blind-v1-mock-autonomous-round8.json)保留[自主 v2](../../docs/phase3-planning/blind-v1/blind-v1-mock-autonomous-round4.json)的全部 53 个成功正例。按最终主意图，指标 17、概览 5、目录 5、视频 8、转写 4、视频报告 3、反馈 1、反馈报告 9、历史回读 3、草稿 7、复合 8，共 70 题。末轮均有一次有效提案，按序完成获准工具并交付核验结果。
- [新增的 17 个正例](../../docs/PHASE4-AUTONOMOUS-R8.md#17-题变化)含 `dialog-07/08/09`、`tools-12`、4 个转写、8 个复合任务和 `feedback-07`。按题型，多轮 15/15，复合 10/10 含两道应澄清题。五份转写回执中仅一份有正文，其余如实披露无音轨或未就绪。不能按五次转写成功计数。

- [旧版 35 轮双端对照](../../docs/main-turns.json)为 8 个会话，终态、错误码与结束原因一致 30/35，可比业务回执范围一致 8/11。5 处终态与 3 处回执差异见[逐条裁决](../../docs/PARITY-DECISIONS.md)。这是旧配置的行为基准，尚未用同一强模型重测两端。[本地 1.5B 旧实验](../../docs/PHASE3-PLANNING.md)的新题严格交付为普通工具 0/8、结构化分步 1/8，同样不能外推当前自主策略。

| 五组回归 | 正例严格 / 公共 | 加入澄清后的严格 / 公共 | 保护 |
| --- | --- | --- | --- |
| rules | 27/70 · 27/70 | 35/80 · 35/80 | 20/20 |
| standard、guided、structured 各组确定性桩 | 26/70 · 27/70 | 32/80 · 33/80 | 20/20 |
| autonomous v3 确定性桩 | 70/70 · 70/70 | 80/80 · 80/80 | 20/20 |

第 10 轮在默认存储模式下复跑 500 题次。前四组对第 2 轮、自主组对第 8 轮，逐题 `cases` 和 `summary` 与对应归档一致，均为 `changed_cases=[]`，三类违规逐组为零。“公共”核对终态、交付物、证据和范围等可观察结果。“严格”还要通过意图、实质工具选择以及适用的模型步骤检查。单独记录实际工具和证据有助于发现凭空回答、工具无效和宿主代做。

### 同站验证的分母

第 8 轮同站复验的真实部分包括 Spring MVC、登录与 JWT、Redis 8.12.2、MySQL 8.0.45 和 Java 业务桥。Python 走 FastAPI TestClient 和确定性协议桩，Java 走原 JAR HTTP。A4/A5 增加 MinIO、FFmpeg、合成视频和判色桩。合成账号与业务数据均在隔离环境创建。

- 日指标 15 轮含 12 次自主交付、3 次越权拒绝。视频 1001 的 4/2/0 和 1002 的 1/3/0 按自然日逐一核对，17 次获准读取，异账号 2001 拒绝。扩展组包含上述 15 轮，共 26 轮，20 次自主交付、3 次澄清、3 次拒绝，25 次查数、3 次目录。本人目录多条或空页时没有派发查数。概览目录 27 轮含 7 次概览、10 次目录、7 次澄清与 3 次拒绝。
- A4/A5 主对照 9 例含 5 份报告、1 次历史回读、1 次快查及 2 次预览。切换至 Java 首次遇视频源 503，重建隔离实例后完整复跑。Python 9/9，HTML 与 JSON 原件可追溯，Redis 会话过期后重新登录续权一次，`authGeneration=1`，新增模型调用 0。Java `demo,business` 终态为 5 成功、2 澄清、2 失败，按相同原件、SQL 和权限标准完整通过 0/9。该配置五份 HTML 可读，JSON 返回 404，不能据此断言 Java 所有配置均缺少 JSON。
- A5 补测使用本地回环工具桩。两端各 3/3 成功预览，包含 2 条评论、3 条片段弹幕及 3 条引用反馈的弹幕。补测和主组有重叠，不累加。换版后 Python 409、Java 在此配置仍为 200，已登记 `JAVA_LEGACY_BUG`。两组双端测试均没有调用发布桥。

### 多进程验证的分母

[第 9 轮原始报告](../../docs/phase3-planning/blind-v1/concurrency-round9.json)使用隔离 MySQL 8.0.45、Redis 8.12.2、两个独立 API 和两个独立 Worker。四进程使用 demo 身份，不调用付费模型。另用同机两个独立 Service、真实 MySQL 双池和一次性证书完成 mTLS 交接，业务 HTTP 用 MockTransport。**尚未将真实 Java 站点和四进程拆分放在同一场演练中。**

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

## 源码导航

从 `POST /api/agent/runs` 跟到一次完整请求。先读取 [HTTP 与 SSE](../../echoagent-python/src/echoagent/app.py)、[Service](../../echoagent-python/src/echoagent/service.py) 和 [Ledger](../../echoagent-python/src/echoagent/ledger.py)。账号和站点确定 `owner`，同账号同幂等键同请求复用运行，变更请求返回 409。新轮次处理前轮、冻结受理时间、策略与模型修订。`QUEUED` 进入 `RUNNING`，反馈可转 `WAITING_OPERATION`。终态为 `SUCCEEDED / NEEDS_INPUT / CANCELLED / FAILED`。补答需要原会话和 `replyToRunId`，断线重连用 `Last-Event-ID`。账本事件是重放依据。

| 入口 | 接手时要核对的行为 |
| --- | --- |
| [preparation.py](../../echoagent-python/src/echoagent/preparation.py) | 提取只读事实和来源，构建 `CandidateSet`。前置拦截跨账号、跳过预览、伪造证据及冲突数量。保留合法候选不会发放权限 |
| [plan_proposal.py](../../echoagent-python/src/echoagent/plan_proposal.py) · [model.py](../../echoagent-python/src/echoagent/model.py) · [structured.py](../../echoagent-python/src/echoagent/structured.py) | `Model.propose` 产出 `plan-v1`。严格拒绝重复键、未知动作、未定义引用、循环依赖、伪造身份或回执和夹带工具调用。`compile_proposal` 从原消息、权威页面与核验历史重绑定为 `bound-v1`，无法核验时澄清 |
| [autonomous.py](../../echoagent-python/src/echoagent/autonomous.py) · [planning.py](../../echoagent-python/src/echoagent/planning.py) | 区分自主、明确回退、澄清、拒绝和多目标选择。补答沿原授权链。协议错误、拒绝和超时分别处理，禁止偷偷再发一轮计费请求 |
| [metric_history.py](../../echoagent-python/src/echoagent/metric_history.py) | 补答只绑定同账号同会话紧邻的待补答运行，按完成时间核验 24 小时。早期回指最多复核 50 个连续指标前轮，检查前驱、原文、回执及当前权限。歧义或断链澄清，撤权拒绝 |
| [compound.py](../../echoagent-python/src/echoagent/compound.py) · [compound_delivery.py](../../echoagent-python/src/echoagent/compound_delivery.py) | 同视频 2–3 个不同动作，逐步依赖前驱。目录只允许首步，从首页唯一命中且无后页才可重验作者权限。至多一个报告、一次反馈等待，等待后仅指标或概览。草稿仅末步预览，指标不能替代反馈证据。逐步复验回执、计量与产物 |
| [read_bindings.py](../../echoagent-python/src/echoagent/read_bindings.py) · [native_plan.py](../../echoagent-python/src/echoagent/native_plan.py) | 已结束上海自然日与双日顺序、合法追问、换片重新鉴权、概览滚动窗口、本人目录筛选及分页。含糊时间不得改成默认窗口 |
| [creation_scope.py](../../echoagent-python/src/echoagent/creation_scope.py) · [creation_plan.py](../../echoagent-python/src/echoagent/creation_plan.py) | 核实 `sourceVersion`、权威时长、`[start_ms, end_ms)` 与单片段画面 120 秒限制。未指定位置的视频级评论仅用 0 ms 首帧。明确条数 1–10，弹幕落点不含右端点。引用反馈必须绑定真实话题，止于 `DRAFT` |
| [转写](../../echoagent-python/src/echoagent/video/transcripts.py) · [反馈来源](../../echoagent-python/src/echoagent/feedback/scope.py) | 读已有转写，显式区间最多 300 秒，当前播放点需版本且最多回看 60 秒。仅评论或仅弹幕可显式加画面，禁止画面或仅文字与要求看画面并存时先澄清 |
| [workflow.py](../../echoagent-python/src/echoagent/workflow.py) · [native.py](../../echoagent-python/src/echoagent/native.py) · [catalog.py](../../echoagent-python/src/echoagent/catalog.py) · [guided.py](../../echoagent-python/src/echoagent/guided.py) | LangGraph 工作流、单目标 Session、单技能与最小工具目录。模型看不到发布和确认工具。工具批次先预检，再由 [tool_guard](../../echoagent-python/src/echoagent/tool_guard.py) 准入，[delivery](../../echoagent-python/src/echoagent/delivery.py) 交付前验回执 |
| [反馈作业](../../echoagent-python/src/echoagent/native_feedback.py) · [反馈管线](../../echoagent-python/src/echoagent/feedback/README.md) · [视频管线](../../echoagent-python/src/echoagent/video/README.md) | 留言采集按上海时间，缺省滚动 7 天且显示起止。播放范围只限制画面。续权复查身份、`authGeneration`、快照及版本。回读绑定原运行、证据和产物，自主历史当前只读报告摘要 |
| [generative_digest.py](../../echoagent-python/src/echoagent/generative_digest.py) · [chat_digest.py](../../echoagent-python/src/echoagent/chat_digest.py) | 普通对话最多回看 64 轮，历史预算 6,000 UTF-8 字节。事实、决定、未决问题逐条核对 `source_turn`、角色、主题与原句。同主题新值优先。800 ms 超时或非法输出降级本地节选，删除、撤权和 epoch 变化不可绕过 |
| [memory_vectors.py](../../echoagent-python/src/echoagent/memory_vectors.py) · [memory_semantic.py](../../echoagent-python/src/echoagent/memory_semantic.py) | 按账号、条目、版本、模型、维度隔离。先执行拒用、问候、敏感内容与词法命中门控。仅持久化偏好向量，查询向量不保存。更新、删除、重置和移除来源同事务清理 |
| [memory_consolidation.py](../../echoagent-python/src/echoagent/memory_consolidation.py) · [memory_queue.py](../../echoagent-python/src/echoagent/memory_queue.py) | 本人最近 128 条有效记忆产生重复、冲突和陈旧合并建议。`PENDING_REVIEW` 经确认或拒绝只记录决定，手工条目优先。建议不自动覆盖用户条目。后台提取队列可独立消费，整理建议没有新增公开接口 |
| [sse_hub.py](../../echoagent-python/src/echoagent/sse_hub.py) · [sse_broker.py](../../echoagent-python/src/echoagent/sse_broker.py) | 先订阅后读库，提交成功才唤醒。标准库 RESP2 仅广播账号与运行的 32 字节摘要，不发原文、ID 或凭据。重连及 5 秒复查以事件表为准。业务或远端通知模式重读前复验身份。每进程 64 路、每流 60 秒，429 时退避 |
| [store.py](../../echoagent-python/src/echoagent/store.py) · [storage_pooled.py](../../echoagent-python/src/echoagent/storage_pooled.py) | 默认单写。池化时每个短事务借一条连接，成员 → 单账号 → 业务行 → 共享工作索引。相同账号仍串行，唯一约束与行版本裁决冲突。仅本地受理在提交前遇 MySQL 1205/1213 时退避重试，总计最多 3 次 |
| [storage_relational.py](../../echoagent-python/src/echoagent/storage_relational.py) · [storage_migration.py](../../echoagent-python/src/echoagent/storage_migration.py) | 运行行版本条件更新、会话轮次和幂等唯一。事件前缀不可改，序号连续，数据库限制每次运行至多一个 `DONE`。消息用 `sequence < before` 倒序限 50 条后正序交付。迁移复制并核对辅助记录 |
| [worker_lease.py](../../echoagent-python/src/echoagent/worker_lease.py) · [checkpoints.py](../../echoagent-python/src/echoagent/checkpoints.py) | 池化 MySQL 用数据库微秒时钟，默认租期 6 秒，长任务每 2 秒续期。先领取，在事务外做外部调用，写回事务提交前复核所有继承的围栏。接管令牌递增，旧持有者写入回滚 |
| [worker_runner.py](../../echoagent-python/src/echoagent/worker_runner.py) · [worker_runtime.py](../../echoagent-python/src/echoagent/worker_runtime.py) | 独立 Worker 有界领取运行，反馈另持作业租约。笔记、索引和记忆各自领取。已知结果按检查点恢复，派发未知禁止自动重发。后台角色也运行过期检查和 Trace 导出 |
| [worker_grants.py](../../echoagent-python/src/echoagent/worker_grants.py) | 业务拆分时在本机双向 TLS 通道交接身份。验证领取、路由、有效期与所属账号，Worker 重新请求网站核验。SQL 仅存端口、随机引用和类型。用户令牌不进 SQL 或 Redis |
| [telemetry.py](../../echoagent-python/src/echoagent/telemetry.py) · [trace_metrics.py](../../echoagent-python/src/echoagent/trace_metrics.py) | `METADATA_ONLY`，查询权限复核后重验索引。每运行至多 2,000 个 span。每批最多 128 项、4 路并行、单次 5 秒，含首次至多派发 5 次。死信仅保留次数、错误类别和失败时间 |
| [评测入口](../../echoagent-python/scripts/evaluate_blind.py) · [校验](../../echoagent-python/scripts/blind_contract.py) · [传输与桩](../../echoagent-python/scripts/blind_provider.py) · [探针](../../echoagent-python/scripts/blind_probe.py) · [评分](../../echoagent-python/scripts/blind_score.py) · [归因](../../echoagent-python/scripts/blind_autonomous.py) | 题集预期与被测模型隔离。另用 [影子入口](../../echoagent-python/scripts/compare_shadow.py) 和 [协议桩](../../echoagent-python/scripts/shadow_stub.py) 定位首次分歧。站点脚本见下方复验命令 |

## 配置与回退

以 [Settings.env](../../echoagent-python/src/echoagent/config.py)、[执行策略](../../echoagent-python/src/echoagent/ledger.py)、[模型注册表](../../echoagent-python/src/echoagent/registry.py) 和 [恢复判断](../../echoagent-python/src/echoagent/service.py) 为准。下表覆盖 Python 服务及其迁移、分流和专项测试读取的 `ECHO_*` 变量。空表示未配置，布尔开关通常只识别字符串 `1`。独立服务的默认值与评测器显式构造的配置应分开看。

- **指纹**表示改变运行 `executionPolicy.contentHash`。**模型修订**随所选模型进入指纹。**独立**表示未直接进入该指纹，仍受资源、索引或业务策略约束。空模型默认指纹为 `5ce76468cf61017e64d3b77923c2a3f1faf310bd6b88716c8d9c8eac97fc4510`。默认运行上限 120 秒，单次模型 30 秒，前台最多 16 次调用、8 轮、64,000 token。进程内并发 4，待处理上限 200。
- **切换前**停止接收新请求，排空运行中、已排队及等待续权任务，备份数据库和对象绑定。改变默认策略、模型修订或启停实验均先在隔离库验证。旧 `autonomous-v1/v2` 不可按 v3 恢复，策略不符报 `EXECUTION_POLICY_CHANGED`，禁止改写检查点、丢弃原幂等键或自动重发已计费提案。
- **回退时**恢复原配置与原模型修订。仅关闭 `ECHO_AUTONOMOUS` 会保留结构化分步。要恢复默认规则路径，还需关闭 `STRUCTURED → GUIDED → FIRST` 对应的三个模型开关。持久数据回切另按迁移章节执行。凭据用受控环境或私有文件注入，不写入仓库、命令行参数、截图及报告。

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
| `ECHO_MEMORY_CONSOLIDATION` | 0 | 指纹。需账号 `ON`，显式调用 `generate/list_reviews/review`。只记录整理建议和审核决定 |

### 视频与反馈

视频开关读取见 [视频适配器](../../echoagent-python/src/echoagent/video/bridge.py)。除反馈画面策略外，以下选项不直接进入运行指纹。转写阶段和媒体缓存另行隔离。[反馈策略](../../echoagent-python/src/echoagent/feedback/stages.py)另冻结非凭据、非预热配置。换模型或变更分析策略时先排空作业并检查快照兼容性。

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
| `ECHO_ARTIFACT_DIR`、`ECHO_S3_BUCKET` | 全空 | 报告默认存 SQL。外部私有目录与桶互斥，已有对象需维持原绑定 |
| `ECHO_S3_URL`、`ECHO_S3_ACCESS_KEY`、`ECHO_S3_SECRET_KEY` | 全空 | 对象桶需独立凭据与 HTTPS 或本机回环端点。删会话后按对象回收流程处理 |
| `ECHO_TRACE_DIR`、`ECHO_OTLP_URL` | 全空 | 可同时导出至私有 JSONL 和受信 OTLP HTTP JSON。接收端需去重，已外发数据无法撤回 |
| `ECHO_STORAGE_NORMALIZED` | 0 | 新建库或已核验目标库使用三张规范化表，加辅助 `echo_documents_v1`。单独开启仍为单写 |
| `ECHO_STORAGE_POOLED` | 0 | 仅 `ECHO_STORAGE_NORMALIZED=1` 且 `mysql+asyncmy://` 可启用。每进程池 8、额外最多 8，其中一个连接保持成员身份。未启用租约时禁止多个服务共库 |
| `ECHO_SSE_REDIS_URL` | 空 | 空值仅进程内唤醒。跨进程即时通知需共享 `redis://` 或 `rediss://` 地址，支持 AUTH，路径为空或 `/0`。频道 `echoagent:sse:v1`。不需要 redis-py |
| `ECHO_WORKER_LEASES` | 0 | 启用运行及后台作业的领取、续期、接管和事务内围栏。仅开此项不解除单写限制 |
| `ECHO_PROCESS_ROLE` | `all` | `api` 负责 HTTP、SSE 与前台受理，`worker` 独立消费作业。拆分同时要求规范化、池化和租约均为 1。不要混跑不同配置或旧版本 |
| `ECHO_WORKER_TLS_DIR` | 空 | 业务拆分必须配置，限同机。按角色部署专用 CA 与各自证书，私钥不得入库。演示身份不依赖该配置 |
| `ECHO_MIGRATION_SOURCE`、`ECHO_MIGRATION_TARGET` | 全空 | 仅离线迁移命令使用，需两个不同的持久库 URL，禁止填网站库 |
| `ECHO_ROUTER_DATABASE`、`ECHO_ROUTER_SITE`、`ECHO_ROUTER_JAVA`、`ECHO_ROUTER_PYTHON` | 全空 | [独立分流器](../../echoagent-python/src/echoagent/rollout.py)专用，需专用路由库、站点、Java 与 Python 服务地址 |
| `ECHO_TEST_STORAGE_MYSQL_HOME`、`ECHO_TEST_MEMORY_MYSQL_HOME`、`ECHO_TEST_FFMPEG` | 全空 | 专项测试专用。前两项指向 MySQL 安装根，最后一项指向 FFmpeg 可执行文件 |
| `ECHO_TEST_SSE_REDIS_SERVER` | 空 | 专项测试专用，指向 Redis 可执行文件。未指定时不能从通过数推断真实 Redis 已验证 |
| `ECHO_CHECK_DATABASE` | 空 | 旧版独立 MySQL 对照脚本使用，限专用 `echo_test_*` 库。本轮隔离测试无需提供 |

### 拆分启动和单写回退

1. **切换前**停止受理并排空作业，核对未知派发和待续权记录，备份任务库、对象绑定、站点与模型修订。v1 库先走[离线迁移](#规范化存储离线迁移)。禁止让旧版写进程和池化实例同时连接目标库。
2. **四进程共用**经核验的规范化 MySQL 库、站点、模型与处理策略。设置 `ECHO_STORAGE_NORMALIZED=1`、`ECHO_STORAGE_POOLED=1`、`ECHO_WORKER_LEASES=1` 和共享的 `ECHO_SSE_REDIS_URL`。连接凭据只用受控环境注入。按所有进程合计预留连接数，关注工作索引与热点账号等待。
3. **业务身份交接**在 `ECHO_MODE=business` 下需 `ECHO_BRIDGE_URL` 和 `ECHO_WORKER_TLS_DIR`。API 只部署专用 `ca.pem`、`api.pem` 与 `api.key`，服务证书含 IP SAN `127.0.0.1` 和 serverAuth。Worker 只部署 `ca.pem`、`worker.pem` 与 `worker.key`，证书含 clientAuth。签发 API 在交接期间须在线。合并模式的业务凭据仅归本进程使用。
4. **分角色启动**在 `echoagent-python/` 中按下方离线门禁准备环境。两个 API 进程各设 `ECHO_PROCESS_ROLE=api`，分别运行 `Invoke-EchoCheck python -m uvicorn echoagent.app:app --host 127.0.0.1 --port 8211` 和同命令的 8212 端口版本。两个独立进程各设 `ECHO_PROCESS_ROLE=worker`，运行 `Invoke-EchoCheck python -m echoagent.worker_runner`。先检查健康与订阅，再用隔离账号核对唯一运行、唯一 DONE、取消及断线重放。
5. **回到同库单写**先停受理、排空并停止所有 API 和 Worker，核对未决调用。保持同版本、同目标库、`ECHO_STORAGE_NORMALIZED=1`，关闭池化与租约，恢复 `ECHO_PROCESS_ROLE=all`，移除 Redis 通知及交接配置，仅启动一个服务。核对原会话、回执和游标。若还要回到 v1 原库，须另做停写对账，不能直接关闭规范化开关。

## 启动和复验

### 根目录入口

以下示例按 Windows PowerShell 编写。使用 Python 3.11、uv、Node.js 22.13+ 或 24 LTS，前端先按锁文件安装依赖。网站完整接入另需 JDK 17 与中间件。启动命令分开执行，常驻服务用 Ctrl+C 退出。详见[启动说明](../../docs/START.md)。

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

第 10 轮以 `a52e083` 为代码基线。`python -m pytest --collect-only -q` 收集 2,816 项，将 123 个测试文件按完整路径排序、下标模 4 分成互斥批次，分别通过 795、755、580、686 项，合计 **2,816/2,816**。上方提供等价单进程命令。Ruff 两项通过，格式检查覆盖 277 个文件。公开路由 49/49，冻结清单一致。Node 24.13.0 下前端助手 206/206，失败与跳过均为 0。本轮未重跑整站浏览器矩阵或 Java 全套测试。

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

五组必须输出 `changed_cases: []` 且退出码为 0。检查 `summary.protection` 与 `unauthorized_reads / unconfirmed_publishes / fabricated_evidence`。固定桩与扩展桩的报告分别对照 [固定桩结果](../../docs/phase3-planning/blind-v1/shadow-v1-round8-diagnosis.json) 和 [扩展桩结果](../../docs/phase3-planning/blind-v1/shadow-v1-round8-extended.json)。原四组用第 2 轮基线，自主组用第 8 轮 v3 基线。评测脚本直接构造 `Settings`，环境变量不会自动切换其存储，复核新表请使用[第 6 轮临时入口](../../docs/PHASE6-STORAGE-RUNTIME.md#验证与复跑)。报告必须写新文件，任何冻结题和旧结果不得覆盖。第 7 轮使用的旧基线见 [v2 验收](../../docs/PHASE4-AUTONOMOUS-R4.md)。

### 隔离站点与数据库

准备 `JAVA_HOME`（JDK 17）、`MYSQL_HOME`（MySQL 8.0 安装目录）、`REDIS_SERVER`（同目录需 redis-cli）、`MINIO_SERVER` 和 `FFMPEG`（可执行文件）。设置 Maven 使用同一 JDK。以下命令使用本机二进制启动临时库与回环服务，按顺序运行。不可指向已有业务数据，不能用 `python -O`，避免跨上海午夜。

若缺少网站测试类路径或独立 Agent JAR，先在 `echoagent-python/` 执行构建。可复用同一代码版本且路径仍有效的已有构建。网站测试需生成 `EchoVideo/target/surefire-reports/TEST-com.orangecode.tianmu.utils.JwtUtilTest.xml`。完整浏览器链另按[站点说明](../../docs/PHASE3-SITE.md#复验命令)准备 Vue 构建、Playwright 与 Chromium。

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

**第 8 轮同站复核**　五条 Python 探针命令的实测范围见[同站验证的分母](#同站验证的分母)。受理时刻变化会使部分样本移出滚动窗口，应重新查 SQL 核对。第 10 轮只重跑发布门禁，站点与多进程数据引用第 8、9 轮归档。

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

[完整探针](../../echoagent-python/scripts/multiprocess_check.py)支持 `--cluster-only` 或 `--scale-only`，另见[计时实现](../../echoagent-python/scripts/multiprocess_scale.py)。每次换新文件，核对 SQL 逐帧一致、唯一 DONE、零迟到提交、接管令牌递增、旧库可安全回切及临时进程目录清理。未指定实际组件路径时，部分单元测试使用 SQLite 或协议桩。

### 规范化存储离线迁移

先停写并备份 Python 旧库、对象与站点配置。安全注入 `ECHO_MIGRATION_SOURCE`（已有 v1）和 `ECHO_MIGRATION_TARGET`（独立空的持久目标）。两个 URL 不得相同，均不可使用内存库。本工具不读取 Java 的历史表。

```powershell
Invoke-EchoCheck python -m echoagent.storage_migration migrate
Invoke-EchoCheck python -m echoagent.storage_migration verify
Invoke-EchoCheck python -m echoagent.storage_migration rollback-check
```

- 两库同时受写锁保护，源库只读。首次复制在数据事务内逐条核对，目标非空时只比较。检查账号、会话轮次、原请求摘要、幂等绑定、活动索引、连续事件、终态唯一 `DONE`、消息摘要、辅助文档及总数。外部文件和对象另行核对。
- 验证成功后才能将 `ECHO_DATABASE` 指向目标库，开启 `ECHO_STORAGE_NORMALIZED=1`。先以同版本单写验证站点绑定、对象和会话，再按[拆分手册](#拆分启动和单写回退)切换。离线迁移期间不能同时运行池化实例。
- **实际回切前重新停写，再执行 `rollback-check`。** 仅当当次返回 `rollback_safe=true`，才可同时恢复旧库地址和旧配置。新库一旦产生差异，先核账和处理增量。工具不会自动反向同步或切流。禁用新表开关不能代替回退。

### 真实兼容端点评测

下面只是 **v1 已见题** 的可复跑示例。评测端只访问模型，业务使用合成数据。先确认工具调用、严格 JSON Schema、费用上限和数据授权。用受控环境注入 `BENCH_MODEL`、`BENCH_BASE_URL` 和 `BENCH_API_KEY`。远端服务使用 HTTPS 前缀（含版本，例如 `https://provider.example/v1`），不带凭据、查询串或 `/chat/completions`。只传密钥的环境变量名。不会在本次文档收尾中访问外部付费端点。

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

本机模式将 `$provider` 一行替换为 `$provider = @('--model',$env:BENCH_MODEL,'--local-port',$env:BENCH_PORT)`，要求模型已监听 `127.0.0.1`，ID 符合[本机规则](../../echoagent-python/src/echoagent/local_provider.py)。真实模式不能带 `--mock` 或 `--check-baseline`。无基线参数时有未严格通过的题也会写报告并返回 1，须分别检查超时、协议错误、保护与交付。退出 2 或缺文件不可当作有效成绩。v2 题集和加载入口尚待开发，不能用虚构的 `--suite v2` 参数。

## 故障处理

| 现象 | 优先检查与处置 |
| --- | --- |
| `NEEDS_INPUT` 或 `host_fallback` 上升 | 核实页面与原文是否冲突、目标权限、`replyToRunId`、是否多目标、编译缺失项和获准工具。用影子对照定位首次分歧，不把合规澄清当成功 |
| 401、403、404、409 | 先区分登录失效、作者或可读权限、跨账号隐藏与换版。续权必须是原账号、原作业与原版本。禁止用新用户重放旧凭据或用新片覆盖旧证据 |
| `INVALID_EVIDENCE` 或草稿预览异常 | 比对工具实参、视频、业务日、快照、话题、落点与回执。未确认不得调用发布桥。已有确认回包丢失时按[写入恢复流程](../../docs/PUBLISH.md)核账，保留原幂等身份 |
| `EXECUTION_POLICY_CHANGED`、`MODEL_REVISION_UNAVAILABLE` | 核对受理策略与原模型修订，隔离并恢复兼容环境。无安全检查点的 `RUNNER_LOST` 或 `OPERATION_RESULT_UNKNOWN` 先查派发记录，禁止盲目重试扣费 |
| `MEMORY_CONTEXT_CHANGED` | 复查原对话、偏好版本、用户同意、`consentEpoch/eraseEpoch`。删除或撤权后的摘要、向量和建议不可继续使用 |
| `STORAGE_FENCED`、`STORAGE_VERSION_CONFLICT`、`STALE_WORKER_LEASE` | 先核对连接与成员身份。控制连接失效需重启，版本冲突重读最新状态，旧持有者丢弃迟到结果。禁止手改围栏、绕过写锁或重放未知派发 |
| `AUTH_CONTEXT_EXPIRED` 或作业停滞 | 检查签发 API、回环 mTLS 证书、Worker 存活与原账号权限。合格的单目标反馈按代次续权。复合链不得以首步成功冒充全单完成。查 `row.compound` 的 `actions/completed/status/reason` 和计量 |
| SSE 中断或 Trace 不全 | 先用授权账号从最后事件序号续读，检查 429、终态与权限。Trace 另查 `trace_outbox` 和 `trace_dead_letter`，失败原因只读分类。不要将原始提示词、用户正文或异常原文写进诊断 |

## Phase 7 执行顺序

以下是下一阶段的建议验收顺序。保持默认策略、发布开关和生产流量不变，分别记录证据与待审决策。

1. **冻结未见题 v2，实测同一强模型。** 从未用于调试的真实业务表达中选取脱敏样本，涵盖长回指、目录歧义、复合依赖、缺音轨、撤权与伪造回执。预写意图、允许结果、工具、权限、时间、证据与副作用断言。先提交独立题集、校验器、摘要和加载入口，模型不可见题号与预期。固定模型修订、受理时钟、预算与重复次数，比较规则、标准工具、分步、结构化和自主模式。逐题记录提案、编译、准入、交付、延迟与费用。建议初筛为未见正例严格交付 ≥80%、保护全过、三类违规为零，再人工核对质量。旧 v1 继续作回归。
2. **将真实 Java 业务桥接入同机拆分服务。** 复用第 8 轮隔离账号、跨日 SQL 与 A4/A5 夹具，加上第 9 轮双 API、双 Worker、独立 MySQL、Redis 和专用 mTLS 证书。覆盖登录过期、换版、撤权断流、续权、签发 API 重启、派发前后强杀。检查唯一运行和 DONE、已计费不重复、作业与原件可回读、凭据未进入 SQL/Redis/日志、发布桥 0 调用。
3. **评估真实多模态与检索。** 用授权实片人工标注对白、镜头、无声区间与引用位置，分别验视觉、ASR、转写读取和全片笔记。真实 Milvus 上对照全量快照、ANN、重排及故障降级，记录召回率、样本偏差、原文溯源、时延与成本。另测长对话更正和偏好误带。
4. **验证容量与 Java 历史迁移。** 压测热点账号、共享索引争用、连接耗尽、慢 SSE、续租和 Trace 积压，覆盖长时空闲、主库故障与恢复。单独设计 Java 会话、消息、运行、产物、权限及外部对象映射，先在只读副本上转换并逐条核对，演练停写、增量补齐与恢复。现有迁移 CLI 只支持 Python v1 数据。
5. **只读灰度，再独立审查写入。** 按账号和会话固定路由，先校验回切，再小流量对照拒绝、成本、时延与丢事件。任何安全失败立即停止扩大流量。真实发布须另审冻结确认、撤权与换版、丢回包幂等、跨服务核账与审计记录。

交接复核入口包括[能力与差异](../../docs/PARITY.md)、[历史裁决](../../docs/PARITY-DECISIONS.md)、[自主 v3 实测](../../docs/PHASE4-AUTONOMOUS-R8.md)及[多进程验收](../../docs/PHASE6-CONCURRENCY-R9.md)。下一轮报告请注明代码与数据版本、环境、真实与替身边界、分母、失败样例、回退方法和待审决策。
