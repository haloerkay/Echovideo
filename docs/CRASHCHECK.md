# 前台任务硬退出与恢复复核

用户已经收到受理回执，Agent 进程却在交付前退出。此时能否补发答案，取决于退出前持久化了什么。仅有模型用量预留记录时，自动重试可能造成重复计费。有完整交付检查点时，可以核对原任务并尝试交付。

## 运行

在已安装本仓库 Python 服务的虚拟环境中，从仓库根目录执行。

```sh
cd echoagent-python
python scripts/crashcheck.py
```

[脚本](../echoagent-python/scripts/crashcheck.py)为每个场景单独创建临时 SQLite 文件，使用演示账号、FastAPI TestClient 和 HTTPX MockTransport。脚本清除进程内的 `ECHO_*` 配置，不接收已有数据库地址，不访问外部模型。退出后删除临时目录。请保留 Python 断言，五个场景全部通过时退出码为 0。

## 如何判读

| 场景 | 强制结束子进程的时机 | 重启预期 |
| --- | --- | --- |
| `in_flight` | 模拟模型已收到请求，响应尚未返回。数据库中已有本次预算预留 | 原任务 `FAILED`，错误码 `RUNNER_LOST`。保留预留用量，不生成答案，不重发请求 |
| `before_delivery` | 模拟模型已返回答案，图检查点已保存，尚未进入 `Ledger.deliver()` 的交付事务 | 原任务 `SUCCEEDED`。仅一条 `ANSWER`，历史中仅一条助手回复，用量为模拟模型报告的 50 |
| `read_checkpoint` | 已解析查询范围，即将进入 `query.execute()` 读取视频 1001 昨天的弹幕数 | 原任务 `SUCCEEDED`。直接续跑查询，唯一一条指标证据是演示值 128，模型调用 0 次 |
| `cancelled` | 交付前暂停，调用取消接口并收到 `CANCELLED`，随后结束进程 | 维持 `CANCELLED` 和 `USER_CANCELLED`。只有一条 `ABORT`，保留模型用量，不再交付 |
| `deleted` | 交付前暂停，删除整个会话并收到 HTTP 202，随后结束进程 | 查询任务和订阅事件均返回 404。当前文档表的键名和正文中没有原任务 ID |

1. `worker()` 用独立解释器启动应用并提交 API 请求。只在这个子进程内拦截查询入口、交付入口或模型响应。协程抵达目标位置后才通知父进程，避免依靠固定延时猜测执行进度。
2. `kill_worker()` 在父进程尝试打开同一数据库，要求 [Store.start()](../echoagent-python/src/echoagent/store.py) 返回 `STORAGE_FENCED`。随后对脚本创建的子进程调用 `Process.kill()`，在 POSIX 系统上核对退出信号为 `SIGKILL`，跳过正常关停流程。
3. `check_interruption()` 在重启前以只读方式检查已提交的数据。前三个场景都应仍为 `RUNNING`，无 `ANSWER` 和 `DONE`。两个可恢复场景额外核对任务的 `graphHash` 和同一账号、任务 ID 下的 `graph_checkpoints` 记录。持久化的字段与恢复条件见 [ForegroundSaver.aput() 和 latest()](../echoagent-python/src/echoagent/checkpoints.py)。
4. 父进程先后创建两个全新服务实例。每次都走 [Service.start()](../echoagent-python/src/echoagent/service.py) 的恢复逻辑，检查未再次调用 [workflow.prepare()](../echoagent-python/src/echoagent/workflow.py) 中的 `native_plan.freeze()`。对仍存在的任务，比对两次打开时的快照、历史和 SSE，要求事件连续、仅一条结尾 `DONE`，并核对 `Last-Event-ID` 续读、同幂等键复投和跨账号隔离。终态检查活动索引及图检查点已清理。
5. 模拟模型把每次请求另记到数据库之外的临时文件。`check()` 检查从受理到第二次重启的派发总数。纯查询场景为 0，其余各为 1。对保留的任务，同时比对 [Model.invoke()](../echoagent-python/src/echoagent/model.py) 的预算记录。预留量与真实账单可能不同。

## 验证边界

这项实验覆盖单机文件 SQLite、单写进程、演示身份和指定的五个场景。未模拟断电、文件损坏、MySQL 主从故障、生产鉴权、真实模型计费或网站发布。脚本检查模拟令牌明文未出现在当前文档正文中，删除断言只检查当前可见记录，不能证明底层文件或备份已安全擦除。
