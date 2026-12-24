# EchoVideo 前端

Vue 3 视频平台与 EchoVideo 个人助手。网站后端位于 `EchoVideo/src/`，个人助手可连接 `echoagent-python/` 或 `EchoVideo/agent/`，启动方式见[仓库入口](../../README.md)。

对外标题由 `vue.config.js` 的页面title设置。按用户最新要求，标签页图标使用B站公开首页favicon，页面引用 `public/bilibili-favicon-v1.ico`，同时同步 `public/favicon.ico`。替换图标时更新文件名及 `public/index.html` 引用，避免浏览器复用旧缓存。横幅与图标的原始地址见 `src/assets/img/home/README.md`。

首页使用 EchoVideo 横幅、频道导航与响应式推荐网格；视频卡片和轮播均使用本项目数据。已有分区跳转真实categoryId，其余话题入口进入带关键词的视频搜索，不创建虚构分区。换一换重新请求第一页并轮换该页顺序，保留后续分页顺序；搜索允许游客访问，投稿和个人入口沿用登录校验。

## Trace Studio

安装依赖并运行 `npm run serve` 后，打开开发服务器的 `/trace`（默认 `http://localhost:8080/trace`）。该页面无需登录和后端，可单独验收前端交互。

- 三栏布局：运行信息、可缩放平移的调用图、节点详情。
- 点击调用图、节点列表或时间线中的节点，联动查看输入、输出、耗时、状态、Token 和原始属性。
- 下拉切换正常完成、工具超时两份**合成演示日志**；演示数据不作为场景 C 的实验结果。
- 支持导入 Tianmu TraceEnvelope JSON 数组、JSONL，以及 `{ "spans": [...], "details": { "spanId": { "input": ..., "output": ... } } }` 格式。日志在浏览器本地解析，不上传。
- 原始 JSONL 只有元数据和私有详情引用时，页面明确显示“未提供”，不会加载其他运行的演示输入输出。可用“下载示例日志”查看包含详情的格式。
- 登录用户可按 Trace ID 在线查询已授权的运行和详情；离线示例与本地导入仍可独立使用。运行级 Token 使用汇总口径，不与子节点用量重复相加；缺失 Token 不记为 0，OTel `UNSET` 不记为业务成功。

核心代码：`src/views/trace/TraceWorkspace.vue`、`src/components/trace/` 和 `src/trace/`。数据解析检查包含在 `npm run test:agent` 中。

## 启动

建议使用 Node.js 22.13+ 或 24 和 npm。

```bash
cd EchoVideo/front
npm ci
npm run serve
```

视频详情页右侧的「和助手聊聊」打开运营助手抽屉，复用网站登录凭证并自动携带当前 `videoId`。主界面使用连续对话，查询、澄清、执行进度以及报告预览和下载都在消息中展示。普通提问不自动附加生成报告的要求；页面标题不会作为查询条件注入。首页导航和创作中心不展示助手入口；`/agent` 保留为可独立打开的兼容页面。

对话通过 `sessionId` 连续衔接；抽屉关闭后任务继续执行，重新打开保留当前消息。`assistantRunId` 查询参数可在刷新视频页面时恢复任务。输入框 Enter 发送、Shift + Enter 换行，并避开输入法组词回车。当前业务能力由后端决定，前端不伪造数据或工具结果。

创建任务使用 `{ message, context: { videoId }, sessionId?, replyToRunId? }`。`message` 保留用户原话，视频选择单独传递，避免影响 FAQ 和意图。通用聊天和运营建议可直接回复；数据查询与报告继续由后端校验授权、条件和证据。数据口径与更新时间通过 `answer.dataNotes` 放入折叠的“数据说明”，不重复拼进正文。

最近任务只在当前浏览器按登录用户保存最多 30 条索引，不保存 token 或报告正文。打开任务时会重新向后端鉴权查询；清除浏览器数据后索引会消失。任务和报告是否仍可读取取决于后端保留时间。

已登录用户每天上线可获得 1 枚硬币，按北京时间自然日计算，无需重新登录。根组件在可见页面打开、登录态变化、回到前台、恢复联网及每分钟检查时调用 `POST /api/user/online`；访客与隐藏页面不主动请求，后台失败后重试。领取次数以服务端数据库为准，多标签页不会重复发放。客户端检查不重叠，退出或切换账号后丢弃旧响应；日期切换无需刷新页面。旧库发布前的字段迁移见 [网站部署说明](../deploy/site/README.md)。

## 联调配置

将 `.env.example` 复制为 `.env.local` 按需修改，并重启开发服务器：

| 配置 | 默认值 | 用途 |
| --- | --- | --- |
| `TIANMU_API_PROXY_TARGET` | `http://127.0.0.1:8101` | `/api` 转发至业务后端，保留 `/api` 前缀 |
| `TIANMU_AGENT_PROXY_TARGET` | `http://127.0.0.1:8201` | `/api/agent` 优先转发至 Agent，支持 SSE |
| `VUE_APP_DANMU_WS_BASE_URL` | 开发时为当前主机 `9101`；生产时使用网站同源地址 | 完整弹幕 WebSocket 基址，需带 `/ws/bulletScreen/` 尾路径 |

真实网站登录需配合 Agent 的 `business` 身份适配器使用，后端继续校验用户、视频范围和报告归属。默认 `demo` Agent 仅接受自己的 demo 凭证，不能校验网站 JWT。模型密钥和对象存储密钥配置在服务端。

