# 第三阶段 A6 · 换账号、资源换版、删除与注销

2026-12-25，Windows，代码基线 `69c9544`。在同一份合成视频报告上复核六个读取入口，再替换媒体、生成新报告并注销。**[实际 HTTP 记录](phase3-access.json)的 36 个状态码均符合预期。** 这是六种状态与六个入口的组合，属于同一次隔离实验。

## 各入口实测

| 读取时的状态 | 快照 | SSE | 产物列表 | 证据 | 报告 HTML | 会话消息 |
| --- | --- | --- | --- | --- | --- | --- |
| 作者持有效会话 | 200 | 200 | 200 | 200 | 200 | 200 |
| 另一账号读取作者原记录 | 404 | 404 | 404 | 404 | 404 | 404 |
| 视频软删除后作者读原记录 | 403 | 403 | 403 | 403 | 403 | 403 |
| 恢复视频、覆盖同名媒体后读旧版 | 409 | 409 | 409 | 409 | 409 | 409 |
| 注销后读旧版 | 401 | 401 | 401 | 401 | 401 | 401 |
| 注销后读新版 | 401 | 401 | 401 | 401 | 401 | 401 |

[媒体探针](../echoagent-python/scripts/sessioncheck/media_probe.py)还核对以下行为。

- 第一次报告读取 500、1500、2500、3500 毫秒的红红蓝蓝四帧。复用同一 SQLite 账本重建 Uvicorn 应用后，同一幂等键指回原运行，再次生成报告命中缓存，额外视觉调用为零。另一个账号即使能看公开视频，也不能读取作者的已有报告。视频改为私有后，另一账号新建的分析请求也被拒绝。
- 删除、换版、注销后使用原键重投，分别得到 `FORBIDDEN`、`VIDEO_VERSION_CHANGED`、`UNAUTHORIZED`。旧报告正文和帧数据不会出现在对应的错误响应中。读旧版单帧和旧版转写都返回 409。旧索引从 `READY` 变为 `STALE` 且不再提供片段。新报告顺序为蓝蓝红红。两版共两次本机视觉请求。
- 处理授权独立于登录。复验[处理授权探针](../echoagent-python/scripts/sessioncheck/processing_probe.py)，撤下并重新公开后代数由 0 变为 2，旧授权不再可用。撤销接口依次使用无凭据、只有用户 JWT、错误服务令牌、正确服务令牌，分别返回 401、401、401、200。数据库只有一条撤销记录。

## 如何验证同名换版

[Java 业务层](../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/BusinessVideoContent.java)通过实际 MinIO Java 客户端获取对象元数据，以对象名、ETag、字节数、时长生成版本。两份四秒静音片在此次 FFmpeg 运行中均为 9,333 字节，桶、对象名、视频记录、时长均不变。替换后 ETag 随内容改变，Java 重新计算出不同版本。读取报告时，[Service.record 和 check_meta](../echoagent-python/src/echoagent/service.py)复核历史授权和视频证据，[视频桥](../echoagent-python/src/echoagent/video/bridge.py)回查当前源。旧版回执失效由业务代码判定，探针没有预置版本号或 409 响应。

- 实际运行了 JDK 17、Spring MVC 测试站点、JWT、临时 MySQL 8.0.45、FFmpeg 9.0.2、Python 3.11、FastAPI/Uvicorn、文件 SQLite 和回环 HTTP。只创建合成账号与临时数据，未连接发布服务或真实用户资料。
- **本次未启动 Redis 或 MinIO 服务端。** 网站在线会话由[内存夹具](../echoagent-python/scripts/sessioncheck/BridgeSite.java)提供。对象读取使用[仅支持一个测试对象的 HTTP 替身](../echoagent-python/scripts/sessioncheck/access_probe.py)，响应桶区域查询和合成片的 HEAD、GET。请求仅检查本次夹具客户端标记，不验签，不模拟存储端权限、过期或持久性。视觉服务通过 JPEG 中心像素判断颜色，不能评估大模型、对白或 ASR。未运行浏览器。
- 与[第九轮真实 Redis、MinIO 实验](ROUND9-BUSINESS.md)分别记录。若要验证本轮代码在真实服务端的行为，按下节替换运行参数。

## 复验命令

在仓库根目录预设 `JAVA_HOME`、`MYSQL_HOME` 和指向可执行文件的 `FFMPEG`。分配新的输出路径，保留 Python 断言。站点类路径由 Surefire 生成。

```powershell
$env:MAVEN_OPTS = '-Dfile.encoding=UTF-8'
mvn -B -ntp -f EchoVideo/pom.xml '-Dtest=JwtUtilTest,JWTInterceptorTest' test
if ($LASTEXITCODE -ne 0) { throw '站点编译或测试失败' }
Set-Location -LiteralPath echoagent-python
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
$report = "build/access-$([guid]::NewGuid()).json"
uv run --no-project --isolated --python 3.11 --with-requirements requirements.lock python scripts/sessioncheck/check.py --jdk-home $env:JAVA_HOME --mysql-home $env:MYSQL_HOME --ffmpeg $env:FFMPEG --fixture-object-store --access-output $report
```

[启动脚本](../echoagent-python/scripts/sessioncheck/check.py)的 `--access-output` 单独运行 A6。可用 `--minio-server $env:MINIO_SERVER` 取代 `--fixture-object-store`，可追加 `--redis-server $env:REDIS_SERVER`。两个环境变量均须指向本机可执行文件，Redis CLI 应与服务端同目录。脚本只启动临时实例，不能提供现成服务地址。未指定对象来源、来源互斥、输出已存在或与日指标模式冲突时拒绝启动。只有全部断言通过才会创建结果文件。

本轮 [A6 夹具测试](../echoagent-python/tests/test_phase3_access.py) 7 项通过。与日指标、Redis 及媒体探针回归合计 28 项通过。以上测试与 36 个 HTTP 状态码检查分开计数。

## 接入真实 Redis 和 MinIO 后复测

2026-12-25，在 `ca3757d` 后的工作树上复测。[本轮脱敏记录](phase3-access-live.json) 与前述[替身记录](phase3-access.json)分开保留。使用本机 Redis 8.12.2、MinIO RELEASE.2025-10-15T17-29-55Z、MySQL 8.0.45、JDK 17 和 FFmpeg。重启 Agent 后命中缓存，未增加图像判断请求。重写同名对象后版本发生变化，原索引由 `READY` 变为 `STALE`。六种状态下的六个入口与上表一致，36/36 符合预期。处理授权撤销接口仍为 401、401、401、200。

本次真实服务实例各自使用新建的数据目录、随机口令和回环端口。Windows 的 MSYS2 Redis 在 `INFO` 中返回虚拟进程号和 `/cygdrive` 目录。[进程检查](../echoagent-python/scripts/sessioncheck/redis_probe.py)在这个环境下以 Windows 原生监听进程号核对实际子进程，继续核对绑定、端口、目录和空库。其他系统仍检查 Redis 自报的进程号。视觉输入是真实抽帧，判色仍使用固定探针，不计算到文本模型的评测。

在上面的 PowerShell 环境中，将命令末尾的 `--fixture-object-store --access-output $report` 改为 `--redis-server $env:REDIS_SERVER --minio-server $env:MINIO_SERVER --access-output $report`，并换一个新文件名。测试 Redis 目录中需有 `redis-cli.exe`。
