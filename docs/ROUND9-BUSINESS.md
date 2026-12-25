# 第九轮 · 网站媒体、处理授权与报告回读

第八轮验证网站登录、Redis 在线会话和报告访问控制。本轮沿用[原有验收](ROUND8-BUSINESS.md)，新增四秒静音视频，把 Java 网站的对象读取、FFmpeg 抽帧、Python 内容报告和换版后的权限复核连起来。两名合成用户分别为作者 43 和用户 88，视频编号 1004。全程使用本机回环地址，不需要上传文件或外部模型凭证。

## 实测结果

2026-12-25 在 macOS x86_64 实测，使用 Python 3.11、Corretto 17.0.21.1、MySQL 8.4.2、Redis 7.2.7、MinIO RELEASE.2025-10-15T17-29-55Z 和 FFmpeg 9.0.2。见[脱敏结果](round9-business.json)。当前机器没有 Maven，使用网站和 Java Agent 构建产物中的依赖补入 Mockito、Byte Buddy Agent，编译网站的 186 份源文件。Java 测试用 JUnit Platform Console 运行，补入 Spring Test 和 H2，并提供站点根目录作为 `basedir`。

| 验收项 | 实际观测 |
| --- | --- |
| 登录、会话与恢复 | 第八轮 Redis 模式重新通过。登录、注销、重登、重复登录、账号暂停、会话过期、Redis 断连与空库重启均复验，报告回读和中断恢复保留原断言 |
| 静音视频与证据 | 第 2000 毫秒截取蓝色，4000 毫秒达到区间上界时被拒绝。报告引用 500、1500、2500、3500 毫秒的红红蓝蓝四帧。转写查询为 `NOT_READY`，缺口为完整四秒，报告没有生成对白 |
| 服务重建与索引 | 同一进程中重新创建 Python 应用与 HTTP 监听端口，复用原 SQLite 数据库。幂等重投返回原运行，新运行复用同一证据内容，新增视觉请求 0 次。索引就绪，另一用户只能看到自己未建索引 |
| 私有与撤权 | 视频公开期间，其他账号读取作者原运行的六个入口均为 404。视频改为私有时，作者仍能获取来源，其他账号新请求以 `FORBIDDEN` 结束，视觉请求 0 次。删除视频后，作者六个入口和重投均为 403，注销后均为 401 |
| 同名覆盖 | 旧版截帧、旧版转写查询、原报告的六个入口和重投均返回 409，原索引由 `READY` 转为 `STALE` 且无旧片段。新报告读取蓝蓝红红四帧。两版合计两次视觉请求 |
| 后台授权 | 同请求 ID 复用原授权。撤下再公开后，媒体版本代数从 0 变为 2，原授权仍不可用。单独请求音频时静音样片被拒绝。单独撤销授权后，提交前检查再次拒绝 |

六个入口为运行快照、SSE、产物列表、证据、报告 HTML 和会话消息。

### 实际修复的调用错误

