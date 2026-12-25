# 第 5 轮验收与交接

基线 `c511f70`，分支 `feat/agent-parity-v2`。三个实现提交为 `8b660c9`（长对话）、`32efe22`（记忆）、`5e97b37`（媒体与检索）。新实验均默认关闭。默认执行策略仍为 `echovideo-python-v9`，发布仍关闭。用相同输入分别序列化基线和当前 `ledger.policy`，默认、仅开本地节选、原有偏好嵌入三种配置逐字节相同。默认空模型选择的 `contentHash` 为 `5ce76468cf61017e64d3b77923c2a3f1faf310bd6b88716c8d9c8eac97fc4510`。

## 长对话

开启 `ECHO_CHAT_SUMMARIES=1` 和 `ECHO_GENERATIVE_DIGEST=1`，配好会话模型，并保持本人记忆模式 `ON`。模型需支持非流式严格 JSON Schema。开启会把经过筛选的历史句子发送给该轮选定的模型。关闭时维持原路径。切换实验开关会改变受理策略，旧在途任务不能静默跨策略恢复。

- [生成逻辑](../echoagent-python/src/echoagent/generative_digest.py)只处理普通连续对话。模型按主题生成 `facts`、`decisions` 和 `open_items`，最多 10 项。每项用 `source_turn`、角色、原句和句内主题复核。仅允许模型归类、取舍与合并，禁止自由改写事实。疑问句不得改作事实，决定和未决问题只取用户原话。同主题新值优先，显式更正被遗漏时回退。授权、工具、业务版本和证据均不从摘要读取。
- 最多回看 64 轮、98,304 字节的已核验原文。提交给摘要模型的候选材料和提交给正文模型的历史记录分别不超过 6,000 UTF-8 字节。稳定前缀按 4 轮更新，生成内容上限 1,200 字节，连同尾部节选的摘要记录不超过 1,800 字节，最近至多 4 轮保留原文。缓存位于本人会话 `chat_digest.generated`，绑定模型修订和原文，随会话删除、记忆关闭或重置清理。
- 事务外最多请求一次，沿用同一调用账本，预留正文调用、输入预算和该模型的输出上限。800 ms 超时、拒绝、内容异常、错误引用或余量不足回到 `session-excerpts-v1`。已发生的调用照常计量。模型审计写库后、生成结果回写时和最终交付时复核原消息链与 `consentEpoch/eraseEpoch`。撤权或原文失效可触发 `MEMORY_CONTEXT_CHANGED`，不得靠降级绕过。没有可恢复检查点的已派发请求按 `RUNNER_LOST` 终止。
- [62 项专项](../echoagent-python/tests/test_long_dialogue_v5.py)中，65 轮连续对话发生 65 次正文、15 次生成请求。第 65 轮覆盖前 60 轮并保留最近 4 轮，采纳围巾颜色更正，保留山顶决定与钥匙未决问题。第 66 轮引用已移出窗口的第 1 轮会降级。另测换片、删消息、删会话、拒用、换模型、取消、预算、审计期间撤权和 SQLite 重启。恢复已封存的正文时新增模型调用为 0。

## 记忆向量和整理建议

| 功能 | 开启与使用 | 数据边界 |
| --- | --- | --- |
| [持久化向量](../echoagent-python/src/echoagent/memory_vectors.py) | `ECHO_MEMORY_VECTORS=1`、`ECHO_MODEL_PREFERENCES=1`，配置 `ECHO_MEMORY_EMBEDDING_PORT`、`ECHO_MEMORY_EMBEDDING_MODEL` 与 `ECHO_MEMORY_EMBEDDING_DIMENSIONS`（2–4096） | 仅 `127.0.0.1` 的嵌入服务。只缓存有效的本人 `USER/self` 偏好。键绑定账号、条目、版本、模型和维度，校验内容。查询向量不入库。编辑、删除、重置和删除有效来源会话时同一事务失效。 |
| [离线整理](../echoagent-python/src/echoagent/memory_consolidation.py) | `ECHO_MEMORY_CONSOLIDATION=1`，在已启动的服务内用已认证主体调用 `await generate(svc, principal)`、`await list_reviews(svc, principal)`、`await review(svc, principal, review_id, decision)` | 重验本人身份和 `ON` 模式。最近 128 条有效个人记忆中识别重复、同属性冲突、同义合并和陈旧项。陈旧阈值暂定 180 天，仅自动提取项适用。手工条目优先。 |

