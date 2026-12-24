# 个人记忆接口的兼容性与验证

2026-12-24 复核。上游为 EchoVideo `a9fefd4956`。基线来自 [PersonalMemoryController 的 HTTP 边界](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java)和本机演示账号的接口响应。Python 对应 [memory.py](../echoagent-python/src/echoagent/memory.py)。

## 第五轮增量

对照 [Java 总览意图测试](../EchoVideo/agent/src/test/java/com/tianmu/agent/memory/MemoryHostTest.java#L13-L36)、[分页与撤权用例](../EchoVideo/agent/src/test/java/com/tianmu/agent/memory/MemoryHostIntegrationTest.java#L38-L59) 和 [Vue 记忆管理界面](../EchoVideo/front/src/components/agent/MemoryManager.vue#L11)，增加了以下可在本机助手复核的行为。Java 测试在这里作为行为依据，本轮验证使用 Python、Vue 和受控模型响应。

| 试用步骤 | 预期结果 |
| --- | --- |
| 保持「使用并保存」，关闭「自动整理对话」。依次发送“请记住我来自天津大学”“请记住我的目标是学好后端”“记住我的偏好：先举例” | 每条请求仅保存本人明确提交的单项事实、目标或偏好。展开“记忆整理”查看新增数量。相同类型和正文的永久个人记忆重复提交时标为重复，不覆盖手工编辑 |
| 发送“你了解我吗”，再问“你记得我的什么偏好？” | 第一次逐条显示本人通用范围内的有效原文，第二次只返回偏好。总览独立于模型授权开关，不调用模型，不拼接推测的身份关系 |
| 添加第四条后发送“查看我的记忆”，再发“继续查看”或“下一页” | 每页至多 3 条，转义后按 4096 字节预算限制。仅同会话紧邻、确有下一页时可以接续。期间内容或授权变动时重启分页或停止读取 |
| 发送“请忘记我的学校” | 引导到管理页自行核对，聊天文字不会直接删除。切换为只读时仍可总览，暂停时不在聊天中读取或保存 |
| 查询“测试未知” | 管理页支持相邻两个汉字匹配，可找到“测试标题使用短句”。非中文保留不区分大小写的字面包含匹配 |

[workflow.prepare](../echoagent-python/src/echoagent/workflow.py#L48) 在普通模型规划之前处理完整独立的记忆请求。[memory.direct](../echoagent-python/src/echoagent/memory.py#L439) 只使用服务端同一账号的受理快照与续页位置。交付时 [Ledger.deliver](../echoagent-python/src/echoagent/ledger.py) 在同一事务内复核引用、保存整理结果和终态。受理后清空、撤销或修改授权不会让旧请求重新写入已遗忘内容。对话里已经显示的正文仍属于历史消息，清空记忆不会删除对话。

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
- Python 使用本地文本匹配与账户内扫描，未实现独立语义索引、向量召回或原版的排序策略。主题编号不保证跨实现相同。
- 原版 demo 中没有成功产生可对照的提取作业或非空引用。因此未验证任务详情字段、自动提取质量、历史版本保留与完整授权恢复。Python 尚未移植多消息窗口合并、依赖前文的单字确认、复合请求并行保存、后台模型抽取、带租约的异步作业及 Dream 整理。自动整理只识别少数格式偏好。语义相同但表述不同的事实不会合并，新旧相冲突的偏好请在管理页人工修改。
