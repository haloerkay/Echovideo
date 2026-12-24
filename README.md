# Echovideo

视频社区与创作者助手。Vue 提供首页、视频播放、个人助手和运行追踪，Java 网站负责账号、视频与互动，Python 助手支持多轮查数、分析片段、生成反馈报告和预览互动草稿。

**当前为可独立运行的迁移预览版。** 仓库已完整收录 [Vue 前端](EchoFrame/front/)、[Java 业务后端](EchoFrame/src/)、[原 Java Agent](EchoFrame/agent/)、[部署配置](EchoFrame/deploy/) 和 [演示素材](EchoFrame/materials/)。普通克隆和下载 ZIP 都能取得这些文件。Python 侧提供同名 HTTP 路由和一组隔离演示数据。网站仍负责授权、业务统计和实际写入。真实网站、模型计费、历史数据迁移与线上切流尚未验收。

[Python 服务](echoagent-python/) · [第三轮验收与兼容差异](docs/ROUND3.md) · [账号分流与回退](docs/ROLLOUT.md) · [原架构与迁移设计](docs/echoagent-python/README.md) · [反馈报告](echoagent-python/src/echoagent/feedback/README.md) · [视频和笔记](echoagent-python/src/echoagent/video/README.md)

## 快速启动

准备 Python 3.11 和 Node.js 22.13+ 或 24。完成普通克隆后，在仓库根目录选择一个命令。首次运行需要联网安装依赖。等待终端提示端口就绪后再打开页面。

```bash
git clone https://github.com/haloerkay/Echovideo.git
cd Echovideo
python3 scripts/run_site.py assistant
```

| 用途 | 命令 | 打开页面 |
|---|---|---|
| 直接提问，Vue 连接 Python，使用本地合成数据 | `python3 scripts/run_site.py assistant` | [个人助手](http://127.0.0.1:8210/agent) |
| 浏览原版首页、视频和 14 段预录问答 | `python3 scripts/run_site.py preview` | [静态体验版](http://127.0.0.1:4173/EchoFrame/) |
| 完整 Java 业务站点、Vue 和 Python 助手 | `python3 scripts/run_site.py dev` | [开发站点](http://127.0.0.1:8080/) |
| 完整站点使用原版 Java Agent | `python3 scripts/run_site.py dev --agent java` | [开发站点](http://127.0.0.1:8080/) |

前两种模式不需要业务中间件。完整站点请先按[启动指南](docs/START.md)准备 JDK 17、MySQL、Redis、MinIO、Elasticsearch、RocketMQ、Canal 和环境变量。可以先加 `--check` 检查本地配置。停止使用 Ctrl+C，已有构建可加 `--skip-build`。

## 手动启动原版前端

在仓库根目录运行以下命令，使用 Node.js 22 或 24 打开本地静态体验版。访问 [http://127.0.0.1:4173/EchoFrame/](http://127.0.0.1:4173/EchoFrame/)。此模式展示原版视频和问答回放。

```bash
cd EchoFrame/front
npm ci
npm run build:pages
npm run preview:pages
```

完整网站使用 [EchoFrame/](EchoFrame/) 作为工作目录。已取得源码可跳过原版文档中的克隆步骤。原版启动顺序和依赖见[完整网站运行指南](EchoFrame/docs/QUICKSTART.md#方式三运行完整网站)。使用 Python Agent 接入业务时，将 8201 端口留给 Python 服务，设置 `ECHO_MODE=business` 和 `ECHO_BRIDGE_URL=http://127.0.0.1:8101/api`，配置单独的数据库并启动业务桥。

## Python 助手演示

在 Python 3.11 环境运行以下命令。网站、原版 Agent 和评测样本均在仓库内。单独运行 Python 演示时不需要 Java 或中间件。

```bash
cd echoagent-python
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock
python -m pip install --no-deps -e .
python scripts/smoke.py
```

演示脚本只在本机临时端口启动服务，检查真实 HTTP 和事件流，最后自动退出。它会忽略进程中的 `ECHO_*` 配置，使用合成素材，不向模型提供商或网站发请求。

保留服务供手动浏览时，在未设置任何业务或模型变量的终端中运行以下命令。默认内存库随服务退出清空。请勿将带固定测试令牌的演示服务暴露在公网。

```bash
python -m uvicorn echoagent.app:app --host 127.0.0.1 --port 8201 --workers 1
```

另开一个终端。首次请求返回 202 以及任务地址。把结果中的 runId 填入第二条请求，sessionId 可用于下轮追问。

```bash
curl -i http://127.0.0.1:8201/api/agent/runs \
  -H 'Authorization: Bearer demo' -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: example-001' \
  -d '{"message":"这条视频昨天有多少条弹幕？","context":{"videoId":"1001"}}'

curl -N -H 'Authorization: Bearer demo' \
  http://127.0.0.1:8201/api/agent/runs/RUN_ID/events
```

[交互式 API 文档](http://127.0.0.1:8201/docs)可查看请求体。需要登录的请求带上 Authorization 头。演示用户 `demo` 管理 1001 和 1002，`other` 管理 2001。另有工程用例身份 `demo-alice` 与 `demo-bob`。新一轮使用新的幂等键。相同键只用于重传相同内容。

| 尝试的问题 | 观察要点 |
|---|---|
| 这条视频昨天有多少条弹幕？ → 那前天呢？ | 上下文传 1001。两天均为 128。比较两份证据中的日期和任务标识 |
| 给这条视频做一份观众反馈报告 → 查看上次报告 | 通过 artifacts 拿到报告 ID，用带鉴权的 reports 接口读取 HTML 或 JSON |
| 只看视频 1001 第 10 秒到第 20 秒发生了什么 | 核对时间范围和画面采样位置 |
| 给视频 1001 生成评论草稿 | 只生成待预览草稿。演示确认只记录模拟回执 |

## 执行边界

```mermaid
flowchart LR
  Client[客户端] --> API[FastAPI]
  API --> Ledger[任务账本]
  Ledger --> Graph[LangGraph]
  Graph --> Query[指标与历史]
  Graph --> Video[视频与笔记]
  Graph --> Jobs[观众反馈任务]
  Graph --> Draft[草稿]
  Query --> Bridge[Java 网站业务桥]
  Video --> Bridge
  Jobs --> Bridge
  API -->|用户确认| Publish[冻结条目及 ID]
  Publish --> Bridge
  Jobs -->|交付前复核| Ledger
  Ledger -->|事件回放| Client
```

网站与 Java Agent 保留原有部署入口。Python 服务以独立进程运行。默认直连选定的 Agent。可在隔离环境另启[按账号分流的网关](docs/ROLLOUT.md)，用不同端口、数据库和独立存储验证双向切换。服务不可达时不会自动转发给另一端。

## 复核

在 `echoagent-python/` 和已激活的虚拟环境内执行。完整测试直接读取仓库内的 `EchoFrame/agent/`。

```bash
python scripts/freeze_contracts.py --check
python scripts/inspect_routes.py
python -m pytest -q
ruff check .
ruff format --check .
python scripts/rehearse_cutover.py
```

## 来源与授权

上游项目由 Tianmu contributors 开发，按 MIT 授权。这里保留原始来源与版本，Python 移植和迁移文档单独维护。参见 [LICENSE](LICENSE)、[NOTICE](NOTICE) 和[原始第三方声明](EchoFrame/docs/THIRD_PARTY.md)。模型服务、第三方素材与用户数据需单独核实使用权限。
