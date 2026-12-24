# Java 网站反馈快照与 Python 协议复核

在 `echoagent-python/` 目录运行。只需预先准备好 Python 项目依赖、JDK 17、MySQL 8.4 二进制目录和原 Agent 的本地 Maven 缓存。脚本只使用本地文件。适用于非 root 的 Unix 账号，需要允许临时进程绑定回环端口和 Unix socket。若系统的临时目录过长，可将 TMPDIR 指向短路径的专用临时目录。

```sh
.venv/bin/python scripts/bridgecheck/check.py \
  --jdk-home "$JAVA_HOME" --mysql-home "$MYSQL_HOME" --maven-repo "$HOME/.m2/repository"
```

[执行器](check.py)从仓库内的 EchoFrame 目录编译原始 Java 文件，选择已锁定版本的本地 JAR。它在私有临时目录初始化独立 MySQL，先禁用网络生成随机口令和只读账号。随后仅在 127.0.0.1 随机端口运行。管理连接使用临时 socket，Java 通过启用 TLS 的 JDBC 使用仅有 SELECT 权限的 reader。仅向新库加载[合成表和样本](schema.sql)及[点赞样本](likes.sql)。结束时关闭自建进程并清理临时目录。日期取上海昨天和前天，避免运行时跨过上海午夜。

[Java 探针](java/Probe.java)直接调用 BusinessReadDatabase、BusinessFeedbackSnapshot.export、BusinessMetrics.query、BusinessDanmakuAnalysis.query。分别使用 Spring Boot JacksonAutoConfiguration 默认的数字及网站 JsonConfig 的字符串 long。首次不建点赞表，第二次加入点赞数据。每种组合导出双来源、仅评论、仅弹幕、空视频、501 条跨页评论和全量六份快照，另检查三份业务统计。跨作者与已删除视频被拒绝，循环父链和超期区间也触发预期错误。

[Python 复核](verify.py)把原始 NDJSON 按 37 字节切块送入 snapshot.verify，检查时区、微秒边界、播放位置、作者与观众、父链、脱敏、超出 JavaScript 安全整数的 ID、点赞未知和零值。复核 query._verified、规则报告和播放位置总数。

2026-12-24 在 EchoFrame a9fefd4956、Corretto 17.0.21.1、Spring Boot 3.5.4、MySQL 8.4.2、Connector/J 9.3.0 上实际通过 24 份快照和 12 份日指标，四组日指标均为 4、2、0。每组双来源快照为五条评论、四条弹幕，其中两条弹幕缺少有效播放位置。

这里固定测试身份，仅替代 Principal 类型和未调用的封面、标题查找依赖。覆盖实际 JDBC、事务和序列化到解析流程。未启动完整网站、HTTP Controller、JWT/Redis 登录、线上数据、模型或并发写压测。临时表只包含这些查询用到的字段。