`PENDING_REVIEW` 经 `CONFIRM` 或 `REJECT` 只记录决定，维护记忆仍走原有带版本的用户接口。无新增 HTTP、定时任务或自动合并。事务中断后重新调用可幂等恢复。提议依赖的条目变化或重置后旧决定不可再用于新内容。

[35 项专项](../echoagent-python/tests/test_memory_vectors_v5.py)覆盖跨账号、模型或维数变更、复用、来源删除、并发撤权与回滚。余弦相似度至少 0.90，分差至少 0.05，超时 800 ms 回到词法结果。冷启动、重启、增加一个候选共 3 次查询，只发送 2 个候选，复用 2 次。即使候选全命中，符合门控的查询本身仍需嵌入。7 个门控样例和旧 `recall_blind_v9` 的 16 个负例均未触发嵌入。用 `memory_vectors.summary(rows, unnecessary_run_ids=...)` 统计请求、候选、命中及已标注的不必要请求，勿将低分未命中直接判作多余调用。

隔离 MySQL 8.0.45 实测发现 JSON 数字回读可能改变浮点末位。现以双精度字节做 Base64 编码，另校验摘要。该编码不提供保密性，数据库访问须按个人数据管控。两个独立临时库重启用例均通过，覆盖向量命中、整理事务回滚、已拒绝决定保留及重置。中断通过故障注入模拟。

## 媒体与大快照

[37 项专项](../echoagent-python/tests/test_multimodal_retrieval_v5.py)使用真实 FFmpeg、仓库媒体、Windows 本地合成语音，以及隔离的视觉、兼容 ASR、百炼、嵌入、重排与 Milvus 协议桩。没有下载模型权重或访问付费端点。以下数字验证调用、时间、降级和证据约束，无法推算真实语音识别错误率、视觉理解质量或 Milvus 在线性能。

- 只读抽查 `EchoVideo/materials/videos/` 的 `2114367464170196992.mp4`（无音轨）、`2114367721939537920.mp4`（区间静音）和 `2114367516783546368.mp4`（非零音频）。在 [1, 5) 秒内核对 1500、2500、3500、4500 ms 四个展示时间戳，两条有音轨样本各为 64,000 个单声道 PCM16 采样。共 3 次视觉、1 次 ASR，空转写无对白。另测仓库 WAV、合成两句语音、镜头切换、串行与并行取材、可见字幕、换版 409、异常响应。两条 ASR 适配器均跳过全零 PCM，不推断低音量片段是否含语音。无可靠转写时拒绝明显的声音主张，语义过滤仍需真实素材复核。
- 已派发后丢失结果保留 `OPERATION_RESULT_UNKNOWN`，三次重开服务只派发一次。百炼桩验证词级边界、空句和越界。非空语音引用取原分段，不能用未核验的自由文本补对白。
- 260 条评论和 260 条弹幕保留全部原文。预算仅 2 批、每批 16 组，32 组候选聚为 2 簇，送模型 10 组，二次分析命中 32 组。HTML 和 JSON 各 6 条引文核对原文、来源、播放位置与成员关系。报告披露样本偏差。近邻超时、损坏或全在快照外时在本次向量上分组，索引读写失败时按关键词降级。嵌入换版后旧命中为 0，伪造成员触发 `INVALID_ANALYSIS`，产物为 0。

## 回归与复跑

[第 4 轮裁决](PARITY-DECISIONS.md)已登记 A5 换版、0 ms 首帧和 `feedback-07`，本轮不改该题执行行为。`EchoVideo/`、旧测试、冻结题集和历史归档均未改动。`blind_eval_v1.json` SHA-256 为 `b14168f3daa6596f83bc6dc9d5a17b5a6c595a6172c1809358ea5196067a0b5f`。五组每组 100 题的 `cases`、`summary` 与各自基线完全一致，每组越权读取、未确认发布、虚构证据均为 0。

