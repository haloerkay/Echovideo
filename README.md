# Echovideo

面向视频创作者的 Python 助手。作者可以查询视频指标、追问上轮数据、定位视频片段、分析评论和弹幕、打开带原文的反馈报告，并在预览草稿后单独确认发布。

**当前为可独立运行的迁移预览版。** 网站与原 Java Agent 固定在 [EchoFrame 的这个提交](https://github.com/blackirlsama/EchoFrame/tree/a9fefd49560f81ecfe11364281d4678161daa8b5)。Python 侧提供同名 HTTP 路由和一组隔离演示数据。网站仍负责授权、业务统计和实际写入。真实网站、模型计费、历史数据迁移与线上切流尚未验收。

[Python 服务](echoagent-python/) · [实施状态与兼容差异](docs/STATUS.md) · [原架构与迁移设计](docs/echoagent-python/README.md) · [反馈报告](echoagent-python/src/echoagent/feedback/README.md) · [视频和笔记](echoagent-python/src/echoagent/video/README.md)

## 本机演示

在 Python 3.11 环境运行以下命令。完整检出使用 Git 子模块，锁定上游网站、原版 Agent 和评测样本。单独运行 Python 演示时不需要 Java 或中间件。

```bash
git clone --recurse-submodules https://github.com/haloerkay/Echovideo.git
cd Echovideo/echoagent-python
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

网站与 Java Agent 保留原有部署入口。Python 服务以独立进程运行。暂未配置自动路由或自动回退。并行对照时选择不同端口和数据库，禁止向两边重放同一笔写入。

## 复核

在 `echoagent-python/` 和已激活的虚拟环境内执行。完整测试需要上游子模块。若只检出了外层仓库，在仓库根目录运行 `git submodule update --init`。

```bash
python scripts/freeze_contracts.py --check
python scripts/inspect_routes.py
python -m pytest -q
ruff check .
ruff format --check .
python scripts/rehearse_cutover.py
```

## 来源与授权

上游项目由 Tianmu contributors 开发，按 MIT 授权。这里保留原始来源与版本，Python 移植和迁移文档单独维护。参见 [LICENSE](LICENSE)、[NOTICE](NOTICE) 和子模块内的第三方声明。模型服务、第三方素材与用户数据需单独核实使用权限。
