# 评论和弹幕确认的隔离联调

原网站的评论和弹幕事务写入新建的临时 MySQL 库。Python 侧任务与草稿保存在同一临时目录下的 SQLite 文件，用于复核进程退出后的[发布恢复语义](../../../docs/PUBLISH.md)。只使用合成视频、合成账号和临时凭据。原联调环境为 EchoVideo `a9fefd4956`、JDK 17、MySQL 8.4.2、Connector/J 9.3.0、Spring 6.2.9、MyBatis-Plus 3.5.12 和 Python 3.11。

## 如何复现

从 `echoagent-python/` 运行。需要已安装项目依赖的 Python 环境、JDK 17、包含 `mysqld` 和 `mysql` 的 MySQL 发行目录，以及已备齐依赖的本地 Maven 缓存。Windows 和 MySQL 8.0.45 的运行命令见[第三阶段 A8](../../../docs/PHASE3-PUBLISH.md)。以下为原 Unix 环境的命令，使用普通用户，允许进程创建临时目录、Unix socket 和回环监听。若 socket 路径过长，可将 `TMPDIR` 指向路径较短的私有临时目录。

```sh
.venv/bin/python -B scripts/writecheck/check.py \
  --jdk-home "$JAVA_HOME" --mysql-home "$MYSQL_HOME" \
  --maven-repo "$HOME/.m2/repository"
```

`--maven-repo` 可以重复指定，脚本只读取所需版本的 JAR，不调用 Maven 下载依赖。编译清单见 [check.py 的 SOURCES 和 VERSIONS](check.py)，其中通用库版本沿用 [bridgecheck/check.py](../bridgecheck/check.py) 的 DEPENDENCIES。网站侧还要有 MyBatis-Plus 的 core、annotation、spring、extension 模块 3.5.12，MyBatis 3.5.19，MyBatis-Spring 3.0.4，Hutool All 5.7.17，Lombok 1.18.30，Jakarta Annotation 2.1.1 和 Validation 3.0.2。缺少依赖时编译前会列出文件名。

[执行器](check.py) 在 Unix 使用 `bridgecheck.instance` 的私有 socket 管理数据库，在 Windows 复用 [sessioncheck 的回环实例](../sessioncheck/check.py)。每次运行在独立临时目录初始化数据库，使用随机口令，把 MySQL 和 Java HTTP 服务绑定到 `127.0.0.1` 的随机端口。脚本没有外部网站或数据库地址参数。它从[网站业务表定义](../../../EchoVideo/deploy/site/business-schema.sql)提取 video、user、video_stats、comment、bullet、deleted_bullet 的建表语句，插入两名用户和一个 30 秒视频。Java 写入账号在临时库中只有 SELECT、INSERT、UPDATE 权限，JDBC 使用 TLS。执行器退出时关闭临时进程并回收目录。

## 验证断言

[Python 验证程序](verify.py) 通过 ASGI 请求创建草稿、读取预览和确认。Python 的 [interaction.confirm](../../src/echoagent/interaction.py) 经 [Business.publish](../../src/echoagent/business.py) 使用 HTTPX 调用本机 Java 服务。另用两个同时发出的 HTTP 请求直接重复提交同一批次，单独检查网站事务的幂等性。

| 合成场景 | 对评论和弹幕分别检查的结果 |
|---|---|
| 无效登录凭据、非作者、视频已删除 | 临时身份层拒绝无效令牌。非作者及删除视频由原发布事务拒绝，首次明确拒绝后 Python 草稿回到 DRAFT |
| 一批两条，第二条无效 | 返回 400。首条写入和统计更新均回滚。弹幕的 30000 毫秒越界，1 和 29999 毫秒能准确往返 |
| 同批次同时提交两次 | 两次成功，仅新增两行并计数两次 |
| 第二条的既有编号换内容 | 首条新记录及计数一起回滚。评论和弹幕均须返回 409 DRAFT_CONFLICT |
| 三次同时确认，Java 事务提交后响应延迟 4.5 秒 | 将这一次 HTTPX 读取超时设为 2 秒。首个提交返回 503 BUSINESS_TIMEOUT，另外两个返回 409。Java 仅收到一次发布，SQL 中已增加两条，Python 保持 PUBLISHING |
| 超时后换稿，再变更视频作者 | 换稿返回 409 且没有发起网站发布。原稿重试遇到 403，仍保持 PUBLISHING |
| 恢复作者后，在新进程中显式提交原稿 | Java 成功应答后、Python 落库前，子进程用 `os._exit(71)` 直接退出。重开服务仍是 PUBLISHING，读取草稿、颠倒顺序提交均未产生新的网站发布请求 |
| 再次同时确认三次，成功后再单独确认一次 | 均返回 PUBLISHED 且条目一致。Java 在该步骤仅收到一次重投，行数和统计未再次增加 |

两轮结束时，MySQL 中评论和弹幕各有 4 行，`comment_count`、`bullet_count` 和 `bullet_revision` 均为 4。每类包含两条直接并发提交的记录和两条经 Python 超时重试的记录。脚本直接查询正文、作者、视频和播放位置。未进行压力测试。

## 原代码与夹具边界

- [WriteProbe.java](java/WriteProbe.java) 使用 Spring 事务代理，在启动时检查三个写入服务是否已被代理。原版 [CreatorPublicationController.publish](../../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/CreatorPublicationController.java) 调用 [CreatorPublication.publish](../../../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/CreatorPublication.java)。后者锁定视频并校验所有者。评论走 [CommentServiceImpl.createAuthorComment](../../../EchoVideo/src/main/java/com/orangecode/tianmu/service/impl/CommentServiceImpl.java)，弹幕走 [BulletIngestionService.persist](../../../EchoVideo/src/main/java/com/orangecode/tianmu/service/BulletIngestionService.java)。这些类、VideoLookup、VideoStatsServiceImpl、四个 Mapper、实体与请求 DTO 直接从仓库内的 EchoVideo 目录编译。
- HTTP 路由由 JDK HttpServer 提供，未启动完整网站和 Spring MVC。临时鉴权、视频元数据、预检和 Python 媒体分析使用固定输入。预检刻意放行，确保撤权由真实事务识别。UserService 使用原 UserMapper 和 MyBatis-Plus 的通用查询。与作者发布无关的登录、工作区删除和评论监听分支使用受限替身，调用未支持分支会立即失败。未连接真实 JWT、Redis、媒体、模型或业务网站。
- 弹幕同编号异内容会触发专用的 `EventIdConflictException`，由发布服务映射成 `BridgeException`。探针仅调用发布控制器的原错误映射。全局异常处理器另由 [Spring MockMvc 单测](../../../EchoVideo/src/test/java/com/orangecode/tianmu/agentbridge/CreatorPublicationTest.java) 验证。写桥未覆盖删除墓碑重投、多实例写入或 Java 和数据库自身崩溃。
