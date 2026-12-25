# 第三阶段 A7 · 二次续权、重复订阅与迟到交付

2026-12-25，在 `haloerkay/round9` 的第三阶段工作树上，使用 Python 3.11 运行 [A7 新增测试](../echoagent-python/tests/test_phase3_recovery.py) 5 项和原有定向回归 24 项，**共 29 项通过**。新增文件通过 Ruff 静态检查和格式检查。本次 A7 只补测试及记录，没有改动恢复逻辑。

## 已保存的报告能否安全交付

用 FastAPI、HTTPX 的 ASGI 客户端及[受控业务桥与模型](../echoagent-python/tests/test_feedback_workflow.py)提交“生成反馈报告”。在服务已经保存 `pending_delivery`、尚未提交回答时，让交付鉴权返回 401。以下步骤针对同一运行。

| 步骤 | 观察结果 |
| --- | --- |
| 首次暂停 | `authGeneration=1`，作业等待续权。保存结果中有 1 次调用、45 个模拟上报 token。运行没有可见答案、证据或报告 |
| 首次续权成功，交付时再次过期 | `authGeneration=2`。保存的完整结果不变。两次暂停时 `deliveryHash` 均匹配账号、运行和该结果的联合指纹 |
| 在第二次暂停期间同时请求两条事件流 | 两个订阅都观察到代次 2，尚未启动恢复工作。订阅本身没有解除授权等待 |
| 恢复正常鉴权，原账号再次调用 `POST /api/agent/runs/{id}/analysis/resume` | 交付成功，答案与待交付正文相同。清理暂存结果。全程仅 1 次反馈快照导出、1 次模型请求、1 条模型观察记录，累计仍为 45 |
| 复核 SSE | 两个订阅读到的事件逐条相同，且与账本一致。`ARTIFACT_READY`、`ANSWER`、`DONE` 各一次，最后是 `DONE`。用倒数第二个序号作为 `Last-Event-ID` 续读，仅返回末尾事件。终态再次续权返回 400，调用次数保持不变 |

原有[授权时序回归](../echoagent-python/tests/test_feedback_admission_v9.py)另测迟到的请求。第一笔续权的鉴权响应被挂起，另一笔先通过，生成一次后再次过期。释放旧响应，原请求返回 400 和 `INVALID_OPERATION_STATE`，不能借旧授权解除新的暂停。重复提交尚在运行的续权请求可取回同一回执，撤权后返回 403。

## 注入失败和取消

| 故障 | 必须满足的结果 |
| --- | --- |
| 更换暂存结果的正文，保留原指纹 | `FAILED / INVALID_OPERATION_STATE` |
| 保持暂存结果与指纹不变，只将账本累计用量加 1 | `FAILED / OPERATION_RESULT_UNKNOWN` |
| 暂存报告后、账本提交前取消，再放行迟到的交付 | 维持 `CANCELLED`，快照与取消响应一致，待交付记录清理 |
| 暂存一条 2～6 秒弹幕草稿后、账本提交前取消，再放行迟到的交付 | 维持 `CANCELLED`，草稿接口返回 `DRAFT_NOT_READY`。这里验证用户不可读取，未断言内部草稿记录立即物理删除 |

前两种错误均未重新导出或调用模型，未交付答案、证据和产物，终止事件只有一次。后两种取消都通过 HTTP 发起，在确认取消之后才允许原提交函数继续运行。事件流没有回答、正文增量或产物完成事件，末尾只有一个 `DONE`。

[已有重启测试](../echoagent-python/tests/test_waiting_v6_recovery.py)还覆盖文件 SQLite 跨服务实例恢复。两段审核分别在调用后过期，最终只导出 1 次、执行 `confirm` 和 `write` 各 1 次，累计上报 200 个模拟 token。这里的 `write` 指生成报告文字，不涉及评论或弹幕发布。

## 复验命令与限制

在 `echoagent-python` 目录，使用锁定开发依赖运行。各行选中的用例互不重叠。

```sh
python -m pytest -q --tb=short tests/test_phase3_recovery.py
python -m pytest -q --tb=short tests/test_feedback_admission_v9.py tests/test_waiting_v6_recovery.py
python -m pytest -q --tb=short tests/test_feedback_v2_stages.py::test_cancellation_fences_next_stage tests/test_feedback_workflow.py::test_auth_resume_reuses_durable_snapshot_and_paid_response
python -m pytest -q --tb=short tests/test_native_tools.py::test_waiting_auth_restores_meter_and_snapshot_without_replaying_planner tests/test_scenario_runtime.py::test_waiting_race tests/test_phase2_scope.py::test_feedback_must_still_match_the_pending_delivery
```

排查顺序可从 [Service.resume](../echoagent-python/src/echoagent/service.py) 的授权代次开始，依次检查[恢复和累计计量](../echoagent-python/src/echoagent/feedback/recovery.py)、[保存与交付核验](../echoagent-python/src/echoagent/feedback/stores.py)和[终态事务](../echoagent-python/src/echoagent/ledger.py)。这些测试使用可控异步屏障、合成数据和进程内 HTTP 传输。未接入真实 Redis、网关、外部模型或发布服务，也没有模拟浏览器经过反向代理时的网络断连。调用次数可验证本组回归中的重复请求，不能据此推算实际费用。
