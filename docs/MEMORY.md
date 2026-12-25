# 个人记忆接口的兼容性与验证

**第九轮**　[偏好召回与独立样本验证](ROUND9-RECALL.md)区分漏召回、错误带入和主动拒用，记录哪些问法仍会遗漏。向量服务继续按需启用。

**第八轮**　[偏好选择与独立盲测](ROUND8-RECALL.md)覆盖直接词项、完整问题向量和可选主题复核。显式拒用或指定唯一依据时先跳过检索。实验开关 `ECHO_MEMORY_EMBEDDING_VERIFY_TOPIC=1` 可能将提取的主题作为同批次的额外文本发送到已配置的本机服务。默认关闭。

**2026-12-25 补充**　[本轮修复](ROUND7-INTEGRATION.md)会在检索前识别本次拒用，保存补答可以取消。队列在交付事务内复核模式和版本。视频级偏好授权沿历史副本传播。旧副本缺少引用范围时，会复核同会话此前最多 50 轮的相关偏好。前序更长、记录缺失或已撤权时拒绝回读。

2026-12-24 复核。上游为 EchoVideo `a9fefd4956`。基线来自 [PersonalMemoryController 的 HTTP 边界](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java)和本机演示账号的接口响应。Python 对应 [memory.py](../echoagent-python/src/echoagent/memory.py)。

## 第七轮增量

**删除会话前请核对记忆来源。** 从本轮开始，聊天中提取的条目跟随最近一次有效声明的会话。删除该会话会一并移除对应条目，旧版本不会恢复。要独立保留内容，可在管理页手工创建或编辑保存。反向操作也有区别，清空记忆会保留已有会话消息。

### 可复现的对话

使用本机演示账号，保持“使用并保存”，无需开启自动整理或配置模型。下列各行可用新账号分别验证。

| 输入与操作 | 应观察的结果 |
| --- | --- |
| “我来自天津大学” → “是” | 无模型时先询问是否保存，确认后仅保存本人的上一条原话。回复“取消”不写入 |
| “请记住我的偏好” → “先举例” → “请记住我的偏好：先讲原理” | 第一轮要求补充，第二轮新增，第三轮在原 ID 上升到版本 2。再说一遍相同偏好不增加版本 |
| 会话 A 发送“请记住我来自天津大学”，会话 B 发送“请记住，我现在转到南开大学了” | 删 A 后新版仍在。再删 B 后该条目消失。若在删 B 前已通过管理页编辑保存，它将保留 |
| 使用 `demo-alice` 发送“请记住我来自天津大学，顺便查询视频1001昨天的弹幕数” | 日指标查询只收到查询子句。成功交付时提交保存作业。改为未授权的 1002 或无效日期时不保存 |
| “请忘记我的学校” | 提示打开记忆管理页核对。需要用户在那里确认具体的修改、删除或清空操作 |

收到 `NEEDS_INPUT` 后，向 `POST /api/agent/runs` 提交下一条消息，沿用 `sessionId`，将待补答的 `runId` 填入 `replyToRunId`。确认只绑定相邻两轮，跨会话、页面上下文、记忆快照或授权变化都会阻止沿用。配置模型后，如果普通对话回复仅是“需要我记住吗？”等简短询问，可在同会话下一轮确认。事实必须来自用户自己的消息。助手推测、含引文的内容或无法确认来源的“是”均不能作为新事实保存。

### 保存与更新规则

可以在同一会话依次说“我来自天津大学”“我喜欢唱歌”“请记住刚才这两条”。前两条均需为连续、可以单独识别的本人声明。无模型时，收到保存询问后可以先补充下一条声明，最后一次批量指令需正确关联待确认的那一轮。只说“是”仍只确认紧邻的一条。

[批量保存](../echoagent-python/tests/test_memory_batch_v7.py)支持指定前 2 至 4 条，按原顺序合并。不同爱好并存，同一可识别属性采用最后的声明。指定“偏好”时所有来源均须是偏好。来源被替换、存在否定或无关内容、跨会话、授权或版本发生变化时，不会从余下内容猜一部分来保存。整组通过校验才可写入，遇到手工冲突则保留原条目。一次批量保存对应一个作业，计数可以大于 1。

