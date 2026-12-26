<div align="center">

<img src="EchoVideo/images/readme/echovideo.svg" width="315" alt="EchoVideo">

**一个带创作者 AI 助手的视频社区**

从一句「昨天有多少条弹幕？」开始，沿着观众的原话找到值得修改的片段，写好回复，再决定是否发送。

[快速启动](#快速启动)　·　[创作者工作台](#创作者工作台)　·　[系统架构](#系统架构)　·　[功能对照](docs/PARITY.md)　·　[网站与模型实测](docs/PHASE3.md)　·　[开发指南](docs/START.md)　·　[工程交接](HANDOFF.md)

</div>

[![EchoVideo 视频社区首页](EchoVideo/images/readme/home.png)](docs/START.md)

## 快速启动

想直接和助手对话，准备 Python 3.11+、Node.js 22.13+ 或 24 LTS 和 npm。首次运行会联网安装依赖并构建页面。

```sh
git clone --branch main https://github.com/haloerkay/Echovideo.git
cd Echovideo
python3 scripts/run_site.py assistant
```

打开 [个人助手](http://127.0.0.1:8210/agent)，发送 **查询视频1001昨天的弹幕数**，再追问 **那前天呢？**。尝试比较两次回答中的日期，点击「查看过程」核对查询记录。

这个模式用 Vue 页面连接本机 Python 服务，使用固定演示账号与合成数据。无需模型密钥、Java 或数据库服务。重启后清空会话，确认草稿也只会模拟发送。想试试画面缺失时的确认流程，可以在启动命令末尾加 `--require-visual`。

如果本机已有兼容工具调用的模型服务，可以[让模型参与工具选择](docs/START.md#接入本机模型)。页面和账号保持不变，消息与演示材料将发给指定的本机端口。默认启动不会发送。

| 想体验什么 | 在仓库根目录运行 | 本机入口 |
| --- | --- | --- |
| 浏览首页、播放视频、查看预录问答 | `python3 scripts/run_site.py preview` | [视频社区](http://127.0.0.1:4173/EchoVideo/) |
| 自由提问、生成新报告、编辑草稿 | `python3 scripts/run_site.py assistant` | [个人助手](http://127.0.0.1:8210/agent) |
| 登录开发站点，使用 Python 助手 | `python3 scripts/run_site.py dev` | [开发站点](http://127.0.0.1:8080/) |
| 在同一套前端对照 Java Agent | `python3 scripts/run_site.py dev --agent java` | [开发站点](http://127.0.0.1:8080/) |

前两项可独立运行。完整开发站点需要 JDK 17、业务中间件和隔离数据库，请按[启动指南](docs/START.md)准备，先运行 `python3 scripts/run_site.py dev --check`。用 Ctrl+C 停止，已有可用构建时可加 `--skip-build`。

## 视频社区

在首页选择分区，进入播放页观看视频与弹幕，再到作者主页浏览其他投稿。静态预览内置 12 段视频和 14 段问答回放。开发站点支持账号登录、投稿、搜索、收藏、评论与实时弹幕。

| 播放页 | 作者主页 |
| --- | --- |
| ![视频播放、弹幕与评论](EchoVideo/images/readme/watch.png) | ![作者空间与投稿列表](EchoVideo/images/readme/profile.png) |

## 创作者工作台

| 试着问助手 | 可以核对什么 |
| --- | --- |
| 查询视频1001昨天的弹幕数 → 那前天呢？ | 是否沿用同一视频，是否按上海时间切换了业务日 |
| 查询视频1001过去7天的弹幕数 | 对照完整自然日的起止边界、总条数和参与人数 |
| 分析视频1001第0分02秒到第0分06秒的画面 | 核对播放区间、采样点和区间转写 |
| 请记住我的偏好 → 先举例 → 请记住我的偏好：先讲原理 → 你记得我的什么偏好？ | 首轮等你补充，之后可查看保存作业和更新后的偏好。[删除来源会话的影响](docs/MEMORY.md#第七轮增量) |
| 给视频1001做一份观众反馈报告 | 报告中的主题、留言样本与时间分布，哪些结论有原文支撑 |
| 给视频1001生成评论草稿 | 逐条预览、修改和勾选，只有明确确认的内容才会进入发送流程 |

| 多轮查数 | 观众反馈报告 |
| --- | --- |
| ![同一会话中切换查询日期](EchoVideo/images/readme/chat.png) | ![报告中的反馈主题和样本](EchoVideo/images/echovideo-assistant-current.png) |

<details>
<summary>查看互动草稿与移动端页面</summary>

![预览和编辑互动草稿](EchoVideo/images/readme/draft.png)

<p align="center">
  <img src="EchoVideo/images/readme/mobile-chat.png" width="36%" alt="移动端个人助手">
  <img src="EchoVideo/images/readme/mobile-trace.png" width="36%" alt="移动端运行追踪">
</p>

</details>

### Trace Studio

展开助手回复下方的「查看过程」，点击「查看运行追踪」即可沿时间线查看工具调用和交付结果。详见[本次查询的实测页面](docs/ROUND5.md#在页面复核)。下图来自静态预览的示例追踪。用它对照连续两次查数，能看出助手何时复用已有结果，何时需要重新查询。

[![Trace Studio 任务执行图与调用详情](EchoVideo/images/readme/trace.png)](docs/START.md)

## 系统架构

```mermaid
flowchart TB
    Web["Vue 3 · 播放器与创作者工作台"] -->|网站 API| Site["Java 17 · Spring Boot"]
    Web <-->|WebSocket| WS["Netty 弹幕服务"]
    WS --> MQ["RocketMQ"] --> Consumer["弹幕消费与幂等写入"] --> DB[("MySQL")]
    Site --> DB
    Site --> Storage["MinIO 媒体文件"]
    DB -. binlog .-> CDC["Canal"] --> Index["Redis 缓存与 Elasticsearch 索引"]
    Site --> Index
    Web <-->|HTTP / SSE| Agent["Python · FastAPI + LangGraph"]
    Agent -->|校验权限、查询、确认写入| Bridge["Java 业务桥"]
    Bridge --> Site
    Agent --> Log[("独立任务库与报告存储")]
    Agent -. 可选 .-> Model["模型服务"]
```

- **实时弹幕**　Netty 管理播放连接和广播，RocketMQ 将弹幕交给消费者写入 MySQL。Canal 订阅业务变更，更新缓存和搜索索引。详见[网站架构](EchoVideo/docs/ARCHITECTURE.md)。
- **查询与生成**　Java 网站负责身份、资源权限和业务事实。Python 服务编排工具调用，保存任务事件与证据，前端通过 SSE 接收进度。模型可选，演示模式可在本地完成查数和规则分析。
- **写入边界**　助手生成评论或弹幕草稿，用户可以编辑并确认选中的条目。实际写入前重新校验权限。开发启动器默认关闭 Python 的真实发布能力。
- **任务恢复**　文件 SQLite 或 MySQL 可以保留只读查询和待交付回答的检查点。服务重启后复核权限、任务和用量，无法确认结果的模型调用会停止。默认内存演示不保留重启前的数据。
- **双版本运行**　Python 和 Java Agent 共用前端接口，独立保存运行数据。开发时按启动参数选择一个服务。隔离联调可按[分流与回退指南](docs/ROLLOUT.md)让不同账号分别使用两端，每个账号同时只向一端写入。

## 源码与文档

普通克隆即包含完整源码、前端、部署文件和演示素材，无需初始化 Git 子模块。

| 从哪里开始 | 相关入口 |
| --- | --- |
| 浏览网站实现 | [Vue 前端](EchoVideo/front/) · [Java 业务后端](EchoVideo/src/) · [部署配置](EchoVideo/deploy/) · [演示素材](EchoVideo/materials/) |
| 了解助手编排 | [Python 服务与开关](echoagent-python/) · [任务约束、工具与恢复](docs/PHASE2.md) · [原生工具](docs/NATIVE.md) · [个人记忆](docs/MEMORY.md) |
| 规划与护栏 · 第 1–2 轮 | [100 题盲测基线](docs/BLIND-EVAL-V1.md) · [双端差异裁决](docs/PARITY-DECISIONS.md) · [规划设计](docs/PHASE4-DESIGN.md) · [只读影子对照](docs/PHASE4-SHADOW.md) |
| 自主执行 · 第 3–4 轮 | [自主查数与换片](docs/PHASE4-AUTONOMOUS-R3.md) · [视频、反馈报告、草稿与同站对照](docs/PHASE4-AUTONOMOUS-R4.md) |
| 记忆与运行时 · 第 5–6 轮 | [长对话、记忆与媒体](docs/PHASE5-MEMORY-MEDIA.md) · [SSE、数据库迁移、回退与后台任务](docs/PHASE6-STORAGE-RUNTIME.md) |
| 自主规划 · 第 8 轮 | [跨轮回指、转写、目录消歧与受控顺序执行](docs/PHASE4-AUTONOMOUS-R8.md) · [五组回归](HANDOFF.md#五组回归与影子对照) |
| 多进程 · 第 9 轮 | [MySQL 连接池、Redis 通知与独立 Worker](docs/PHASE6-CONCURRENCY-R9.md) · [部署与回退](HANDOFF.md#拆分启动和单写回退) · [离线迁移](HANDOFF.md#规范化存储离线迁移) |
| 接口与站点 · 第 11 轮 | [49 个 HTTP 端点、SSE 格式与真实 Java 站点四进程联调](docs/PHASE7-CONTRACT-SITE-R11.md) |
| 报告与性能 · 第 12 轮 | [反馈原文溯源、私有视频笔记、SSE 增量读取与到期索引](docs/PHASE7-DEPTH-PERF-R12.md) |
| 运维与切换 · 第 13 轮 | [Trace 上下文与死信处理、Java 历史迁移、同站灰度与回切](docs/PHASE7-TRACE-MIGRATION-R13.md) |
| 历史专项 · ROUND9 | [模型与工具实测](docs/ROUND9.md) · [多轮对话](docs/ROUND9-DIALOGUE.md) · [偏好召回](docs/ROUND9-RECALL.md) · [媒体授权与联调](docs/ROUND9-BUSINESS.md) |
| 历史专项 · ROUND8 | [分步工具与实际模型](docs/ROUND8.md) · [日期、来源与业务数据](docs/ROUND8-PARITY.md) · [偏好盲测](docs/ROUND8-RECALL.md) · [Redis 会话与撤权](docs/ROUND8-BUSINESS.md) |
| 复现第七轮补强 | [任务、记忆、历史授权与恢复](docs/ROUND7-INTEGRATION.md) · [双端会话与持久化复验](docs/DIALOGUE_EVAL.md) |
| 历史专项 · ROUND7 | [真实模型的 19 轮对照](docs/ROUND7-MODEL.md) · [偏好召回与误带](docs/ROUND7-RECALL.md) · [网站登录、撤权及进程恢复](docs/ROUND7-BUSINESS.md) |
| 追踪一份报告 | [视频分析与笔记](echoagent-python/src/echoagent/video/README.md) · [反馈分析与恢复](echoagent-python/src/echoagent/feedback/README.md) |
| 对照两种实现 | [Java Agent](EchoVideo/agent/) · [Java 版指南](EchoVideo/README.md) · [迁移设计](docs/echoagent-python/README.md) |
| 验证中断后行为 | [进程强制退出实验](docs/CRASHCHECK.md) · [草稿确认与重试](docs/PUBLISH.md) |
| 复核行为与差异 | [第七轮任务规划、长对话与个人记忆](docs/ROUND7.md) · [多轮对照](docs/ROUND7.md#多轮对照) · [离线评测](docs/EVALUATION.md) · [第六轮验收](docs/ROUND6.md) · [功能差距](docs/PARITY.md) · [灰度与回退](docs/ROLLOUT.md) |

**2026-12-26 第 14 轮全量验收**　Python **3,404/3,404**，前端助手 **206/206**。49 个公开端点均覆盖成功和未登录场景，请求校验错误统一返回 400。22 个业务桥、21 个工具和 8 项技能保持原契约。

默认沿用规则路径与单写存储，真实发布关闭。[自主 v3](docs/PHASE4-AUTONOMOUS-R8.md) 的确定性桩通过已用于调试的 100 题，含 70 个交付正例、10 个澄清和 20 个保护场景。强模型泛化仍需独立新题验证。

- [真实 Java 站点联调](docs/PHASE7-CONTRACT-SITE-R11.md)用 2 个 API 和 2 个 Worker 验证同机双向 TLS 凭据交接、续权和故障接管。
- [同站灰度演练](docs/PHASE7-TRACE-MIGRATION-R13.md)完成 Java → Python → Java 回切。7 个运行共 84 帧，每个运行仅一个 `DONE`，发布桥调用为 0。
- [历史资产回读](docs/PHASE7-HISTORY-R15.md)和[第 16 轮恢复机制](docs/PHASE7-RECOVERY-R16.md)补齐撤权后的历史回放限制、跨会话记忆整理、混合音画笔记及两次停写之间的数据核对。这两轮仅做工程回归。
- [第 17 轮自适应准备与恢复](docs/PHASE7-ADAPTIVE-R17.md)增加了单日追问、历史报告原文检索、跨进程视频分析合并和停写期间的候选库增量同步。自适应准备与联合识别默认关闭，未接入外部模型或运行评测。
- [第 18 轮源码差异审计](docs/PHASE7-SOURCE-AUDIT-R18.md)补齐了作品定位、缺失的数据说明、用原快照生成报告、历史原话交付和个人记忆查询。Python 功能测试 3,942 项通过（含新增 204），前端助手 206/206。未接入外部模型或运行能力评测。

演练切换时短暂停用网关，历史迁移另在停写的隔离库中验证。生产切换前仍需核对业务账号映射、备份和目标规模下的导入耗时。详见[工程交接](HANDOFF.md)。

## 来源与授权

Java 网站、前端与 Java Agent 基于 Tianmu contributors 的 MIT 授权项目，保留[上游来源和版本](NOTICE)。Python 服务在本仓库独立实现。使用前请阅读 [LICENSE](LICENSE)、[原作者声明](EchoVideo/NOTICE) 与[第三方素材说明](EchoVideo/docs/THIRD_PARTY.md)。
