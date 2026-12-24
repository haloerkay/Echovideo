# Java 网站反馈快照与 Python 协议复核

在 `echoagent-python/` 目录运行。只需预先准备好 Python 项目依赖、JDK 17、MySQL 8.4 二进制目录和原 Agent 的本地 Maven 缓存。脚本只使用本地文件。适用于非 root 的 Unix 账号，需要允许临时进程绑定回环端口和 Unix socket。若系统的临时目录过长，可将 TMPDIR 指向短路径的专用临时目录。

```sh
.venv/bin/python scripts/bridgecheck/check.py \
  --jdk-home "$JAVA_HOME" --mysql-home "$MYSQL_HOME" --maven-repo "$HOME/.m2/repository"
```

[执行器](check.py)从仓库内的 EchoVideo 目录编译原始 Java 文件，选择已锁定版本的本地 JAR。它在私有临时目录初始化独立 MySQL，先禁用网络生成随机口令和只读账号。随后仅在 127.0.0.1 随机端口运行。管理连接使用临时 socket，Java 通过启用 TLS 的 JDBC 使用仅有 SELECT 权限的 reader。仅向新库加载[合成表和样本](schema.sql)及[点赞样本](likes.sql)。结束时关闭自建进程并清理临时目录。日期取上海昨天和前天，避免运行时跨过上海午夜。

[Java 探针](java/Probe.java)直接调用 BusinessReadDatabase、BusinessFeedbackSnapshot.export、BusinessMetrics.query、BusinessDanmakuAnalysis.query。分别使用 Spring Boot JacksonAutoConfiguration 默认的数字及网站 JsonConfig 的字符串 long。首次不建点赞表，第二次加入点赞数据。每种组合导出双来源、仅评论、仅弹幕、空视频、501 条跨页评论和全量六份快照，另检查三份业务统计。跨作者与已删除视频被拒绝，循环父链和超期区间也触发预期错误。

[Python 复核](verify.py)把原始 NDJSON 按 37 字节切块送入 snapshot.verify，检查时区、微秒边界、播放位置、作者与观众、父链、脱敏、超出 JavaScript 安全整数的 ID、点赞未知和零值。复核 query._verified、规则报告和播放位置总数。

2026-12-24 在 EchoVideo a9fefd4956、Corretto 17.0.21.1、Spring Boot 3.5.4、MySQL 8.4.2、Connector/J 9.3.0 上实际通过 24 份快照和 12 份日指标，四组日指标均为 4、2、0。每组双来源快照为五条评论、四条弹幕，其中两条弹幕缺少有效播放位置。

## 第五轮 HTTP 与 SQL 联调

[ReadHttp](java/ReadHttp.java) 使用随机回环端口接收 Python 业务请求，直接调用网站的 `AgentBridgeController.principal`、`authorize`、`query` 和 `analyze`。反馈请求交给 `BusinessFeedbackSnapshot.export`，将本次真实 SQL 查询得到的临时 NDJSON 文件原样流式返回。JDK HttpServer 负责解析 HTTP 和下发响应，两枚临时令牌分别绑定视频作者与其他用户。登录、JWT 和 Redis 使用模拟身份代替。权限查询依然走网站里的数据库逻辑。

[verify_api.py](verify_api.py) 在有点赞表时分别使用网站 JSON 配置和数值型 long 配置，通过 FastAPI TestClient 提交三次按日查数、两次区间汇总和一次双来源报告。区间覆盖有弹幕与无弹幕视频，验证人数、十二个分桶及起止边界，不将用户昵称和原始样本放入查询回执。进入业务模式的 Python 服务访问上述真实回环端口，核对指标与证据、报告原文、微秒范围边界的超大评论编号、点赞数、播放位置及事件。重启 Python 应用并复用独立 SQLite 后，读取任务、SSE、证据、产物、HTML、JSON，对比原内容，拒绝其他用户读取。仅在本轮新建的临时 MySQL 库中改变合成视频的删除标志，确认已交付的六条读取路径全部拒绝访问，恢复后再读取同一报告。

请从上述 `check.py` 统一运行。读侧使用仅有 SELECT 权限的账号，临时建库和模拟权限变化的管理连接使用专用 Unix 套接字。测试未启动完整 Spring MVC 网站，未接入正式账号、线上视频、外部模型或并发写压测。标题搜索和封面依赖仍为编译用占位类型。临时表只覆盖本次网站查询用到的字段。

本轮在同一台隔离机器上按上述命令完整复验。四组原始导出共 24 份 NDJSON 和 12 个日指标。另有两组动态回环联调共 6 次日指标查询、4 次区间聚合、2 份报告，均通过重启回读与撤权验证。数据均来自临时库中的合成样本。
