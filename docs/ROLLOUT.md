# 同一账号只交给一个 Agent 写入

[第三轮验收](ROUND3.md) · [网关](../echoagent-python/src/echoagent/rollout.py) · [双向联调](../echoagent-python/scripts/check_rollout.py)

这是隔离环境可选的单进程网关。普通启动仍直接连接所选的 Agent。使用网关时，Java 和 Python 都要保留，旧数据仍在原服务中。**切换前须由操作者在源端核对在途工作、未确认写入及历史清单。** 网关无权扫描或转换原版的全部数据。

## 运行方式

先单独部署 Java 网站、Java Agent 和 Python Agent。两个 Agent 都要连接同一网站并能独立验证同一用户的令牌。数据库、文件目录和对象存储前缀分别隔离，聊天发布功能保持关闭。把前端访问的 `/api/agent/` 指向网关，禁止绕过网关直接写两个服务。反向代理应保留 Authorization、Idempotency-Key、Last-Event-ID，并关闭 SSE 缓冲。其他网站请求仍交给 Java 网站。

以下是本机自选端口示例。网关本身不启动上游进程。使用已经安装项目依赖的 Python 环境，在 `echoagent-python/` 操作。

```bash
umask 077
export ECHO_ROUTER_DATABASE=sqlite+aiosqlite:///./account-router.db
export ECHO_ROUTER_SITE=http://127.0.0.1:8101/api
export ECHO_ROUTER_JAVA=http://127.0.0.1:8202
export ECHO_ROUTER_PYTHON=http://127.0.0.1:8203
python -m uvicorn echoagent.rollout:factory --factory --workers 1 --host 127.0.0.1 --port 8201 --no-access-log
```

路由库也可使用独立的 `mysql+asyncmy` 数据库。库首次启动绑定三个固定地址，改地址时先人工核对并规划迁移。主服务拒绝复用路由库，反向亦然。不要拿内存库或 Java 网站数据库运行网关。每次请求先向网站的 `/internal/agent/principal` 查询真实账号，按租户与用户组合隔离。默认写端为 Java。网关只透传合同内的路径和少数指定头，不向另一端重试，不接受客户端指定服务地址。

## 切换一个账号

命令行管理与网关竞争同一个独占写权限。先停止入口并排空连接，再停止网关。每次管理前都要做到这一点。例子中的租户 `lab` 与用户编号 `8` 必须替换为授权测试账号。

```bash
python -m echoagent.rollout freeze lab 8
python -m echoagent.rollout show lab 8
```

1. 记录输出中的账号摘要、当前服务、代次和请求计数。冻结会阻止写操作，也会拦截可能唤醒笔记任务和更新索引的 GET。事件订阅只允许回放已结束的运行，详见下表。已有后台工作仍可能运行，须单独等待其结束或按原服务流程停止。
2. 对照源服务受理回执、发布记录、任务、付费调用和幂等日志。超时、崩溃、部分 5xx 等会留下 `pending` 记录。根据时间、请求序号和键摘要核实结果。找不到证据时保持冻结，禁止尝试向另一端重发。入口返回 202 只代表受理，不能证明任务已经结束。
3. 从源服务补全历史资源和幂等键，尤其是启用网关之前和丢失响应时的记录。资源格式为 `runs/<UUID>`、`sessions/<UUID>`、`traces/<32位小写十六进制>`、`notes/<UUID>`。用私有目录保存清单，权限设为 600，禁止将真实清单提交到仓库。由网关正常登记过的绑定可以重复列出。清单中的 `resolved` 只能填入已核对的全部待定请求编号，按字典序排列。
4. 使用核对后的计数和源端清单执行 transfer。它会比对冻结状态、账号、代次、来源、目标、请求计数和待定编号，并拒绝有冲突的历史归属。转移结束仍保持冻结。再次查看并确认目标可用后再解冻并启动网关。回退也是同样的流程，来源和目标反过来，使用新的代次和新一轮清单。

下列仅演示一个全新、没有任何历史或待处理请求的账号。示例中的占位摘要不能直接执行。

```json
{
  "account": "替换为 show 输出的账号摘要",
  "source": "java",
  "target": "python",
  "epoch": 1,
  "mutations": 0,
  "verified": true,
  "active": 0,
  "uncertain": 0,
  "history": [],
  "idempotencyKeys": [],
  "resolved": []
}
```

```bash
python -m echoagent.rollout transfer lab 8 --manifest "$HOME/private/reconciled.json"
python -m echoagent.rollout show lab 8
python -m echoagent.rollout thaw lab 8
```

## 切换后能做什么

| 请求 | 处理方式 |
|---|---|
| 新会话、模型列表、检索、记忆设置、笔记列表 | 当前服务。不会合并两边的数据，需另行核对偏好和授权 |
| 已登记的运行、证据、报告、会话消息、Trace、笔记文档 | 由原服务按当前权限返回。报告与文档分块透传，事件支持 Last-Event-ID |
| 冻结时的事件请求、旧服务的事件请求、切换后未登记的运行事件 | 网关先带当前凭证从同一服务读取运行快照，核对运行编号。仅 `SUCCEEDED`、`NEEDS_INPUT`、`FAILED`、`CANCELLED` 可回放。非终态或未知状态返回 409，错误码为 `ACCOUNT_FROZEN` 或 `HISTORY_READ_ONLY`。无法确认快照身份时拒绝订阅。解冻后仅当前写端有权恢复相应任务 |
| 旧会话续写、旧草稿确认、旧任务取消、旧笔记重试和带旧幂等键的写入 | 返回 409。回到原服务后幂等性仍依赖它保留原记录 |
| 切换后写入未登记的会话或任务 | 返回 409。先核对归属，不能靠重发或更换键解决 |
| 上游不可达、认证失败、重定向 | 返回错误，网关不改写端。若事件流已经开始，客户端按最后收到的序号续读 |

切换前应考虑旧服务保留时长、个人数据删除、权限撤销、日志合规及直连入口管控。管理命令信任操作者对账结论，无法自行发现遗漏的历史键、绕过网关的写入或异步任务的最终结果。网关自身没有提供生产高可用或在线迁移。

## 重现验证

在类 Unix 回环环境运行，准备 JDK 17、已打包的 Java Agent 和完整 MySQL 8.4 二进制目录。脚本创建临时数据库、临时账号和临时端口，结束时释放进程和目录。只在本机演示环境使用，不能传正式站点地址。

```bash
python -m pytest -q tests/test_rollout.py
python scripts/check_rollout.py --java-home "$JAVA_HOME" --mysql-home "$MYSQL_HOME" \
  --jar ../EchoVideo/agent/target/operations-agent-0.7.0-SNAPSHOT.jar
```

验证使用本机模拟身份查询、两个真实回环 Agent 服务、进程内 FastAPI 网关。给两个服务设置不同的合成弹幕计数，用证据识别实际处理请求的一端。另查会话、报告 JSON、事件续读和重复写入。未使用正式 JWT、真实发布、外部模型或线上数据库。
