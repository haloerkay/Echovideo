# 第八轮 · 网站在线会话、撤权与恢复

[第七轮环境](ROUND7-BUSINESS.md)用内存表表示在线会话，能验证登录、注销和业务授权。第八轮增加独立 Redis 进程，验证会话实际被写入、替换和过期，以及在线存储不可用时能否继续读取已生成的报告。保留原内存模式用于没有 Redis 的环境。

## 实测结果

2026-12-25 在 macOS x86_64 使用 Python 3.11.3、Corretto 17.0.21.1、MySQL 8.4.2、Redis 7.2.7 和 Lettuce 6.6.0。用网站与 Agent 构建产物中的依赖补入 Mockito 5.17.0、Byte Buddy Agent 1.17.6，重新编译 186 份网站 Java 源文件及探针。合成作者 43 和用户 88 分别通过 `/api/user/loginPassword` 取得 JWT。端口发布修复后，真实 Redis 模式在两套新建临时数据上连续通过，原内存模式另跑一次通过。Redis 特有场景只由真实模式执行。

| 场景 | 观测与断言 |
| --- | --- |
| 站点登录与报告 | 两名用户的 Redis 值分别匹配各自的网站令牌。作者键的首次剩余时长为 43,199,999,998,867 毫秒，约 500000 天。视频 1001 的前一自然日反馈包含 5 条评论和 4 条弹幕，原文池 9 条 |
| 注销与恢复 | 执行一次指标读取后，在交付前使 Python 子进程退出。注销后作者键消失，另一用户键仍有效。旧 JWT 续读及同键重投均为 401，其他用户读原运行得到 404。重登后重投复用原报告，未交付查询重新鉴权，复用检查点返回 4，未重复请求指标。暂停账号后读取为 401 |
| 资源撤权 | 临时库中把视频标记为删除。七个读取入口及原报告的幂等重投均为 403。另一条待交付查询以 `FAILED / FORBIDDEN` 结束，无答案和文本事件。恢复权限后同键重投仍返回原快照，报告 JSON 字节一致 |
| 重复登录与 Redis 过期 | 不注销直接再次登录，旧令牌在七个入口均为 401，新令牌能读取原报告。单独缩短作者键寿命并确认键已消失，七个入口再次均为 401。另一用户会话仍然有效，读取作者报告为 404 |
| Redis 断连和重启 | Redis 进程停止时，Python 报告接口返回 503 和 `BUSINESS_UNAVAILABLE`。Redis 空库重启后原令牌在七个入口均为 401。重新登录后原令牌仍不可用，新令牌能取回相同报告 JSON |

