# 第三阶段 A1、A2 · 网站日指标与多轮换片

2026-12-25 在 Windows 上，使用同一组隔离业务数据，比较 `2a27ece` 与本轮工作树的 Python 助手。**[首测](phase3-business-before.json)通过 5/8，[修复后](phase3-business-after.json)通过 8/8**。三个原先要求补充信息的追问现已正确交付。正例从 4/7 提高至 7/7，另有 1 个拒绝请求，两版均未读取无权视频的日值。

## 用例和证据

[脚本](../echoagent-python/scripts/sessioncheck/daily_probe.py)在每次运行时新建数据。作者自有视频 1001、1002，视频 2001 属于另一个账号。以受理日为准，按上海自然日把 MySQL 中 UTC 时间的弹幕独立分组计数。本次 1001 在 12 月 24、23、22 日依次为 4、2、0 条，1002 为 1、3、0 条。两条视频的前后趋势相反。样本包括日界线和边界前一微秒，未命中记录的日期也必须有零值证据。

| 会话 | 输入顺序 | 首测 | 修复后 |
| --- | --- | --- | --- |
| A1 | 昨天 → 那前天呢 → 再往前一天 | 前两轮 4、2，第三轮 `NEEDS_INPUT` | 4、2、0，每轮都重新请求对应日期 |
| A1-direct | 昨天 → 那再往前一天呢？ | 首轮 4，第二轮 `NEEDS_INPUT` | 4、2，第二轮依据刚查过的日期继续向前 |
| A2 | 对比视频1001昨天和前天的弹幕数 → 换成视频1002 → 那换成视频2001呢？ | 首轮成功，换 1002 时 `NEEDS_INPUT`，换 2001 时拒绝 | 1001 从 2 增至 4，1002 从 3 减至 1，2001 返回 `FAILED / FORBIDDEN` 且未产生文本或指标读取 |

`expected` 与 `observed` 每项为视频、日期和数量，按集合核对且保留重复次数。`metric_requests` 记录 Python 实际向 Java `/metrics` 发送的视频与日期。两版分别发出 5 次和 9 次，新增 4 次对应两笔单日和一笔两日查询。修复后新增 `authorizations` 观测，逐次保留 `/authorize` 的视频编号及是否获准。回读上轮、交付与取证都会再次检查权限，授权次数可能多于指标读取次数。用最终脚本重新加载 `2a27ece` 源码复跑仍为 5/8，去掉新加的授权观测列后与原始首测 JSON 逐字段一致。

每条正例核对实际请求、SQL 日值、证据中的时区、数据来源、已完整标记和回答中的数字与趋势。所有运行检查同一会话连续轮号、SSE 序号、唯一且位于末尾的 `DONE`、模型调用数为零和另一账号读取运行返回 404。报告不保存登录凭证、会话标识或用户原文。

## 复验

使用 JDK 17、Maven、MySQL 8.0 发行目录和 Python 3.11。本次为 MySQL 8.0.45。先设置 `JAVA_HOME` 与 `MYSQL_HOME` 为对应的本机安装目录，后者内含 `bin/mysqld`、`bin/mysql` 与 `bin/mysqladmin`。下列 PowerShell 命令从仓库根目录开始。

```powershell
$env:MAVEN_OPTS = '-Dfile.encoding=UTF-8'
mvn -B -ntp -f EchoVideo/pom.xml '-Dtest=JwtUtilTest,JWTInterceptorTest' test
if ($LASTEXITCODE -ne 0) { throw '站点编译或测试失败' }
Set-Location -LiteralPath echoagent-python
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
$report = "build/daily-$([guid]::NewGuid()).json"
uv run --no-project --isolated --python 3.11 --with-requirements requirements.lock python scripts/sessioncheck/check.py --jdk-home $env:JAVA_HOME --mysql-home $env:MYSQL_HOME --daily-output $report
$LASTEXITCODE
```

若工程依赖已缓存，可给 Maven 添加 `-o`、给 `uv run` 添加 `--offline`。PowerShell 下保留断言，勿用 `python -O`。复验旧版本时保留当前探针，另用 `git archive` 导出 `2a27ece` 的 `echoagent-python/src`，把 `PYTHONPATH` 指向该导出目录的 `src`，选择另一个输出文件。不要在同一组测试中跨越上海零点。

[启动入口](../echoagent-python/scripts/sessioncheck/check.py)复用网站 Surefire 测试类路径，编译 [BridgeSite.java](../echoagent-python/scripts/sessioncheck/BridgeSite.java)。`--daily-output` 单独运行这组样本，与媒体模式互斥。只新建 JSON，判分失败保留记录并返回 1，参数或输出冲突返回 2。进程异常或断言失败时按日志排查，不能以旧报告代替新结果。

## 范围

- 两名合成用户经真实 Spring MVC 网站登录和 JWT 鉴权。Python 通过 FastAPI TestClient 和内存 SQLite 执行任务，业务查询经回环 HTTP 到原 Java 网站控制器和临时 MySQL 实例。仅初始化测试夹具时写入临时业务库，网站读桥使用只读连接。
- 在线登录状态使用内存替身，未启用 Redis、外部模型或发布。此脚本未启动 Vue 浏览器或 Java Agent。结果能验证真实网站数据的授权与取数，不能证明完整部署或两种 Agent 的等价性。
- 本次网站 JWT 相关测试 14/14，Python 侧 `test_sessioncheck_v8.py`、`test_sessioncheck_v9.py` 和 [test_phase3_site.py](../echoagent-python/tests/test_phase3_site.py) 共 21/21。探针自身测试与上表业务运行分开计数。
