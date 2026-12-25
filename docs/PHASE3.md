# 第三阶段第一批 · 日指标追问和换片

2026-12-25，上海时间。开发起点为 [haloerkay/round9 的 2a27ece](https://github.com/haloerkay/Echovideo/commit/2a27ece7b7dc06ee3444680867534e8f3c1de3d1)，包含第九轮后的两阶段改动。产品变更集中在 [query.py](../echoagent-python/src/echoagent/query.py)。继续使用 Python 0.9.0 和受理策略 `echovideo-python-v9`，网站与前端代码、HTTP 契约和默认发布开关均保持原状。

## 接手依据

`git ls-remote --symref origin HEAD 'refs/heads/*'` 确认了五个远程分支，默认分支为 `main`。更新远程跟踪引用后，对每个分支运行 `git rev-list --left-right --count <分支>...origin/haloerkay/round9`。下表固定在接手时，后续请重新获取远端状态。

| 远端分支 | 提交 | 该分支独有 | round9 独有 | 主要进度 |
| --- | --- | ---: | ---: | --- |
| `main` | `4688229` | 0 | 8 | 第六轮的持久化恢复与发布幂等 |
| `haloerkay/docs-project-handoff-review` | `be19ba1` | 0 | 6 | 第七轮规划、上下文与记忆 |
| `haloerkay/round7-integration` | `9b74692` | 0 | 5 | 第七轮整合和回读、纠错补强 |
| `haloerkay/round8` | `da4a3e3` | 0 | 4 | 分步工具、业务时间、会话与偏好 |
| `haloerkay/round9` | `2a27ece` | 0 | 0 | 结构化工具、媒体授权、[第一阶段](PHASE1.md)修复和[第二阶段](PHASE2.md)约束统一 |

四个较早分支的提交均为 `round9` 的祖先。仅比较 `round8` 与 `round9` 的 Python 源码和测试就有 62 个文件变化。最新提交用于整理交接，最近一次代码提交为 `10fce9a`。本次直接从该开发分支继续，无需合并旧分支。

## 从失败到复验

| 检查方式 | 基线 | 修复后 | 如何判读 |
| --- | --- | --- | --- |
| 既有固定题，16 组 25 轮 | [交付 3 组，澄清 10 组](phase3-dialog-before.json) | [交付 5 组，澄清 8 组](phase3-dialog-after.json) | 第 1、9 组由澄清变为正确交付。拒绝 1 组、满足不读媒体约束 1 组、未满足 1 组均保持 |
| [Vue 演示](PHASE3-BROWSER.md) | [6/9](phase3-browser-before.json) | [9/9](phase3-browser-after.json) | 演示值均为 128，核对证据日期、目标、补答和页面刷新 |
| [Java 网站、MySQL 与 Python 服务](PHASE3-BUSINESS.md) | [5/8](phase3-business-before.json) | [8/8](phase3-business-after.json) | 直接记录授权和指标 HTTP 请求，正例由 4/7 到 7/7，无权查询未读取指标 |
| Chromium、Vue、Python、Java 网站与 MySQL | [6/9](phase3-browser-site-before.json) | [9/9](phase3-browser-site.json) | 4 个独立会话，6 次成功交付、2 次期望澄清、1 次期望拒绝。按 SQL 实值检查日期及数值 |

这些检查共享部分问题，不能相加。浏览器 A2 在旧版换片澄清后自动绑定 `replyToRunId`，下一次换片被当作补答，未进入预期的权限拒绝分支。网站探针按独立追问提交，旧版即能拒绝 2001。两者没有观测到私有指标泄漏。

### 业务事实

12 月 25 日用临时库构造两条本人视频与一条他人视频。[数据夹具](../echoagent-python/scripts/sessioncheck/daily_probe.py)从数据库按上海日期独立聚合，并与预设值对账。缺行日按零处理。

| 场景 | 问法 | 应得到的结果 |
| --- | --- | --- |
| A1 | 1001 昨天 → 那前天呢 → 再往前一天 | 12 月 24、23、22 日依次为 4、2、0。最后一次仍读取业务数据 |
| A2 | 对比 1001 昨天和前天 → 换成视频 1002 → 换成视频 2001 | 时间按 23 日到 24 日排列。1001 为 2 → 4，1002 为 3 → 1。2001 返回 `FAILED / FORBIDDEN`，无私有证据 |
| A3 | 页面 1001 但指定 1002。另开会话只给昨天要求“分别查”，再补“昨天和前天” | 前者澄清。后者先澄清再查询两天，补答关联原会话及最后待补答运行 |

### 为什么这样处理

- `_previous_metrics` 只接受经过 [Service.prepare](../echoagent-python/src/echoagent/service.py) 复核的相邻成功运行。核对会话、租户、用户、证据归属、视频、日值口径、上海时区、完整性与来源。单日要求匹配 `metricOwner`、`metricDate`。双日要求两份不同证据、两个不同日期和匹配的 `comparedDates`。
- `metric_scope` 将“再往前一天”绑定到上次**单日**回执的日期。跨上海零点仍从回执递推。没有明确起点、页面冲突或超出 30 天范围时请求澄清。若用户改问“昨天”，历史日期过期也可沿用重新授权的目标，实际查询仍限已结束的最近 30 个自然日。
- 明确换片时保留已核验的两天，对新目标重新检查创作者权限并逐日读取。仅历史回指可复用经验证的单日结果。授权失败不会退回旧视频。没有扩大今天、未指定日期和含糊时间范围的处理能力。
- [回归测试](../echoagent-python/tests/test_phase3_metrics.py)覆盖规则、普通工具和分步工具首轮，验证短追问不额外调用模型。还包括权限撤回、错配或重复证据、窗口边界、页面冲突、交付前中断与重启。初版另发现旧日超过 30 天时会连带丢掉明确改问新日期的目标，已用两个先失败的测试修复。

## 复验步骤

### 本地回归

在 `echoagent-python/` 中使用 Python 3.11、[锁定依赖](../echoagent-python/requirements.lock)和 `PYTHONPATH=src`。先在不含业务配置的终端运行。报告路径需为新文件，避免覆盖首测。

```powershell
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
New-Item -ItemType Directory -Force -Path build | Out-Null
python -m pytest -q --tb=short tests/test_phase3_metrics.py tests/test_phase3_site.py
python scripts/evaluate_dialog_v9.py --output "build/dialog-$([guid]::NewGuid()).json"
python scripts/freeze_contracts.py --check
python scripts/inspect_routes.py
python -m ruff check src tests scripts
python -m ruff format --check src tests scripts
```

Windows 首次运行时，Git 自动将固定题集转为 CRLF，脚本在校验摘要时停止。已在[夹具目录](../echoagent-python/scripts/fixtures/.gitattributes)指定 JSON 检出为 LF。确认题集与仓库原文件逐字节相同后才运行。没有更改题目、摘要常量或评分规则。`fixture_sha256` 在前后两次相同，`source_sha256` 仅代表评测器指定的五份工作区源码，可能随检出换行变化。

### 使用实际业务数据的浏览器验收

1. 按[网站复验](PHASE3-BUSINESS.md#复验)准备 JDK 17、MySQL 8.0 和网站 Maven 测试类路径。按[浏览器复验](PHASE3-BROWSER.md#复验)准备 Node、Playwright 与 Chromium。下面使用普通 Vue 构建，已有同一源码构建时可跳过安装和构建。本次复用的目录为 `EchoVideo/front/build/round7-front`。
2. 在仓库根目录的 PowerShell 终端执行。`JAVA_HOME` 和 `MYSQL_HOME` 分别指向安装目录，Node 需能解析 `playwright`。命令生成独立临时数据库、测试账号和登录凭据。不要传入已有业务库。`--browser-dist` 只使用自己构建的可信前端。

```powershell
Push-Location -LiteralPath EchoVideo/front
try {
    npm ci --ignore-scripts --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { throw '前端依赖安装失败' }
    npm run build -- --dest build/phase3-front
    if ($LASTEXITCODE -ne 0) { throw '前端构建失败' }
} finally { Pop-Location }
Set-Location -LiteralPath echoagent-python
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
$report = "build/site-$([guid]::NewGuid()).json"
uv run --no-project --isolated --python 3.11 --with-requirements requirements.lock python scripts/sessioncheck/check.py --jdk-home $env:JAVA_HOME --mysql-home $env:MYSQL_HOME --daily-output $report --browser-dist ../EchoVideo/front/build/phase3-front
$LASTEXITCODE
```

[启动脚本](../echoagent-python/scripts/sessioncheck/check.py)为浏览器单独运行[业务模式 FastAPI 与 Vue 静态资源](../echoagent-python/scripts/sessioncheck/browser_probe.py)。[Playwright 脚本](../echoagent-python/scripts/browsercheck/metrics.cjs)通过页面内的同源请求调用 Java 登录接口，使用返回的 JWT 打开助手，再用真实输入框和发送按钮提交。核对请求体、终态、SSE 顺序、唯一末尾 `DONE`、用户可读证据和页面文字，并刷新四个会话分别检查末轮。没有点击网站登录表单。

初次联调时，浏览器演示和网站读桥分别保存了失败记录。连通浏览器与真实网站控制器后，另用 `git archive` 导出 `2a27ece` 的 Python 服务源码，将 `PYTHONPATH` 指向归档的 `src`，确认导入路径后用相同脚本回放基线。使用独立 MySQL 实例和相同数据分布，未复用上次登录状态。基线 6/9 的退出码为 1，报告保留。修复 30 天边界后再次执行，9/9 的报告与首次成功记录逐字节一致。

## 验收范围与下一批

- 最终版本按文件名排序，将 82 个 Python 测试文件轮流分配给四组，分别通过 379、421、290、367 项，合计 **1,457/1,457**。含新增 34 项。Ruff 检查和格式校验通过，冻结清单匹配，49 条路由匹配。开发中另跑过离线行为 33/33、硬退出 5/5、HTTP/SSE 冒烟及离线分流回退演练，不与全量相加。
- 本批业务验收使用真实 Java 网站控制器、JWT、隔离 MySQL 8.0.45、Python 服务及 Chromium。在线会话使用内存替身，业务数据为合成记录。未接外部模型、真实 Redis、对象存储或真实发布，未做同题 Java Agent 对照。没有部署或切换流量。
- 固定题第 2 组“视频1002也帮我看看”仍需要澄清。第 5 组“今天呢”要求未结束的当日值，继续记为未满足。若支持当天统计，先定义数据截止时间、完整性和展示口径。
- 继续[交接清单](../HANDOFF.md#第三阶段计划)中的 A4。分别生成反馈与视频内容报告，再检查回读能否准确绑定原始运行、证据、媒体版本和已有产物。