[声明解析](../echoagent-python/src/echoagent/memory_learning.py)只为学校、姓名、回答语言、长短、格式和讲解顺序等可明确识别的单值属性建立更新规则。不同爱好和目标可以并存。复合任务只支持显式声明在前、明确的单视频单日弹幕数查询在后，连接词可用“顺便”等。请将其他混合请求拆开提交。

[保存事务](../echoagent-python/src/echoagent/memory_sources.py)校验来源和受理顺序。回答、作业和版本在同一事务提交。通过 `GET /api/agent/runs/{id}/memory-jobs` 的 `decision_counts` 可以区分以下结果。作业成功表示已完成判断，实际变化以该字段为准。

| 决策 | 持久化结果 |
| --- | --- |
| `ADD` | 新增一条永久个人记忆 |
| `SUPERSEDE_AUTO` | 复用提取条目的 ID，版本与序号递增。旧引用变为不可用 |
| `NOOP_DUPLICATE` | 内容或可识别的属性值相同，版本不动。符合写入条件的再次声明会更新来源会话 |
| `CONFLICT` | 多条候选、手工条目、缺少可验证来源的历史条目，或自动提取尝试覆盖主动保存的不同值。保留原条目 |
| `STALE` | 较早受理的声明迟到，保留较新的声明 |

受理后若手工改动相关字段、删除或撤销授权，待提交的主动保存可因 `MEMORY_CONTEXT_CHANGED` 终止。自动整理跳过失效的提取。无法确定字段的手工修改会保守地阻止同类型、同属未识别字段的在途写入。总览没有结果或首条过长时，交付前也会复核快照。

### 普通对话带入哪些偏好

[偏好筛选](../echoagent-python/src/echoagent/memory_recall.py)只处理可用的 `PREFERENCE`，不把个人事实和目标作为偏好发送。默认关闭模型分享。开启后，先匹配独立开关允许的明确 `#主题名#`、当前获授权视频的相关创作问题，最后选择个人通用的回答风格和词语相关偏好。同一范围内按重合词数、序号和 ID 排序。中文按相邻双字、英文按词匹配，可能漏掉近义表达。无页面的“给我些灵感”保留宽泛的个人偏好选择。