工作台调用现有接口：`POST /api/agent/runs`、`GET /api/agent/runs/{id}`、`GET /api/agent/runs/{id}/events`、`POST /api/agent/runs/{id}/cancel`、`GET /api/agent/runs/{id}/reports/{artifactId}`。SSE 使用带 Authorization 的 fetch，并以任务快照轮询兜底；报告通过鉴权后放入禁用脚本的 iframe。用户页面只显示执行进度，不加载 Trace 原始输入输出。

## 构建与检查

```bash
npm run test:agent
npm run build
```

产物输出到 `dist/`。`node_modules/` 和 `dist/` 不提交到 Git。

## 生产接入

Vue 开发代理不进入生产产物。生产 Web 服务器需分别代理 `/api/agent/` 和 `/api/`，并为 `/agent` 配置 SPA 回退。可参考 [`deploy/nginx.frontend.conf`](../deploy/nginx.frontend.conf)：复制构建产物到 Nginx 静态目录，将 upstream 地址改成实际业务和 Agent 地址。

SSE 代理需关闭缓存和缓冲，读取超时应大于服务端 60 秒的订阅周期。生产 WebSocket 默认使用网站同源的 `/ws/bulletScreen/`，跟随页面选择 `ws` 或 `wss`。连接独立 WebSocket 域名时，可在构建前设置 `VUE_APP_DANMU_WS_BASE_URL`。后端代理地址改变不需要重新编译；`VUE_APP_` 变量在构建时写入产物。

弹幕连接允许游客接收，发送必须在私有 JSON 帧中带 `authorization`（当前网站 Token）、`videoId`、`content`、`playbackTime`，不在 URL 中携带凭据。后端逐条校验 JWT 与 Redis 当前会话，发送者从凭证取得，视频从连接房间取得；只向未删除、已发布的视频入队。消息 type=3 表示登录失效，type=4 表示参数或发送失败，不清除正常登录态。消息队列和广播不包含 Token。此协议需要前后端一起发布，旧页面需刷新后才能发送；不支持仅凭客户端 userId 发弹幕。浏览器自动响应标准 Ping/Pong 心跳。

房间增量广播使用 `type=5, data=[...]` 批次，每条记录保留原 `bulletId`、`userId`、`text` 和 `playbackTime`。前端一次追加批次中的列表数据，将他人弹幕交给播放器批量追加；同批包含自己的弹幕时继续使用现有发送回显标记。前端仍可接收旧 `type=2` 单条消息。历史弹幕获取、去重合并及一秒等待的发送确认机制在本次房间合批中没有重做。

默认窗口 100 ms、最多 50 条、最多 16384 字节（整个 JSON 帧的 UTF-8 大小），任一条件达到即发送；字节上限不足以放入下一条时先发出当前批次。第一条启动计时，后续消息不会不断延长等待。在线人数、登录失效和错误通知不等待合批。对应业务后端环境变量为 `TIANMU_DANMAKU_BATCH_WINDOW_MS`（1–500）、`TIANMU_DANMAKU_BATCH_MAX_ITEMS`（1–1000）、`TIANMU_DANMAKU_BATCH_MAX_BYTES`（4096–65536），无效配置拒绝启动。新前端兼容旧后端；旧前端不认识批次协议，因此发布时先更新前端，再更新业务后端，并提示已打开旧页面的用户刷新。

## GitHub Pages 静态体验版

从仓库根目录进入 `EchoVideo/front/`，安装锁定依赖后构建和预览。建议使用 Node.js 22 或 24。

```sh
cd EchoVideo/front
npm ci
npm run test:agent
npm run build:pages
npm run preview:pages
```

在本机访问 [体验首页](http://127.0.0.1:4173/EchoVideo/)、[个人助手](http://127.0.0.1:4173/EchoVideo/#/agent) 或 [运行追踪](http://127.0.0.1:4173/EchoVideo/#/trace)。上面的预览命令使用本机 4173 端口，只监听回环地址，支持 MP4 分段读取。可通过 PORT 环境变量更改端口。体验版使用 /EchoVideo/ 和哈希路由，构建目录为 dist-pages。原有 npm run build 仍供后端站点使用。

- 在个人助手选择“查询视频弹幕”，然后点“复述上轮结果”和“那前天呢？”。每轮的“查看执行过程”会定位到对应的 Trace。点击“新对话”可切换到片名更正、镜头概念或长表格案例。
- src/pages/cases.json 和 spans.json 取自本地 Agent v6 RC1 验收，保留 14 段 DeepSeek Flash 演示记录。按场景组合，不保证每次跳转都源自同一个录制会话。显示的日期和性能数字属于录制时的环境。浏览器用加速节奏逐段播放，开启减少动态效果后直接显示结果。未匹配的提问只给出本地提示。
- 公开样本仅提供合成业务数据、已审核的问答及脱敏执行指标。零调用且计量完整的记录按照验收用量补零。重新选样需要一并复核对话与 Span，排除凭据、认证头、身份字段、原始请求及私有推理正文。不得直接复制 target 下的原始日志。
- 运行追踪支持切换示例、输入示例 Trace ID、下载当前示例和导入本地 JSON / JSONL。导入数据只驻留当前页面内存。上限为 8 MB、2000 个 Span。示例对话索引和回放进度在浏览器本地保存，可通过清除站点数据移除。
- 体验版从 materials/videos 复制清单内的 12 段视频，使用本地封面和示例互动数据。访客无需注册。上传、真实发言、实时弹幕、在线账号及模型调用均不在体验范围内。公开发布前需核实所选素材的分发许可。
- 预览目录为 `EchoVideo/front/dist-pages/`，部署时需将其挂载在 `/EchoVideo/`。静态体验版使用本地录制的素材，完整对话请按[启动指南](../../docs/START.md)连接 Agent 服务。