[Python 撤销授权](../echoagent-python/src/echoagent/video/bridge.py#L290)只携带服务令牌。旧站点在请求进入[控制器](../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/ContentProcessingController.java#L55)前要求登录。跨进程实测中，即使服务令牌正确也得到 401，Python 抛出 `VIDEO_CONTENT_UNAVAILABLE`。新增的[拦截器测试](../EchoVideo/src/test/java/com/orangecode/tianmu/interceptor/JWTInterceptorTest.java#L89)在旧实现上同样失败。

[JWTInterceptor.preHandle()](../EchoVideo/src/main/java/com/orangecode/tianmu/interceptor/JWTInterceptor.java#L65)现在同时检查 POST、完整 UUID 路径和 Spring 实际映射的 `ContentProcessingController.revoke` 方法，匹配时交由控制器核验专用服务令牌。[真实 HTTP 复验](../echoagent-python/scripts/sessioncheck/processing_probe.py#L20)中，无凭据、只有网站 JWT、错误服务令牌都得到 401，正确服务令牌得到 200，数据库确认一条撤销记录。其他方法、无效路径和其他处理器仍需用户鉴权。

Java 的 `JWTInterceptorTest`、`ContentProcessingControllerTest`、`NotesProcessingControllerTest`、`PublicVideoAccessTest` 和 `BusinessVideoContentTest` 共 22 项通过。Python 两轮探针测试共 18 项通过，均未跳过。

## 验收范围

- [媒体探针](../echoagent-python/scripts/sessioncheck/media_probe.py)启动临时 MinIO。FFmpeg 生成前两秒红色、后两秒蓝色的 MPEG-4 文件和颜色顺序相反的第二版。上传替换时保持桶、对象名、MySQL 视频记录和时长不变。
- [Spring MVC 测试站点](../echoagent-python/scripts/sessioncheck/BridgeSite.java)装配网站原有的登录、会话、视频、内容身份和处理授权控制器。MySQL 为本次启动的空实例。用于登录和媒体查询的连接只读，处理授权另用可写连接，实际安装[业务授权表和版本触发器](../EchoVideo/deploy/site/migrations/20261115_content_processing_authority.sql)。
- Python 视频请求通过 Uvicorn 监听随机本地端口，使用文件 SQLite 账本。前一轮会话用例仍用 FastAPI TestClient。两者都通过 HTTP 访问 Java 站点，登录令牌由网站签发并写入临时 Redis。
- 视觉服务是本机 HTTP 协议替身。它解析 Python 实际发送的 JPEG 与毫秒标签，从中心像素判定红蓝，拒绝外链、尺寸错误、颜色不符、额外转写和错误的服务凭证。此方法可以检验帧内容、时刻、传输和报告绑定，不能说明视觉大模型的理解质量。未使用音频、ASR、外部模型或用户素材。

```mermaid
sequenceDiagram
    participant P as Python Agent
    participant W as Java 业务桥
    participant A as Redis 与 MySQL
    participant M as MinIO 与 FFmpeg
    participant V as 本地像素判色服务
    P->>W: 登录凭证与目标视频
    W->>A: 核对在线会话、账号、视频状态
    W->>M: 读取对象元数据
    W-->>P: 来源版本与时长
    P->>W: 按版本申请指定区间
    W->>M: 拉取对象并抽帧
    W-->>P: JPEG 与采样时刻
    P->>V: 仅发送视觉服务凭证、图像和时刻
    V-->>P: 从像素计算的颜色
    P->>W: 再次检查权限与来源版本
    P->>P: 保存证据和 HTML 报告
    P->>W: 重读报告或同键重投前再次校验
```

## 两个授权边界

1. 用户读取由网站会话和资源可见性决定。[BusinessVideoContent.resolveRows()](../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/BusinessVideoContent.java#L39)按对象名、ETag、字节数、视频时长计算来源版本。[Python 分析入口](../echoagent-python/src/echoagent/video/analysis.py#L287)在视觉请求后复查来源，[再读入口](../echoagent-python/src/echoagent/video/chat.py#L237)对旧证据执行同样的核对。即使原回答已持久化，同名替换也可能改变来源版本。
2. 公共媒体处理由[独立的服务令牌](../echoagent-python/src/echoagent/video/bridge.py#L216)和业务处理授权共同约束。[BusinessContentAuthority.require()](../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/BusinessContentAuthority.java#L80)检查授权记录、有效期、撤销状态、公开可见性、版本代数及实际对象版本。撤下再公开时触发器会增加代数，即使二进制内容相同，原处理授权也不能恢复。这个代数用于公共内容处理和转写身份，普通视频报告复核当前可读性与来源版本。

## 如何复验

依赖 JDK 17、Maven、Python 3.11 项目依赖、独立 MySQL 发行目录、位于同一目录的 Redis 服务端和 CLI、MinIO 服务端、支持 lavfi、drawbox、mpeg4 和 JPEG 的 FFmpeg。先在仓库根目录编译网站并生成 Surefire 测试类路径，再进入 Python 目录。以下示例假定虚拟环境已激活，路径变量均指向本机工具。

```sh
mvn -f EchoVideo/pom.xml -Dtest=JwtUtilTest,JWTInterceptorTest test
cd echoagent-python
python -m pytest -q tests/test_sessioncheck_v8.py tests/test_sessioncheck_v9.py
python scripts/sessioncheck/check.py \
  --jdk-home "$JAVA_HOME" --mysql-home "$MYSQL_HOME" \
  --redis-server "$REDIS_BIN/redis-server" \
  --minio-server "$MINIO_BIN/minio" --ffmpeg "$FFMPEG"
```

如已有站点编译结果和依赖，可使用[第八轮类路径文件选项](ROUND8-BUSINESS.md#如何复验)，确保包含本轮编译的站点类。单独运行 pytest 只检查探针自身，不能替代跨进程联调。媒体模式必须同时指定 Redis、MinIO 和 FFmpeg 三个选项，缺少参数、启动失败或断言失败均中止。脚本不接受已有数据库或存储地址，只使用临时目录、随机凭证和进程。结束后自动关闭进程并清理数据，标准输出以 `MEDIA_RESULT` 标记脱敏结果。

## 部署边界

本机未发现 Docker、Podman、Colima 或 Docker 服务套接字，未启动[完整部署栈](../EchoVideo/deploy/site/compose.yaml)。此探针没有启用前端、RocketMQ、Canal、Elasticsearch、完整视频上传发布、持久化集群及故障转移。关注服务沿用登录测试中未调用的替身。临时站点没有改动生产登录有效期。
