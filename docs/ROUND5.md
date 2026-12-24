# 第五轮验收与替换范围

2026-12-24 · EchoVideo Agent 0.5.0 · [功能逐项对照](PARITY.md) · [本机启动](START.md) · [第四轮基线](ROUND4.md)

**可用于本地演示、源码学习和隔离业务联调。仍建议保留 Java Agent 作为对照和回退端。** 本次核对的对象是 Python Agent。Vue 网站和 Java 业务服务继续使用项目中已有的实现，未计入替换比例。

## 如何理解还原度

[功能清单](PARITY.md#按用户操作核对)覆盖 15 组用户操作，每组都能定位到 Python 实现。按每组最需要关注的问题分类，7 组部分对齐，3 组有明确策略差异，3 组尚未完整移植，2 组还需接入真实环境验收。另列 4 组工程机制。分类用于找缺口，各组的复杂度不同，无法据此给出整套系统的百分比。

本轮在同机通过回环地址对照仓库内的 Java Agent 0.7.0-SNAPSHOT `demo` 和 Python 0.5.0 演示服务。使用演示账号和合成数据，无付费模型调用。两端独立创建任务，只有“那前天呢？”沿用紧邻的会话。原始 10 条保留，另加 10 条，便于区分样例变化和行为变化。

| 检查项 | 默认策略 | 要求画面证据 | 计数口径 |
| --- | --- | --- | --- |
| 只读请求 | 7 / 7 | 7 / 7 | 状态码与 JSON 正文相同，含一次预期的 403 |
| 日指标证据 | 3 / 3 | 3 / 3 | 两端均成功，视频、日期、指标、值、时区、完整性标记一致 |
| 指定区间统计 | 3 / 4 | 3 / 4 | 视频、范围、条数、参与人数和 12 个分桶一致 |
| 第四轮原有 10 条 | 7 / 10 | 8 / 10 | 状态、错误码、停止原因同时一致 |
| 本轮扩展至 20 条 | 11 / 20 | 12 / 20 | 同一终态口径，包含上面的 10 条 |

**55% 和 60% 只表示这 20 条演示对话的终态一致率。** 终态一致仍可能有答案、工具过程、字段和统计范围的差异。Java 演示适配器和业务模型的能力不同，同一输入触发不同分支时，不能仅凭 Python 成功就断言回答正确。

### 哪些样例有差异

| 样例 | Java 演示版 | Python 版 |
| --- | --- | --- |
| 日指标后追问“那前天呢？”、直接查前天 | 要求澄清 | 沿用同一视频或读取明确编号，按上海日期查数 |
| 指定起止日期但没有小时和分钟 | 要求给出单日 | 按首日零点到末日次日零点计算 |
| 比较昨天与前天 | 要求澄清 | 返回两条日指标证据与差值 |
| 问第 2 秒到第 6 秒的画面 | 要求澄清 | 返回限定片段的演示采样与转写 |
| 生成评论草稿 | 要求澄清 | 生成 3 条可编辑演示草稿，等待确认 |
| 查看已发布视频 | 要求澄清 | 返回当前账号的演示目录 |
| “你记得我什么？” | 要求澄清 | 在新演示账号返回无匹配记忆 |
| 缺画面时生成观众反馈报告 | 暂停等待确认 | 默认交付留言报告。加 `--require-visual` 则暂停，复用前次授权快照继续 |

前七行对应 8 条样例。默认策略另有最后一条差异。其余 11 条包括能力问答、3 次明确查数、缺视频、无权限、无日期总览、3 种区间汇总和错误日期。详细输入见[对照脚本](../echoagent-python/scripts/compare_demo.py)。

### 统计口径

- **“过去 7 天”**　原版 [TaskTimeText.completeSevenDays](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/TaskTimeText.java#L178-L181) 截至上海当天零点。首次联调发现仅比较区间长度会漏掉起止偏移，已修复实现和检查。最终对照的起止时间、120 条弹幕、35 名参与用户及 12 个时间桶一致。
- **“全部留存”与精确起止时刻**　全部从上海时间 1970-01-01 开始，两次独立受理的结束时刻允许相差至多 60 秒。明确写出的时间戳要求完全相同。两种样例都通过。只写两个日期时 Java 演示版未提供可比回执。
- **未写日期**　原版[场景定义](../EchoVideo/agent/eval/scenarios.json#L37-L45)要求向前七天，[Java 演示解析器](../EchoVideo/agent/src/main/java/com/tianmu/agent/preparation/DanmakuReportTask.java#L45-L53)默认全部。Python 保留场景要求的滚动七天。两版都成功返回 120 条合成弹幕，实际统计范围不同。
- **证据**　[时间解析](../echoagent-python/src/echoagent/windows.py)与[聚合校验](../echoagent-python/src/echoagent/query.py#L220-L316)为直接查询和模型规划提供同一组时间条件。聚合中核对真实来源、视频、起止、分桶次序与总数，屏蔽用户昵称和原文样本。详见[时间与证据回归](../echoagent-python/tests/test_windows_v5.py)。

## 在页面复核

在仓库根目录执行 `python3 scripts/run_site.py assistant`，打开 [个人助手](http://127.0.0.1:8210/agent)。使用固定本机演示身份，重启清空会话。以下两张图均来自本轮浏览器实际运行。

| 主动保存与回读 | 真实查询对应的 Trace Studio 页面 |
| --- | --- |
| [![记忆整理完成与引用](images/memory-job.png)](images/memory-job.png) | [![本地查数任务及工具节点](images/trace-query.png)](images/trace-query.png) |

1. 发送“请记住我的偏好：解释前先给示例”。展开“记忆整理”，核对新增 1 条。再问“你记得我的什么偏好？”，能看到原文和引用。自动整理与主动保存分别控制，受理与交付都检查授权。[使用边界](MEMORY.md)
2. 发送“分析视频1001第0分02秒到第0分06秒的画面”。核对采样点位于片段内。播放位置与留言发送日期分开解析，含无效区间的草稿和报告可以先澄清。[片段解析](../echoagent-python/src/echoagent/video/playback.py) · [交互回归](../echoagent-python/tests/test_video_v5_playback.py)
3. 发送“查询视频1001过去三天的弹幕数”，再查昨天。展开“查看过程”，点击“查看运行追踪”，可看到本次任务和 `query_video_metrics` 工具。无模型调用时不虚构模型耗时或 token。[字段及隐私边界](TRACE.md)
4. 发送“给视频1001生成过去两周的观众反馈报告”，打开报告。再发“给视频1001生成评论草稿”，应看到 3 个编辑框。浏览器验收停在预览，真实数据库测试使用独立的临时业务环境。

## 工程验证

| 入口 | 本轮结果 |
| --- | --- |
| Python 服务 | 349 项测试通过。Ruff 检查、格式检查、依赖一致性、本机 HTTP 冒烟和离线回退检查通过 |
| Vue | 197 项测试通过，常规与静态两种构建通过。修改的两个 Vue 文件通过 ESLint。构建仍有上游依赖、浏览器数据与旧 CSS 语法警告 |
| 启动器 | 复用本轮构建启动 `assistant` 和 `preview`。浏览器实际完成上述流程。预览首页能访问，12 段视频均返回 HTTP 206 且首 128 字节与素材相同 |
| [接口与离线评测](EVALUATION.md) | 49 组方法与路径匹配，21 个工具和 8 个技能的冻结描述核对通过。24 个场景、7 个工程定义映射到 33 项去重检查，均通过，部分与全量测试重复 |
| [业务读取](../echoagent-python/scripts/bridgecheck/README.md) | 在 MySQL 8.4.2 临时库中复核 24 份 NDJSON、12 份日指标。另经两套 Java 序列化设置联调 6 次日指标、4 次区间查询、2 份报告，覆盖空视频、重启、跨账号和撤权。首次并发跑多个构建时 JDBC 握手超时，限制测试 JVM 编译与 CPU 并发后复跑通过，未放宽网站连接超时 |
| [业务写入](../echoagent-python/scripts/writecheck/README.md) | Java 服务在临时 MySQL 中写入 4 条评论和 4 条弹幕，复核重复请求、并发确认、冲突回滚、撤权和提交后超时 |
| [切换与回退](ROLLOUT.md) | Java → Python → Java 四次运行通过，检查证据、会话、报告、事件续读、冻结和旧键拒绝。使用已有 Java 构建，未重跑完整 Java 测试集 |

双版本对照可按[第四轮方法](ROUND4.md#java-与-python-对照)启动独立的 Java 演示实例。在已安装 Python 服务的虚拟环境中运行以下命令。

```sh
cd echoagent-python
python scripts/compare_demo.py --demo-port 18121 --extended --verbose
python scripts/compare_demo.py --demo-port 18121 --extended --verbose --require-visual
python scripts/evaluate.py --output build/evaluation.json
python -m pytest -q
```

[脚本](../echoagent-python/scripts/compare_demo.py)会打印差异。退出成功只对指定日指标和脚本内部断言负责，需查看分项结果。不同时间运行应避免跨上海自然日。

## 完整站点的边界

本轮没有启动所有业务中间件或使用真实用户。受控身份下的业务桥验证未覆盖真实 JWT、Redis 会话、RocketMQ、Canal、Elasticsearch、MinIO 全链路。未调用外部付费模型、真实 ASR、视觉模型和 Milvus。未将 Java 历史库或在途任务导入 Python，未压测或切换线上服务。完整站点依赖、发布限制与启动顺序见[开发站点说明](START.md#完整开发站点)。
