# 第九轮后第一阶段 · 已知错误修复

基于 [a385bf5](https://github.com/haloerkay/Echovideo/tree/a385bf5c146973e1dfc0a980ef140a12cce4fc27)。本次针对已复现的目标选择、范围、回读和恢复错误。Python 仍沿用第九轮的接口和运行版本。部署前先排空在途任务，避免旧版已解析的请求在升级后沿用旧条件。原先已经交付的报告、回执和历史记录保留原样。

## 按使用结果验收

| 场景 | 修复后的行为 | 实现与验证 |
| --- | --- | --- |
| 同一会话先分析 1001，再说“分析视频编号为1002的画面” | 从新视频取证，重新检查权限。`视频ID：1002` 和 `/video/1002` 同样生效。明确编号无效时停止并澄清 | [explicit_ids、unresolved_id](../echoagent-python/src/echoagent/query.py#L101-L118) · [换片回归](../echoagent-python/tests/test_phase1_video.py) |
| “分析视频1001和1002的画面” | 当前单视频任务先问清目标，不会擅自选第一个。“视频2到6秒”按播放区间理解 | [视频执行入口](../echoagent-python/src/echoagent/video/chat.py#L106-L150) |
| “排除昨天”“不要全部历史”“比较昨天和前天夜间” | 查数先澄清未确定的正向范围，不做错误的整日或全量统计。选择视频时不保存已排除日期。保留“最近三天不含今天”等已支持的窗口。未新增任意差集计算 | [采集窗口](../echoagent-python/src/echoagent/windows.py) · [自然日校验](../echoagent-python/src/echoagent/query.py#L271) · [时间回归](../echoagent-python/tests/test_phase1_windows.py) |
| 先生成反馈报告，再生成 2～6 秒的视频内容报告，随后查看上次视频内容报告 | 回到原视频报告和原始证据，复核会话、视频、播放范围、权限和版本。未指定类型时按创建顺序寻找匹配报告。仍限当前会话最近 50 轮，视频 HTML 不支持反馈主题分页 | [历史选择与回读](../echoagent-python/src/echoagent/history.py#L59-L163) · [报告回归](../echoagent-python/tests/test_phase1_reports.py) |
| 两轮分别查询 1001 和 1002，再撤掉 1002 权限 | `before=3` 正常返回第一轮。请求包含第二轮的页仍拒绝，其他账号不能读该会话 | [分页](../echoagent-python/src/echoagent/app.py#L156-L173) · [运行测试](../echoagent-python/tests/test_runtime.py) |
| 模型返回 `stop` 却附带工具调用，或 `tool_calls` 却没有调用 | JSON 与 SSE 均拒绝相互矛盾的响应，保留已报告的用量。旧 JSON 服务可省略结束字段，SSE 必须有结束标记和完整结束帧 | [共用校验](../echoagent-python/src/echoagent/stream.py#L9) · [JSON 适配](../echoagent-python/src/echoagent/model.py#L140-L155) · [提供商回归](../echoagent-python/tests/test_provider_v9.py) |
| 播放点超过授权片长 1 毫秒 | “当前画面”按实际片长截取末段，绑定来源版本。75 秒素材的播放点 75000 和 75001 毫秒均取 45000～75000 毫秒。用户明确指定的越界区间仍拒绝 | [来源与播放窗口](../echoagent-python/src/echoagent/video/analysis.py#L287-L312) · [原生工具校验](../echoagent-python/src/echoagent/native.py#L216-L237) |
| 运行在交付前中断，账号被冻结，客户端重新订阅事件 | 网关先从同一服务读取快照，核验运行编号和终态。冻结期间不能通过订阅唤醒任务。解冻后原有授权恢复路径仍可用。终态支持按 `Last-Event-ID` 回放 | [网关](../echoagent-python/src/echoagent/rollout.py#L281-L305) · [持久化中断与回放测试](../echoagent-python/tests/test_rollout.py) · [切换说明](ROLLOUT.md) |

## 恢复期间的额外约束

- **避免重复受理。** 首次反馈续权响应丢失时，只有同一身份、同一凭证且对应续权工作任务仍存活，才能复用受理回执。重试仍要验证操作归属、时限、任务关联与视频权限。已进入终态的运行应读取结果。见 [Service.resume](../echoagent-python/src/echoagent/service.py#L303-L330) 和 [renewal_target](../echoagent-python/src/echoagent/feedback/recovery.py#L103-L122)。
- **隔离两次暂停。** 每次进入等待授权增加一次代次。外部鉴权期间如果任务再次暂停，前一次请求的迟到结果不可放行新一轮。见 [Ledger.transition](../echoagent-python/src/echoagent/ledger.py#L363-L393) 和[续权回归](../echoagent-python/tests/test_feedback_admission_v9.py)。
- **保留原始播放点。** 反馈报告首次鉴权或读取媒体时若凭证过期，先保存播放点，恢复时用已授权的素材确定区间。42 秒位置仍然分析 12～42 秒，禁止恢复为整片。见 [反馈任务](../echoagent-python/src/echoagent/feedback/workflow.py#L728-L805) 与 [视频恢复回归](../echoagent-python/tests/test_phase1_video.py)。
- **冻结边界。** 网关只控制经它进入的请求。绕开网关的直连和已经启动的后台工作不会被网关暂停。执行切换前仍需排空、核对任务和账本。

## 本轮验证记录

- Python 的 76 个测试文件分三组执行，分别通过 503、538、300 项。分组启动后又补入 4 个用例，并改进反馈续权和播放点恢复。随后复跑反馈、视频、网关等受影响路径，最终 78 个新增用例也全部单独通过。最终收集 1,345 个不同测试，以上批次有重叠，不累加计分。
- 本机 Uvicorn 通过 HTTP 重新执行 15 次请求。三种明确换片写法均读到 1002 的证据，多目标与三种未解决的时间限制均返回澄清。混合会话回读关联到视频原件且范围为 2～6 秒，其他账号读取原件返回 404。播放点 75000、75001 毫秒均返回 45～75 秒。
- 路由清单核对 49/49，Ruff 检查、格式检查、依赖一致性、回环 HTTP 冒烟和离线切换演练通过。冻结测试使用真实 Python 网关、应用和临时 SQLite，网站身份与业务响应使用受控替身。

## 复验方法

在 `echoagent-python/` 的工程虚拟环境中执行。下面的检查使用合成样本、临时 SQLite、受控 HTTP 响应和本地回环服务，无需真实账号或模型密钥。

~~~sh
python -m pytest -q tests/test_phase1_*.py tests/test_runtime.py tests/test_provider_v9.py tests/test_rollout.py tests/test_feedback_admission_v9.py
python -m pytest -q
ruff check src tests
ruff format --check src tests
python -m pip check
PYTHONPATH=src python scripts/inspect_routes.py
PYTHONPATH=src python scripts/rehearse_cutover.py
PYTHONPATH=src python scripts/smoke.py
~~~

这些检查用于验证请求边界、交付结果和失败恢复。没有重新评测真实模型质量、完整 Java 网站、Vue 浏览器交互或生产流量。第九轮的真实模型数据仍以[原始记录](ROUND9.md)为准。