偏好去重后最多四条，正文数组的 JSON 总计不超过 4096 个 UTF-8 字节，与[对话历史预算](ROUND7.md#长对话)分开。问候、明确要求不用偏好或检测到敏感信息时跳过筛选。模型请求前及交付前会复验引用。已发出的模型请求无法撤回。

### 可选的本地语义筛选

同时配置 `ECHO_MODEL_PREFERENCES=1`、`ECHO_MEMORY_EMBEDDING_PORT` 和 `ECHO_MEMORY_EMBEDDING_MODEL` 后，[语义筛选](../echoagent-python/src/echoagent/memory_semantic.py)可在词语匹配之后额外补入一条个人偏好。问题与候选偏好会以明文发送到该机器的 `http://127.0.0.1:<port>/v1/embeddings`。请确认该端口属于受信的本地推理进程，且不会转发、记录这些文本。程序不随请求附带网站或文本模型凭据，不使用系统代理或重定向。

只在普通独立问题尚有位置时考虑最多 12 条未匹配的本人通用偏好。跳过带页面、补答、明确追问、问候、拒绝使用记忆和可识别的敏感内容。候选和提问各限 512 个 JSON 字节，整次请求限 8192 字节。向量服务需返回同名模型和一一对应的索引，维度为 2 至 4096。最高余弦相似度默认至少 0.90，有次高分时须领先至少 0.05。超时 800 毫秒、响应超限或不可验证时沿用词语匹配。向量不持久化。最终引用仍受 4 条与 4096 字节的共同限制，进入文本模型前及交付前复验权限和版本。[回环接口测试](../echoagent-python/tests/test_memory_semantic_v7.py)用固定向量验证这些边界。

0.90 是 `ECHO_MEMORY_EMBEDDING_MIN_COSINE` 的默认值，可在 0.5 至 1 之间显式设置。部分定义、起源和发明史问句会跳过兴趣偏好匹配，同时保留回答风格。详见[本机真实向量对照](ROUND7-RECALL.md)。下调阈值可能带入无关的个人信息。

### 后台自动整理

`ECHO_MEMORY_BACKGROUND=1` 不会替用户开启自动整理。只有账号已开启自动提取且处于可写状态时，符合条件的普通对话偏好才会随成功回答在同一事务中登记为 `PENDING`。主动保存不经过队列。默认部署仍在交付时同步处理。

[后台任务](../echoagent-python/src/echoagent/memory_queue.py)约每秒检查一次，每批最多 16 条。同批较晚受理的更正先处理。队列保留来源指纹和索引，正文取自原消息。工作进程在单写者事务内重新检查会话、授权、原文和人工编辑，然后一起提交记忆、作业结果和出队记录。中断时事务回滚，重新开启同一数据库会继续检查，无需再次调用文本模型。关闭后台开关后重启会取消遗留作业。清空记忆或删除来源会话会同时移除对应队列记录。内存 SQLite 只在进程存活期间保留数据。

详见[队列与重启测试](../echoagent-python/tests/test_memory_queue_v7.py)和[第七轮验证记录](ROUND7.md#个人记忆)。

## 第五轮增量

对照 [Java 总览意图测试](../EchoVideo/agent/src/test/java/com/tianmu/agent/memory/MemoryHostTest.java#L13-L36)、[分页与撤权用例](../EchoVideo/agent/src/test/java/com/tianmu/agent/memory/MemoryHostIntegrationTest.java#L38-L59) 和 [Vue 记忆管理界面](../EchoVideo/front/src/components/agent/MemoryManager.vue#L11)，增加了以下可在本机助手复核的行为。Java 测试在这里作为行为依据，本轮验证使用 Python、Vue 和受控模型响应。

| 试用步骤 | 预期结果 |
| --- | --- |
| 保持「使用并保存」，关闭「自动整理对话」。依次发送“请记住我来自天津大学”“请记住我的目标是学好后端”“记住我的偏好：先举例” | 每条请求仅保存本人明确提交的单项事实、目标或偏好。展开“记忆整理”查看新增数量。相同类型和正文的永久个人记忆重复提交时标为重复，不覆盖手工编辑 |
| 发送“你了解我吗”，再问“你记得我的什么偏好？” | 第一次逐条显示本人通用范围内的有效原文，第二次只返回偏好。总览独立于模型授权开关，不调用模型，不拼接推测的身份关系 |
| 添加第四条后发送“查看我的记忆”，再发“继续查看”或“下一页” | 每页至多 3 条，转义后按 4096 字节预算限制。仅同会话紧邻、确有下一页时可以接续。期间内容或授权变动时重启分页或停止读取 |
| 发送“请忘记我的学校” | 引导到管理页自行核对，聊天文字不会直接删除。切换为只读时仍可总览，暂停时不在聊天中读取或保存 |
| 查询“测试未知” | 管理页支持相邻两个汉字匹配，可找到“测试标题使用短句”。非中文保留不区分大小写的字面包含匹配 |

[workflow.prepare](../echoagent-python/src/echoagent/workflow.py) 在普通模型规划之前处理完整独立的记忆请求。[memory.direct](../echoagent-python/src/echoagent/memory.py) 只使用服务端同一账号的受理快照与续页位置。交付时 [Ledger.deliver](../echoagent-python/src/echoagent/ledger.py) 在同一事务内复核引用、保存整理结果和终态。受理后清空、撤销或修改授权不会让旧请求重新写入已遗忘内容。对话里已经显示的正文仍属于历史消息，清空记忆不会删除对话。

[MemoryUsage.vue](../EchoVideo/front/src/components/agent/MemoryUsage.vue) 支持只有保存作业、没有读取引用的回答。Python 仅在该轮有作业时给 `GET /runs/{id}/memory` 增加 `jobs`，并保留独立的作业清单与幂等重试。Vue 读取 `job_id`、`run_id`、`state`、`decision_counts`，旧版 Python 字段继续提供。失败作业的重试不会放宽内容检查。收到只有引用的旧版响应时仍在展开后加载作业。

验证入口为 [Python 回归测试](../echoagent-python/tests/test_memory_v5.py) 和 [Vue 组件测试](../EchoVideo/front/tests/memory-usage.test.mjs)。

## 第三轮增量

普通对话使用 [memory.for_chat](../echoagent-python/src/echoagent/memory.py) 读取任务受理时已有、并且仍可用的偏好。只要 `ECHO_MODEL_PREFERENCES` 关闭，就不会把这些条目发给模型。若还显式启用 `ECHO_MODEL_SCOPED_PREFERENCES=1`，消息里的 `#主题名#` 可以精确选中本人的已有主题，页面视频编号可以选中已授权的对应视频偏好。最多四条，按明确主题、当前视频、个人通用的顺序，再按新旧排列。只读取 PREFERENCE，其他类型继续保留在个人管理接口。

[workflow.model](../echoagent-python/src/echoagent/workflow.py) 在每次模型请求之前复验授权与条目版本，[Ledger.deliver](../echoagent-python/src/echoagent/ledger.py) 在提交事务内核对同意版本、条目版本和过期时间。偏好删除或授权变化时停止交付，无法撤回已发至提供商的请求。引用视频偏好的任务会在回读时再次核验该视频的访问权限。已有答案可能引用曾经授权的内容，重置记忆不会替用户删除既有对话。

[回归用例](../echoagent-python/tests/test_memory_v3.py)覆盖主题精确匹配、视频权限撤销、排队期间新增条目和模型返回前重置。此能力只做有界筛选，未复现原版全部长期记忆算法。下表记录基线接口。

## 部署和用户控制

原版 `demo` 的记忆路由默认返回 404。在没有持久化组件时单独启用记忆会因缺少 MemoryLedger 无法启动。本次使用独立回环 MySQL 8.4.2 的临时库、临时本地文件存储和 `demo,persistent`。原版持久化配置的初始值为 `mode=ON`、`autoExtract=true`，四个计数均为零。

Python 保留首轮部署默认值，开放本人管理接口，自动提取默认关闭。

| 部署项 | 生效范围 |
|---|---|
| `ECHO_MEMORY_ENABLED=0` | 关闭全部记忆管理与作业接口，返回 404。停止偏好读取与提取，保留已有数据。 |
| `ECHO_MEMORY_AUTO_EXTRACT=1` | 为尚未保存设置的账号提供与 Java 持久化模式相同的初始开关。账号保存过设置后使用自己的值。仅在用户开启时，从无页面上下文、成功完成的普通模型对话中本地识别极少数完整的第一人称格式偏好，例如“我喜欢用中文回答”。显式保存指令独立于此开关。 |
| `ECHO_MODEL_PREFERENCES=1` | 允许在已配置模型的通用对话中发送至多四条可见的用户偏好。默认关闭，自动提取开关不会自动打开此权限。 |
| `ECHO_MODEL_SCOPED_PREFERENCES=1` | 默认关闭。与上一项同时启用时，允许明确指定的主题和当前获授权视频的相关偏好参与筛选。 |

下表均省略 `/api/agent`。请求带当前账号的 Bearer 凭证。写入、更新、删除、重置和作业重试需带 `Idempotency-Key`。设置以 `expectedVersion` 检查并发，旧版本返回 409。

| 路径 | 对照结果 |
|---|---|
| `GET/PATCH /memory-settings` | 修改 mode 递增 version 和 consentEpoch。同版本写入相同 mode 返回现状。READ_ONLY 和 OFF 禁止保存新内容，返回 400 MEMORY_DISABLED。用户仍能通过管理接口查看和删除自己的记录。 |
| `PUT /memory-settings/automatic` | 传 enabled 与 expectedVersion。重复设置相同值也会递增 version 和 consentEpoch。 |
| `GET/POST /memory-topics` | 主题按名称排序，去首尾空白，不区分大小写判重，重复创建复用账号内的 ID。已核对 40 个中英文字符可接受，41 个被拒绝。 |
| `GET /memories` | 按 sequence 降序分页。limit 取 1～50，beforeSequence 为正数，query 最多 256 个 UTF-8 字节。还有结果时 nextBeforeSequence 为本页末项序号，末页为 0。不存在的合法主题返回空页。 |
| `GET /memories/{id}` | 检查归属、有效期和作用域。视频范围按当前授权检查。 |
| `POST /memories`、`PATCH /memories/{id}` | 分别返回 CREATED 和 UPDATED，序号、条目版本递增。createdAt 为这次写入时间。更新时版本冲突或新内容已过期会拒绝写入。 |
| `DELETE /memories/{id}` | 查询参数 expectedVersion 为正。返回 DELETED，保留删除前的条目版本，sequence 和 eraseEpoch 各递增一次。 |
| `POST /memories/reset` | 返回 RESET、全零 UUID 和版本 0。清空条目并递增 sequence 与 eraseEpoch，保留设置、主题和幂等回执。重放原创建请求只返回回执，已忘记的内容不会再次出现。会话里的用户原话需另按会话删除。 |
| `GET /runs/{id}/memory` | 返回 items 和本轮 snapshotSequence。相同 ID 与版本只出现一次。Python 仅在版本仍匹配、没有失效且账户允许读取时展示内容，否则标记 available=false。 |
| `GET /runs/{id}/memory-jobs`、`POST /runs/{id}/memory-jobs/{jobId}/retry` | 已对照成功 FAQ 和失败任务的空列表。原版演示环境的未知任务重试返回 400 MEMORY_SOURCE_UNAVAILABLE。Python 对受理的保存请求另有本地作业，重试前核对失败状态、用户同意与删除代次。 |

## 复核范围

原版独立实例使用 `demo-bob`，未连接实际网站、第三方模型或对象存储。本实验首先在该 MySQL 8.4.2 实例中执行 `CREATE DATABASE bridgecheck DEFAULT CHARACTER SET utf8mb4`，使用实例默认排序规则。V7 创建 `fk_focus_session` 因 tenant_id 排序规则不兼容而失败。改用**全新临时库**并明确指定 `CHARACTER SET utf8mb4 COLLATE utf8mb4_bin`，原始 36 个 Flyway 迁移全部完成。可核对 [V1 的表级排序规则](../EchoVideo/agent/src/main/resources/db/migration/V1__agent_storage.sql) 和 [V7 的外键](../EchoVideo/agent/src/main/resources/db/migration/V7__conversation_focus.sql)。以上结论限于本次实例和上游版本，不代表其他库也存在同一问题。这次复核没有修改原版源码或既有数据库。

Python 在 `echoagent-python/` 运行 `.venv/bin/python -m pytest -q tests/test_memory_v2.py tests/test_model_memory.py`。这些测试使用本地 SQLite 和模拟模型，验证已观察到的返回字段、计数、权限及幂等行为。Python 的额外验证包括任务失败、重复重试和重置后的作业清理。

已知差异还包括以下几点。

- 原版更新请求 expectedVersion=0 返回 400。Python 沿用首轮客户端的 409 MEMORY_VERSION_CONFLICT。错误说明与 Spring 缺参返回结构仍有差异。
- Python 仍按账号扫描，支持请求内的语义补充，未实现独立向量索引和原版全量排序策略。主题编号不保证跨实现相同。
- 原版 demo 缺少提取模型。第七轮使用两条固定声明和演示视频授权替身做了[持久化记忆对照](ROUND7.md#持久化记忆对照)。Java 后台作业和 Python 交付时作业类型不同。更正条目后及删除较早来源会话后，两端的历史引用可用性也不同。真实提取质量和全部历史版本仍待核对。
- Python 只处理有限的相邻轮声明和显式查询组合。后台使用单写者本地规则，尚无任意多轮合并、后台生成式模型抽取、多进程租约及 Dream 整理。其他语义冲突仍需在管理页核对。