收到 401 的接口表达会话无效，503 表达本次无法核实会话。上述两种结果都没有返回报告正文。首轮启用 Redis 时还复现了旧探针偶发的启动错误，Java 创建端口文件后尚未写入，Python 已尝试解析空串。改用[同目录原子移动](../echoagent-python/scripts/sessioncheck/BridgeSite.java#L138)发布端口，保留原有验收断言重新执行。

## 从登录到恢复

```mermaid
sequenceDiagram
    participant U as 合成作者
    participant W as Java 网站
    participant R as 临时 Redis
    participant P as Python 助手
    participant D as 临时 MySQL
    U->>W: 登录
    W->>D: 查询用户与密码摘要
    W->>R: 按用户编号保存 JWT 和过期时间
    W-->>U: 网站签发的 JWT
    U->>P: 凭 JWT 读取报告
    P->>W: 核对身份和视频权限
    W->>R: 核对当前在线会话
    alt 当前会话有效
        W->>D: 核对账号及资源授权
        W-->>P: 返回授权判断
        P-->>U: 授权通过后交付
    else 旧令牌或过期
        P-->>U: 401
    else 在线存储不可用
        P-->>U: 503
    end
```

- [网站登录和注销](../EchoVideo/src/main/java/com/orangecode/tianmu/service/impl/UserServiceImpl.java#L168)分别写入、删除在线键。测试只提交账号与合成密码，JWT 由网站生成。
- [JWT 拦截器](../EchoVideo/src/main/java/com/orangecode/tianmu/interceptor/JWTInterceptor.java#L65)使用 [SessionAuthentication](../EchoVideo/src/main/java/com/orangecode/tianmu/application/SessionAuthentication.java#L12) 核对令牌和会话。随后 [BusinessAuthentication](../EchoVideo/src/main/java/com/orangecode/tianmu/agentbridge/BusinessAuthentication.java#L19) 复查在线键和数据库中的用户状态。测试站点的 [Spring 装配](../echoagent-python/scripts/sessioncheck/BridgeSite.java#L77)让登录和这两条路径共用同一份 `StringRedisTemplate`。
- [Redis 实例管理](../echoagent-python/scripts/sessioncheck/redis_probe.py#L48)只接受本机服务端可执行文件。每轮生成私有配置、随机密码与回环端口。启动时核对进程号、端口、绑定地址、数据目录和空库，退出时只停止该子进程。辅助 CLI 独立检查在线键和 TTL，人工缩短合成作者的 Redis 键寿命，不改写令牌内容。
- [业务复验](../echoagent-python/scripts/sessioncheck/check.py#L375)沿用 MySQL 业务数据和文件 SQLite 账本。七个读取入口为运行快照、SSE、产物列表、证据、报告 HTML、报告 JSON 和会话消息。另核对同一幂等键重提的授权和待交付查询的恢复。
- [会话故障复验](../echoagent-python/scripts/sessioncheck/check.py#L322)先用同一账号再次登录覆盖原在线键，然后通过 `PEXPIRE` 把新会话的键寿命缩短到 200 毫秒。最后关闭 Redis，核对 Python HTTP 的错误类型，使用相同端口启动空实例并等待 Java 客户端重连。密钥和 JWT 均不进入报告。

## 如何复验

在 `echoagent-python/` 下使用已安装项目依赖的 Python 3.11。需要 JDK 17、已编译的网站和测试依赖、独立的 MySQL 发布包，以及位于同一目录的 Redis 服务端和 CLI。Redis 路径必须指向可执行文件，脚本不接受现有数据库地址。

```sh
python scripts/sessioncheck/check.py \
  --jdk-home "$JAVA_HOME" --mysql-home "$MYSQL_HOME" \
  --site-classpath-file "$SITE_TEST_CP_FILE" \
  --redis-server "$REDIS_BIN/redis-server"
```

`SITE_TEST_CP_FILE` 指向一行绝对类路径，含网站编译结果、全部运行时依赖、Mockito 与 Byte Buddy Agent。若已按[第七轮步骤](ROUND7-BUSINESS.md#如何复现)生成 Surefire 报告，可省略 `--site-classpath-file`。省略 `--redis-server` 才会显式运行原内存模式。指定服务端后启动失败会中止，避免将替身结果计入 Redis 验收。

另有 [10 个独立测试](../echoagent-python/tests/test_sessioncheck_v8.py)，覆盖进程不匹配、绑定偏差、非空库、缺少 CLI、会话值和 TTL 错误、进程停止后禁止发命令。执行 `python -m pytest -q tests/test_sessioncheck_v8.py` 无需中间件。

## 解释边界

- [JWTConstant.java:4](../EchoVideo/src/main/java/com/orangecode/tianmu/constants/JWTConstant.java#L4) 当前值为 500000。[JwtUtil.java:19](../EchoVideo/src/main/java/com/orangecode/tianmu/utils/JwtUtil.java#L19) 按小时计算令牌时长，[UserServiceImpl.java:198](../EchoVideo/src/main/java/com/orangecode/tianmu/service/impl/UserServiceImpl.java#L198) 按天设置 Redis 键，两个配置时长相差 24 倍。本轮保留网站源码。人工缩短 Redis 键寿命只验证在线状态丢失，不代表已经等待原始时长或测试 JWT 自然过期。后续应由网站侧明确统一的会话策略和存量迁移方式。
- 该探针使用真实 Spring MVC 与 Tomcat 的指定端点。Python 入口使用 FastAPI TestClient，Java 走本机 HTTP。未被登录流程使用的关注服务仍是替身。Redis 显式关闭快照和 AOF，空库重启验证失去在线状态后的重新鉴权。未覆盖全站依赖、生产会话配置、Redis 持久化与集群故障转移。
