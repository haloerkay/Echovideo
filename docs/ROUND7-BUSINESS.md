# 第七轮 · 网站登录、业务读取与重启恢复

> macOS 复验见[整合记录](ROUND7-INTEGRATION.md)。`sessioncheck/check.py` 现在可用 `--site-classpath-file` 指定一行网站测试类路径，默认仍读取 Surefire 结果。Unix 版 MySQL 使用单独的临时 socket。

2026-12-24 在 Windows 上完成本机隔离联调。Python 使用网站签发的 JWT 读取 MySQL 中的合成反馈。任务取数后退出进程，重启时要重新确认身份和视频权限。有效授权可继续交付，视频被删除后停止交付。

## 实测结果

| 场景 | 断言与结果 |
| --- | --- |
| 登录与业务读取 | 作者 43 和另一用户 88 分别通过 `/api/user/loginPassword` 登录。作者请求视频 1001 上海时间前一自然日的观众反馈，非演示快照含 5 条评论、4 条弹幕，报告 JSON 的原文检索池有 9 条 |
| 交付前中断 | 单独的 Python 子进程提交弹幕数查询。观察到一次 `/metrics` 且检查点已持久化后，在 `Ledger.deliver` 入口以退出码 71 直接结束进程，跳过应用关闭流程 |
| 注销与重登 | 网站注销后，旧 JWT 续读事件返回 401。另一用户续读返回 404。原用户重登取得新 JWT 后，旧 JWT 仍返回 401。新 JWT 在同一运行上接续，状态从 `RUNNING` 变为 `SUCCEEDED`，重新请求 `/authorize`，没有重复调用 `/metrics`，日期和计数 4 均正确 |
| 报告访问控制 | 运行快照、事件流、产物列表、反馈证据、报告 HTML 和 JSON 共 6 个响应均未回显原 JWT。重启后作者取回的内容逐字节一致，另一用户读取均为 404。暂停作者账号后读取运行返回 401 |
| 回收视频权限 | 再次中断一笔已取数的查询，随后在临时库中设置 `video.is_delete=1`。重启后原报告的 6 个入口均返回 403。未交付查询以 `FAILED / FORBIDDEN` 结束，无答案、无正文事件。恢复视频后能重新取得相同的报告 JSON |

完成的报告与两次恢复均检查了 SSE 序号连续、唯一的 `DONE` 位于末尾、模型调用数为零。

网站 Maven 九类定向测试复跑 **35 项全部通过，0 失败，0 错误，0 跳过**。登录、密码与 JWT 相关检查通过 21 项，站点桥通过 14 项。上表为独立的联调脚本结果，未计入这 35 项。

首次运行时 `PATH` 中缺少 `ffmpeg`，34 项通过、1 项跳过。复跑使用本机 Conda 环境中 `imageio-ffmpeg 0.8.2` 自带的 FFmpeg 9.0.2。[BusinessVideoContentTest](../EchoVideo/src/test/java/com/orangecode/tianmu/agentbridge/BusinessVideoContentTest.java) 的 4 项全部执行。新增通过的取帧用例以 FFmpeg 生成 12 秒红蓝视频，核对 173 毫秒处为红、6527 毫秒处为蓝，抽样帧数为默认 12 帧或限定 6 帧。过期版本返回 409，右端点越界返回 400。这个用例运行了真实编解码，数据库查询与 MinIO 读取使用替身。

## 如何复现

从仓库根目录运行。需要 JDK 17、Maven 已缓存的网站依赖、含 `imageio-ffmpeg` 的 Conda 环境、MySQL 8.0 的服务端与命令行程序、uv 已缓存的 Python 3.11 及锁定依赖。本次使用 MySQL 8.0.45。按本机安装位置替换路径。第一步会生成第二步编译测试站点使用的 Surefire 类路径。

```powershell
$ErrorActionPreference = 'Stop'
$env:JAVA_HOME = 'D:\environment\jdk17'
$condaPython = 'D:\myApp\miniconda3\python.exe'
$env:MAVEN_OPTS = '-Dfile.encoding=UTF-8'
Set-Location EchoVideo
$source = & $condaPython -I -B -c 'import imageio_ffmpeg as ff; print(ff.get_ffmpeg_exe())'
if ($LASTEXITCODE -ne 0) { throw '未找到 FFmpeg' }
$savedPath = $env:PATH
$bin = (New-Item -ItemType Directory -Path '.\target\framecheck-local').FullName
try {
    Copy-Item -LiteralPath $source -Destination '.\target\framecheck-local\ffmpeg.exe'
    $env:PATH = "$bin;$env:JAVA_HOME\bin;$savedPath"
    ffmpeg -version
    mvn -o -B -ntp '-Dtest=UserPasswordTest,JwtUtilTest,JWTInterceptorTest,BusinessPageContextTest,ContentProcessingConfigurationTest,FeedbackSnapshotAdmissionTest,PublicVideoAccessTest,BusinessVideoContentTest,DanmakuAnalysisRangeTest' test
    if ($LASTEXITCODE -ne 0) { throw '网站定向测试失败' }
    $report = [xml](Get-Content -Raw -Encoding UTF8 -LiteralPath '.\target\surefire-reports\TEST-com.orangecode.tianmu.agentbridge.BusinessVideoContentTest.xml')
    if ($report.testsuite.skipped -ne '0' -or $report.testsuite.tests -ne '4') { throw '取帧用例未全部执行' }
} finally {
    $env:PATH = $savedPath
    if (Test-Path -LiteralPath '.\target\framecheck-local\ffmpeg.exe') {
        Remove-Item -LiteralPath '.\target\framecheck-local\ffmpeg.exe'
    }
    Remove-Item -LiteralPath '.\target\framecheck-local'
}
Set-Location ../echoagent-python
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = (Resolve-Path src).Path
uv run --offline --no-project --isolated --python 3.11 --with-requirements requirements.lock python scripts/sessioncheck/check.py --jdk-home "$env:JAVA_HOME" --mysql-home 'C:\Program Files\MySQL\MySQL Server 8.0'
```

## 隔离范围与剩余工作

- [检查脚本](../echoagent-python/scripts/sessioncheck/check.py)在 `EchoVideo/target/sessions-*` 下创建独立 MySQL 数据目录、SQLite 账本和临时密钥。MySQL 与 Tomcat 只监听 `127.0.0.1` 随机端口。脚本核对实例目录和绑定地址，复用 [bridgecheck 的样本](../echoagent-python/scripts/bridgecheck/schema.sql)，由测试账号准备数据和变更状态。网站数据库账号只有查询权限。正常结束时关闭两个服务并清理这个临时目录。
- [测试站点](../echoagent-python/scripts/sessioncheck/BridgeSite.java)使用仓库原有的 Spring MVC 登录控制器、用户服务、密码校验、MyBatis、JWT 拦截器、业务鉴权、指标查询与反馈快照控制器。仅装配本次需要的端点。在线会话使用共享内存键值表替代 Redis，登录和鉴权读取同一份状态。登录流程未调用的关注服务也使用替身。
- Python 通过 FastAPI `TestClient` 访问应用，通过回环 HTTP 访问 Java。故障注入仅结束 Python 子进程，网站和 MySQL 保持运行。没有调用外部模型、真实账号、已有数据库或发布接口。
- 后续仍需在授权测试环境补齐完整网站启动、真实 Redis 过期及断连、通过业务 HTTP 从真实媒体存储读取并取帧，以及网关和站点共同重启。当前结果只覆盖这里列出的本地路径。
