# 第三阶段 A5 · 弹幕草稿的取材、预览与恢复

2026-12-25，在 `69c9544` 的 Python 服务上以“为视频1001第2～6秒生成一条弹幕草稿”复验。正常演示得到 **1 条未发送的弹幕草稿**，落点 2500 毫秒。合法区间为 `[2000,6000)`，允许 2000 和 5999，拒绝 1999、6000、浮点数和布尔值。增加“只根据昨天的评论”后，输出仍为弹幕，反馈回执只含评论，草稿条目绑定到本轮反馈主题。

## 首次观测和故障注入

[专项回归](../echoagent-python/tests/test_phase3_drafts.py)首批 19 项，改动前通过 10 项，改动后 19 项全部通过。原先失败的 9 项在内部函数或临时存储中人为替换数据，暴露了可以绕过单步校验的组合情况。常规请求未观察到跨租户数据，故障注入也不表示客户端能构造这些内部对象。

| 注入位置 | 初始结果 | 修复后实测 |
| --- | --- | --- |
| 分析函数直接改为第 3～7 秒，或建议引用不存在的主题 | 原校验已拒绝 | 分别为 `INVALID_EVIDENCE`、`INVALID_DRAFT` |
| 原始视频材料附带外租户标识 | 仍进入建议生成 | 生成前拒绝 |
| 在建议函数中把材料改为第 3～7 秒，或添加未授权主题并引用它 | 两种均能得到预览 | `INVALID_EVIDENCE`，不暂存草稿 |
| 建议额外返回第二条，或在暂存后同步替换当前条目与原始条目 | 两种均能交付，后一种的回答声称只有一条 | `INVALID_DRAFT`，运行失败，未交付预览 |
| 成功后替换反馈证据中的租户、运行、视频权限或主题标题 | 四种均能回读预览 | 预览读取返回 `DRAFT_CONFLICT` |

## 校验位置

[interaction.py](../echoagent-python/src/echoagent/interaction.py) 在直接路径中先核对来源，将已授权的材料与建议生成后的材料做指纹对照，统一复核用户指定的条数。原生工具和分步工具仍受 [tool_guard.py](../echoagent-python/src/echoagent/tool_guard.py) 限制。三条路径共用预览保存和复核逻辑。

新运行的内部元数据保存原始预览和素材的两个指纹。[交付事务](../echoagent-python/src/echoagent/delivery.py)及之后读取预览时，逐条核对运行、租户、用户、视频权限及材料内容。原始预览指纹用于首次确认前的核对。用户显式编辑、勾选后按原有批次和回执处理，仍需校验材料。旧版本无指纹的预览沿用结构和身份检查，无法追溯核验早期内容。

这些指纹用于识别运行内或存储中的错配，依赖可信的账本和来源。它们不能发现所有相关数据及其指纹被同步重写，不能证明模型生成的文字符合画面。交付前失败的任务不得出现答案、证据或可读取的预览。故障发生在暂存之后时，内部暂存记录可能保留到删除会话。

## 复验

在 `echoagent-python` 目录、Python 3.11 与锁定依赖环境中运行。

```sh
python -m pytest -q --tb=short tests/test_phase3_drafts.py
python -m pytest -q --tb=short tests/test_phase2_delivery.py tests/test_phase2_scope.py tests/test_phase2_tools.py tests/test_draft_scope_v7.py tests/test_interaction_v6.py tests/test_business.py tests/test_native_tools.py tests/test_guided_v8.py
```

新增三项覆盖交付时借用另一租户的回执、旧预览兼容以及交付前中断后保持原草稿和证据。最终 A5 专项 22 项、其余八个文件 159 项，合计 **181 项全部通过**。本次变更的两个 Python 文件均通过 Ruff 静态检查和格式检查。

通过服务、LangGraph 和临时 SQLite 验证，使用合成材料和本地替身。A5 专项不启用发布，未接触真实用户或外部模型。完整浏览器与真实媒体路径仍需单独验证。
