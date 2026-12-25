# 第三阶段 A8 · 发布回执丢失与原批次恢复

2026-12-25，Windows、JDK 17、MySQL 8.0.45、Connector/J 9.3.0、Python 3.11。使用[隔离写桥](../echoagent-python/scripts/writecheck/README.md)分别执行评论、弹幕两套检查，主进程返回 0。仅向本次创建的本机临时库写入合成数据，没有访问现有网站、用户账号或真实发布接口。

## 实测过程

[Python 探针](../echoagent-python/scripts/writecheck/verify.py)通过 ASGI 提交草稿和确认，调用本机 [Java HTTP 夹具](../echoagent-python/scripts/writecheck/java/WriteProbe.java)，实际运行网站 [CreatorPublication](../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/CreatorPublication.java)、Spring 事务、MyBatis 和计数逻辑。每类草稿各选两条。

| 场景 | 两类草稿的实测结果 |
| --- | --- |
| 生成和预览 | 状态 `DRAFT`。相对生成前，Java 发布请求数和数据库行数增量均为零 |
| 首次明确拒绝 | 软删除视频后确认得到 403，草稿恢复为 `DRAFT`，未增加网站行数。恢复视频后继续 |
| 数据库已提交，客户端未收到回执 | 同时发起三次确认。Java 事务返回后把第一条响应延迟 4.5 秒，HTTPX 读取限时 2 秒。一次 `503 BUSINESS_TIMEOUT`、两次 `409 DRAFT_CONFLICT`。仅一次请求到达写桥，写入两条，Python 保持 `PUBLISHING` |
| 结果未明时改稿或撤权 | 改稿 409，写桥调用数不变。临时换掉视频作者后，原批次显式确认 403，状态仍为 `PUBLISHING` |
| 收到网站回执后退出 | 恢复作者，另起 Python 子进程显式确认同一批次。收到 Java 回执后，在保存本地成功状态前以 71 退出。重新打开原 SQLite 文件仍为 `PUBLISHING`，条目和顺序不变 |
| 调序或换条目 | 颠倒顺序、用原预览的第三条替换第二条均返回 409，写桥调用数不增加 |
| 显式重试同一批次 | 并发三次确认均返回 `PUBLISHED`，只新增一次写桥调用。再确认复用成功回执。按条目 ID 复核原文和作者，弹幕播放位置仍为 1 和 29999 毫秒 |

另有独立的直接写桥控制组。两次并发提交同一批次，每类只增加两行。无效凭据、非作者、第二条参数无效、第二条已有 ID 但内容不同均未增加行数。**最终每类 4 行，由直接写桥组 2 行和确认恢复组 2 行组成。** 每一组的重复提交都未重复计数。最终断言输出如下。

```text
PASS committed comment=4 bullet=4 comment_count=4 bullet_count=4 bullet_revision=4
```

## 同编号异内容的冲突修复

**首测。** 使用修好的视频夹具直接访问写桥时，评论冲突返回 HTTP 409。弹幕冲突由 [BulletIngestionService](../EchoVideo/src/main/java/com/orangecode/tianmu/service/BulletIngestionService.java) 抛出普通 `IllegalArgumentException`，原 JDK HTTP 夹具按消息匹配并返回 500。单独用 Spring MockMvc 装配真实 [CreatorPublicationController](../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/CreatorPublicationController.java) 和 [GlobalExceptionHandler](../EchoVideo/src/main/java/com/orangecode/tianmu/exception/GlobalExceptionHandler.java)，模拟发布服务抛出相同异常，实测 **HTTP 200、业务码 50000**。对照的 `BridgeException` 返回 409。前者缺少成功回执，Python 会报 `PUBLICATION_UNAVAILABLE`。两个 HTTP 结果来自不同的异常处理路径。

**修复。** 弹幕服务只对事件编号相同而载荷不同的情况抛出 `EventIdConflictException`，保留原异常消息和 `IllegalArgumentException` 父类型。作者发布事务只捕获此子类，改抛 `BridgeException("DRAFT_CONFLICT", 409)`。不调整通用异常处理器、事务边界或普通弹幕请求的校验规则。移除夹具中按异常消息硬编码 500 的分支。

**复测。** [控制器测试](../EchoVideo/src/test/java/com/orangecode/tianmu/agentbridge/CreatorPublicationTest.java)以模拟 JDBC 查询返回已存在的异内容记录，调用实际弹幕写入服务、发布事务方法及控制器，经过 Spring MVC 验证 409 和 `DRAFT_CONFLICT`。普通 `IllegalArgumentException` 即使消息相同也原样向上传递。另用新建 MySQL 库复跑完整写桥，评论和弹幕均返回 409，冲突前同一批次内的首条插入与统计一起回滚。前文超时、重启、批次恢复及计数检查两次均通过。

## 复验

旧脚本使用 Unix socket，本次在 [check.py](../echoagent-python/scripts/writecheck/check.py) 增加 Windows 路径，复用本地临时 MySQL 引导、随机端口和独立的 SELECT、INSERT、UPDATE 账号。初次运行的合成视频缺少现行采样与转写字段，未取得草稿。补全夹具后按原有交付校验复验，未放宽业务校验。原 Unix 路径保留，本轮没有复跑。

准备本机 JDK 17、MySQL 发行目录、uv 和原[依赖清单](../echoagent-python/scripts/writecheck/README.md)指定的 Maven 缓存。先设置 `JAVA_HOME`、`MYSQL_HOME`，在仓库根目录执行。

```powershell
$env:MAVEN_OPTS = '-Dfile.encoding=UTF-8'
mvn -B -o -ntp -f EchoVideo/pom.xml '-Dtest=CreatorPublicationTest,ConsumerRetryTest,BulletWriteSchedulerTest' test
if ($LASTEXITCODE -ne 0) { throw '网站定向测试失败' }
Set-Location -LiteralPath echoagent-python
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
uv run --offline --no-project --isolated --python 3.11 --with-requirements requirements.lock python -B scripts/writecheck/check.py --jdk-home $env:JAVA_HOME --mysql-home $env:MYSQL_HOME --maven-repo "$HOME\.m2\repository"
if ($LASTEXITCODE -ne 0) { throw '写桥复验失败' }
uv run --offline --no-project --isolated --python 3.11 --with-requirements requirements.lock python -m pytest -q tests/test_phase3_publish.py tests/test_interaction_v6.py
```

修复后 Maven 定向测试通过 12 项，包含发布 6 项、消费重试 4 项、弹幕调度 2 项，未跳过。此前[夹具契约](../echoagent-python/tests/test_phase3_publish.py)与[发布恢复](../echoagent-python/tests/test_interaction_v6.py)共 9 项通过。各组与 Java 跨进程验收分开计数。

## 验证范围

身份、视频画面、作者工作台等依赖使用隔离替身。退出后复用合成身份和原账本，未运行浏览器登录、完整网站、消息下游或多写者切换。响应丢失通过客户端读取超时模拟，未中断数据库。实际 MySQL 事务和 Spring MVC 映射分两组验证。未启用需要额外环境的 `BUSINESS_IT` 集成组。
