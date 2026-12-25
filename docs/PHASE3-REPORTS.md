# 第三阶段 A4 · 交叉回读历史报告

2026-12-25，上海时间。基线 [69c9544](https://github.com/haloerkay/Echovideo/commit/69c95447bf5c78270b6b5af27a878b54adee8012)。连续生成多个报告后，旧逻辑按视频和报告种类选最近的结果。它能区分视频内容报告与反馈报告，却会忽略反馈来源和采集日期。因此，即使授权完全正确，用户仍会收到另一份报告。

## 同一会话实测

在 Python 演示服务中固定视频 1001。每轮等待完成后再提问，全程传同一 `sessionId`。下面按原始轮次标记报告，便于跨两次运行核对。第 1、5、6 轮分别用“给视频1001生成昨天的评论反馈报告，只看评论”“给视频1001生成前天的评论反馈报告，只看评论”“给视频1001生成昨天的弹幕反馈报告，只看弹幕”。昨日和前日均为上海时区已结束的自然日。

| 轮次 | 输入或操作 | 改前 | 改后 |
| --- | --- | --- | --- |
| 1 | 昨天的仅评论反馈 | 12 月 24 日评论 | 相同 |
| 2 | 给视频1001生成第2秒到第6秒的视频内容报告 | `[2000,6000)` 毫秒 | 相同 |
| 3 | 查看上次视频内容报告 | 第 2 轮 | 第 2 轮 |
| 4 | 查看上次只看评论的反馈报告 | 第 1 轮 | 第 1 轮 |
| 5 | 前天的仅评论反馈 | 12 月 23 日评论 | 相同 |
| 6 | 昨天的仅弹幕反馈 | 12 月 24 日弹幕 | 相同 |
| 7 | 查看上次只看评论的反馈报告 | 错读第 6 轮 | 第 5 轮 |
| 8 | 查看上次昨天的评论反馈报告 | 错读第 6 轮 | 第 1 轮 |
| 9 | 查看上次前天的弹幕反馈报告 | 错读第 6 轮 | 没有匹配结果，要求澄清 |
| 10 | 查看上次第3秒到第7秒的视频内容报告 | 要求澄清 | 要求澄清 |
| 11 | 查看上次反馈报告 | 第 6 轮 | 第 6 轮 |

共 4 次生成，7 次历史请求。历史请求符合预期的从 4/7 提高至 7/7。修复后 5 次回读只执行 `read_report`，另 2 次返回 `NEEDS_INPUT` 且不执行工具。两次都是在同一组已知故障上复测，无外部模型，不代表新题通过率。浏览器的五轮生成、预览和刷新见[单独记录](PHASE3-REPORTS-BROWSER.md)。

## 选择与校验

1. [history.py](../echoagent-python/src/echoagent/history.py) 在本会话最近 50 个先前运行中倒序查找。显式来源要求与原报告一致，评论加弹幕的混合报告不满足“只看评论”。视频内容报告按播放区间匹配，结合画面的反馈报告同时核对反馈和视频范围。引号里的关键词不会切换来源或采集日期。
2. 生成和回读共用 [collection_window](../echoagent-python/src/echoagent/feedback/workflow.py) 和[来源解析](../echoagent-python/src/echoagent/feedback/scope.py)。新分析可补默认七天，回读未指定日期时不加时间限制。指定日期时核对原始开始与结束时刻。以本次受理时间为截止点的滚动区间可能与旧快照不完全一致，此时要求澄清。当前不支持按报告生成日期检索，“昨天生成的报告”也会要求澄清。
3. 在[模型工具规划](../echoagent-python/src/echoagent/native_plan.py)之前绑定报告，实际读取再次校验范围、原始运行、用户、证据、权限、媒体版本、报告实体和唯一的 `ARTIFACT_READY` 事件。匹配后发现无权、版本变化或凭据不一致就终止，不能跳到更旧报告掩盖错误。读取结果标明 `SOURCE_SNAPSHOT_ONLY`，不声称数据已刷新。
4. [新增回归](../echoagent-python/tests/test_phase3_reports.py)重排生成、回读顺序，直接断言原始运行、证据和报告编号，检查现有产物未改变。另测模型分步工具的首个报告参数、含日期与来源的搜索词、错误凭据、撤权和混合画面报告。分步工具使用受控模型响应。

## 复验

在 `echoagent-python` 下执行。PowerShell 需要可用的 uv、Python 3.11 及锁定依赖。

```powershell
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
uv run --no-project --isolated --python 3.11 --with-requirements requirements.lock python -m pytest -q --tb=short tests/test_phase3_reports.py tests/test_phase1_reports.py tests/test_history.py tests/test_guided_v8.py
```
