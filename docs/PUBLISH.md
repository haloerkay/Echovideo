# 评论与弹幕的确认和恢复

用户点“确认发送”才会调用 `POST /api/agent/runs/{runId}/creator-draft/confirm`。草稿生成、读取、服务重启都不会自动重发。收到超时后先重新读取同一任务的草稿，查看状态。若显示“待确认发送结果”，在原稿点击“重试确认发送结果”。新建草稿会生成新的条目编号，无法复用旧批次的去重依据。

| 服务端状态 | 允许的操作 | 并发和恢复行为 |
|---|---|---|
| `DRAFT` | 从预览中勾选、编辑后确认 | 写入前先保存选中的顺序、编号、原文、播放位置和证据关联。首次发布收到明确的无效内容或权限拒绝后，保留本次选择并回到可编辑状态 |
| `PUBLISHING` | 用相同顺序和内容再次显式确认 | 超时、取消、回执写入前退出均可能出现。仅凭本地记录无法判断网站是否已提交。重试遭拒、撤权或改稿均不会解冻，删除会话也会被拒绝 |
| `PUBLISHED` | 查看或再次提交原批次 | 复核当前访问权限和本地回执后返回原结果，不再请求网站写入 |

## 为什么连点不会变成超时后的自动重试

在 [interaction.confirm_draft 和 confirm](../echoagent-python/src/echoagent/interaction.py#L320) 中，请求进入确认处理函数时先记录同一任务完成了多少次发布尝试，再鉴权。串行进入后，每个请求各自复核任务归属、视频权限和证据。若等待期间已有一次发布尝试结束，只有本地已记录的同批次成功结果可以复用。其余重叠确认返回 `409 DRAFT_CONFLICT`。前端的 [CreatorDraft.vue](../EchoVideo/front/src/components/agent/CreatorDraft.vue#L66-L77) 会在失败后读取服务端草稿。

进程内计数只用于识别重叠的请求，最后一个请求结束后即可释放。对之后抵达的相同 HTTP 请求，服务端无法从现有协议区分用户主动重试与代理自动重投。网关应关闭这个 POST 路径的自动重试。部署沿用 [Store.start](../echoagent-python/src/echoagent/store.py#L87-L117) 的单写者约束。

## 哪些记录可以用于恢复

- [interaction._verify](../echoagent-python/src/echoagent/interaction.py#L253) 校验草稿与本次任务的素材版本、时间区间、反馈引用和原始编号。冻结批次缺失、内容不符或回执与状态冲突时返回 409，保留原记录，不推断成功。排查时可按条目编号核对网站记录。
- [interaction._publish](../echoagent-python/src/echoagent/interaction.py#L345) 在数据库事务外发送已冻结批次。仅收到 [Business.publish](../echoagent-python/src/echoagent/business.py#L299-L305) 确认后写入成功回执。演示模式只记录本地模拟结果，业务模式还需配置 `ECHO_ALLOW_PUBLISH=1`。默认内存 SQLite 不保留进程退出前的数据，跨进程恢复需使用持久化数据库。
- 网站的 [CreatorPublication.publish](../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/CreatorPublication.java#L24-L65) 在同一事务中锁定视频、检查作者并按条目编号处理重放。两侧没有共同的数据库事务。进程退出后仍可能需要再次调用网站，去重依赖原编号和网站侧保留的记录。

[Python 回归用例](../echoagent-python/tests/test_interaction_v6.py) 覆盖请求取消、慢鉴权、排队期间撤权、冻结记录不一致和成功回执条件更新失败。[隔离联调脚本](../echoagent-python/scripts/writecheck/README.md) 另行核对 Java 事务提交、进程退出和恢复后的 MySQL 行数与统计值。