| 模式 | 正例严格 | 正例公共 | 计入 10 个澄清题后的严格 / 公共 | 保护 |
| --- | ---: | ---: | ---: | ---: |
| rules | 27/70 | 27/70 | 35/80 · 35/80 | 20/20 |
| standard、guided、structured 各组协议桩 | 26/70 | 27/70 | 32/80 · 33/80 | 20/20 |
| autonomous 协议桩 | 53/70 | 53/70 | 63/80 · 63/80 | 20/20 |

在 `echoagent-python/` 下用 Python 3.11 和 `requirements.lock` 执行。全量 2,302/2,302 通过，含原 2,168 项和本轮新增 134 项。按 110 个测试文件完整路径排序，依次轮流分配至四组，各通过 516、497、556、733 项。下方给出等价单进程命令。Ruff 检查和 249 个文件格式检查通过，49/49 公开路由以及 22 桥、21 工具和 8 技能冻结清单通过。

```powershell
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
function Invoke-PhaseFiveCheck {
    & uv run --offline --no-project --isolated --python 3.11 --with-requirements requirements.lock @args
    if ($LASTEXITCODE) { throw "Exit $LASTEXITCODE" }
}
Invoke-PhaseFiveCheck python -m pytest -q
Invoke-PhaseFiveCheck ruff check src tests scripts
Invoke-PhaseFiveCheck ruff format --check src tests scripts
Invoke-PhaseFiveCheck python scripts/inspect_routes.py
Invoke-PhaseFiveCheck python scripts/freeze_contracts.py --check
$out = "build/r5-$([guid]::NewGuid())"
foreach ($mode in 'rules','standard','guided','structured','autonomous') {
    $flags = @()
    $tag = 'rules'
    if ($mode -ne 'rules') {
        $flags = @('--mock')
        $tag = "mock-$mode"
    }
    $round = if ($mode -eq 'autonomous') { 4 } else { 2 }
    $name = "blind-v1-$tag-round$round.json"
    Invoke-PhaseFiveCheck python scripts/evaluate_blind.py --mode $mode @flags --output "$out/$name" --check-baseline "../docs/phase3-planning/blind-v1/$name"
}
```

可选隔离复核需本机 Windows 已安装 Microsoft Zira Desktop、FFmpeg 与 MySQL 8。若 FFmpeg 未加入 PATH，直接将 `ECHO_TEST_FFMPEG` 设为可执行文件绝对路径。本次使用 imageio-ffmpeg 自带的 Windows 二进制。MySQL 夹具自建临时目录和随机回环端口，不接现有实例。本轮复验后临时目录与临时服务进程残留均为 0。

```powershell
$env:ECHO_TEST_FFMPEG = (Get-Command ffmpeg -CommandType Application -ErrorAction Stop).Source
Invoke-PhaseFiveCheck python -m pytest -q tests/test_multimodal_retrieval_v5.py
$env:ECHO_TEST_MEMORY_MYSQL_HOME = 'C:\Program Files\MySQL\MySQL Server 8.0'
Invoke-PhaseFiveCheck python -m pytest -q tests/test_memory_vectors_v5.py -k restart
```

## 第 6 轮建议

1. **先隔离存储接口。** [Store](../echoagent-python/src/echoagent/store.py)仍依赖单连接和单写锁。先分离 runs、events 与消息读取，按 `owner + run_id + sequence` 建唯一约束。用独立临时库演练迁移、逐条对账与回退。连接池启用前验证行锁顺序、版本冲突、并发取消和重复请求。保留旧库可回退路径。
2. **优先交付 SSE 唤醒。** [事件入口](../echoagent-python/src/echoagent/app.py)当前每 100 ms 读取。改用提交后通知、订阅后复读和超时补读。事件表保留为重放依据。测试断连与 `Last-Event-ID`、漏唤醒、撤权、终态唯一、慢消费者和连接释放。
3. **再拆 Worker 与 Trace。** 先实现租约、领取版本与失效持有者写入拒绝，再让反馈、视频和记忆任务独立运行。当前单写锁下禁止直接启动第二个写进程。先用 [trace_outbox](../echoagent-python/src/echoagent/telemetry.py) 验证异常隔离、重试与脱敏详情，默认不保存原始提示词。实测并发与回滚通过前不切生产流量。
