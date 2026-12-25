# 第三阶段 A1～A5 网站联调

2026-12-25，在 `ca3757d` 后的 Windows 工作树验证 Vue 网站与业务服务。[17 项检查全部通过](phase3-site.json)。其中 16 个交互回合均核对即时界面和刷新后的界面，13 轮成功，2 轮按预期要求澄清，1 轮按预期拒绝越权读取。另 1 项检查覆盖跨账号访问 13 个受保护地址。

## 浏览器走过的路径

[Playwright 脚本](../echoagent-python/scripts/browsercheck/site.cjs)以两个独立的 Chromium 浏览器上下文打开首页，等待分区和视频列表，填写网站密码表单，再从助手入口展开独立页面。每个回合从本轮 POST 的 `runId` 定位 SSE 和终态快照，核对所属会话、轮序、事件连续性、唯一结尾 `DONE`、证据和界面。各轮核对摘要见 JSON 的 `cases`。账号、密码、令牌、会话和产物标识不写入报告。

| 场景 | 回合 | 本次核对内容 |
| --- | ---: | --- |
| A1 连续追问 | 3 | 视频 1001 从昨天继续查前天、再往前一天，按上海日期 12 月 24、23、22 日得到 4、2、0 条。零值同样有完整 MySQL 证据。 |
| A4 两类报告及回读 | 4 | 沿用以上会话的第 4～7 轮。切到 19 位视频 ID，先生成昨天仅评论的报告，再生成第 2～6 秒内容报告，按类型分别回读。历史结果要指回旧运行、证据、产物和原参数，视频版本相同，回读不生成新产物。 |
| A5 未发送弹幕草稿 | 1 | 同一会话第 8 轮生成一条 `DRAFT`。时间为 2500 毫秒，属于所选区间。首次显示和刷新后，草稿文本、时间与服务端一致，页面显示“尚未发送”。 |
| A4 空反馈 | 2 | 新会话查询相邻的另一个 19 位视频 ID，生成并回读零条评论的“观众反馈简报”。 |
| A2 对比后切换视频 | 3 | 1001 昨天、前天为 4、2 条，换成 1002 得 1、3 条。换到其他作者的 2001 后返回 `FAILED / FORBIDDEN`，没有答案、文本增量或产物就绪事件。 |
| A3 追问与页面冲突 | 3 | 只给“昨天”却要求分别查时进入 `NEEDS_INPUT`。补充“昨天和前天”携带原澄清的 `replyToRunId`，返回 4、2 条。另在页面视频 1001 与问题视频 1002 冲突时再次要求澄清。 |
| 隔离检查 | 1 项 | 另一账号重新登录后请求三份报告各自的快照、产物列表、证据、HTML，以及一份草稿，13 个响应均为 404。 |

首轮调试停在 A1 追问的会话核对。刷新页面会恢复上一轮请求，按最先返回的 GET 匹配有可能读到旧快照。浏览器脚本改为按本轮受理 ID 筛选 SSE 和终态 GET 后，17 项均通过。随后在新实例加入 `authorize` 响应核对和禁止发布桥调用的检查，重新跑了整套流程。调试中还修正了测试站点的 Spring 事务代理配置，避免对未参与登录流程的 Mockito 关注服务生成 CGLIB 子类。上述均为测试代码调整。

## 后端如何独立核对

[站点探针](../echoagent-python/scripts/sessioncheck/site_probe.py)在回环地址提供同源的普通 Vue 构建、网站接口与 FastAPI 助手。首页列表由 Spring 适配方法调用真实 Java 控制器、服务与 MyBatis 映射。登录使用原密码校验、JWT、Redis 会话及拦截器。对两个账号逐一比对 Redis 内的在线令牌和正剩余有效期，心跳由真实奖励控制器在临时库中记账。

- 每日数量由[日指标夹具](../echoagent-python/scripts/sessioncheck/daily_probe.py)在临时 MySQL 里按上海自然日独立分组。`metricRequests` 是 Python 发给 Java 的 9 次实际指标请求，按日期、视频与重复次数核对。`authorizations` 收集实际作者权限判断，对 1001、1002 和两条 19 位视频放行，对 2001 拒绝。2001 在库中确有数据，未收到指标请求。
- `1912345678901234567` 的评论、弹幕数为 3、2，`1912345678901234568` 为 0、0。这两个 ID 转成 JavaScript 双精度数字会失去区分度。测试核对原始 ID、时间边界、来源、报告预览和回读引用。两次 `feedback-snapshot` 均只选择 `COMMENT`，报告未计入弹幕。`commentsAndBulletsUnchanged` 每对数字依次表示评论、弹幕行数，运行前后分别核对。
- FFmpeg 制作 8 秒静音片，前四秒红色、后四秒蓝色，上传到本次私有 MinIO 桶。网站经真实 MinIO Java 客户端读取对象并用 FFmpeg 取帧。一次 `video-content-media` 读取区间为 [2000, 6000) 毫秒，回环视觉服务实际解码 640×360 JPEG，在 2500、3500、4500、5500 毫秒读出红、红、蓝、蓝。整套流程一次视觉调用。
- 发布功能关闭，Java 不注册发布控制器，Python 监视发布桥请求，浏览器仅允许登录、在线奖励和新建运行这三类 POST。`blockedWrites` 为 0。账号心跳和本地 Agent 账本各自在隔离环境内写入。真实发布、重试和幂等性不在本项范围内，写桥测试另见 [A8](PHASE3-PUBLISH.md)。

## 复验范围

[BridgeSite.java](../echoagent-python/scripts/sessioncheck/BridgeSite.java)在内嵌 Tomcat 上装配 Spring MVC 和本次所需的业务控制器。完整网站入口会引入 [Canal 同步](../EchoVideo/src/main/java/com/orangecode/tianmu/client/CanalClient.java)，[Netty](../EchoVideo/src/main/java/com/orangecode/tianmu/websocket/NettyService.java) 还会按端口监听所有网卡，因此此处只启动回环测试站点。未验证全站启动、WebSocket、外部搜索、反向代理、HTTPS、跨进程持久化或真实用户数据。

本次使用 JDK 17、MySQL 8.0.45、Redis 8.12.2、MinIO RELEASE.2025-10-15T17-29-55Z、FFmpeg 9.0.2、Python 3.11、Node 24.13.0、Playwright 1.67.0-alpha-2026-12-17 和 Chromium 153.0.8010.12。助手使用内存 SQLite。健康检查要求 `mode=business` 且 `model=false`，视觉端为按实际像素判色的测试服务。没有评估通用视觉理解、对白、语音识别或文本大模型。复验时同机另有 CPU 模型实验，两个任务独立，本记录仅适用于功能判断，不能据此推算延迟或吞吐。

## 复验命令

从仓库根目录开始。预设 `JAVA_HOME`、`MYSQL_HOME`，将 `REDIS_SERVER`、`MINIO_SERVER`、`FFMPEG` 指向本地可执行文件。Redis CLI 需在服务端同目录。安装前端锁文件中的依赖，准备能通过 Node 加载的 Playwright 及其 Chromium，按需用 `NODE_PATH` 和 `PW_CHROMIUM` 选择测试环境。

```powershell
$env:MAVEN_OPTS = '-Dfile.encoding=UTF-8'
mvn -B -ntp -f EchoVideo/pom.xml '-Dtest=JwtUtilTest,JWTInterceptorTest' test
if ($LASTEXITCODE -ne 0) { throw '站点编译或测试失败' }
Push-Location -LiteralPath EchoVideo/front
try {
    npm run build -- --dest build/phase3-reports
    if ($LASTEXITCODE -ne 0) { throw '前端构建失败' }
} finally {
    Pop-Location
}
Set-Location -LiteralPath echoagent-python
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
$report = "build/site-$([guid]::NewGuid()).json"
uv run --no-project --isolated --python 3.11 --with-requirements requirements.lock python scripts/sessioncheck/check.py --jdk-home $env:JAVA_HOME --mysql-home $env:MYSQL_HOME --redis-server $env:REDIS_SERVER --minio-server $env:MINIO_SERVER --ffmpeg $env:FFMPEG --browser-dist ../EchoVideo/front/build/phase3-reports --site-output $report
```

本次复用了已有 Surefire 测试类路径及普通 Vue 构建。使用本地缓存时可在 `uv run` 后添加 `--offline`。[启动脚本](../echoagent-python/scripts/sessioncheck/check.py)要求新的结果路径，并拒绝与 `--daily-output`、`--access-output` 或对象存储替身混用。不要用 `python -O` 关闭断言。全部服务使用临时目录、随机口令和回环端口，运行结束后清理。日期随上海时间自动调整，跨上海午夜的运行需要重做。若失败，先看静态阶段名称与测试断言，勿将临时口令、JWT 或浏览器存储写入日志。

## 可选的本机文本模型单题

另备一个只监听 `127.0.0.1` 的本地模型服务。在上面的命令中换用新输出文件，并追加 `--site-model-port $env:MODEL_PORT --site-model-name $env:MODEL_NAME`。两个参数须同时提供，端口范围为 1～65535，名称只能是本地模型 ID。探针沿用[本机提供方配置](../echoagent-python/src/echoagent/local_provider.py)，开启 `model_first`、`model_guided` 和 `model_structured`，将请求发到该端口的 `/v1/chat/completions`。模型服务由复验者管理，不随测试站点关闭。

单题模式 `site-model` 只登录第一个合成账号，通过网站模型选择器指定模型，提交一次“查视频1001昨天的弹幕数”。模型请求使用独立的占位凭据，发送前核对目的地址、模型名、请求头及正文，禁止附带网站 JWT、口令或 Cookie。结果中的 `modelRequests` 记录发起的模型请求次数，`modelHttp` 记录收到的响应状态。发生超时时二者可能无法逐项对应。通过条件包括模型计数与快照一致、授权通过、仅有一次正确的指标读取、证据符合 SQL、无多余产物、媒体、反馈快照或视觉调用，评论与弹幕行数不变，以及刷新后仍正确显示。模型失败或主动澄清会按实际终态写入 JSON，并以非零状态退出。若站点启动或浏览器断言失败，脚本中止且不生成有效结果。单题与上面的 17 项分开计数。

[本次单题结果](phase3-site-model.json)为 1/1。使用[模型试验](PHASE3-MODEL.md)中的 CPU 实例。首页密码登录后，浏览器选用 Qwen2.5-1.5B-Instruct，服务端计量、独立请求观察和 HTTP 200 均为 1 次。2026-12-24 的指标读取一次，有一条证据，显示 4 条，与 SQL 一致。

### 在同一会话继续追问

保留两个模型参数，另选输出文件并追加 `--site-model-followups`。模式仍为 `site-model`，共 3 轮。在首问后依次追问“那前天呢”和“再往前一天”。每轮核对所选模型、会话、SQL 证据和刷新后的页面。视频 1001 应有按上海时间倒序的 3 次指标读取，依次为 4、2、0 条。首问应实际调用本机模型，后两轮的 `totalModelCalls` 应分别为 0。若前一轮终态未成功，后续轮次保留在分母中并标为 `SKIPPED / PREVIOUS_TURN_FAILED`，不另开会话、不补问。任一轮未通过时，脚本保存结果并以非零状态退出。

[本次三轮结果](phase3-site-model-followups.json)为 3/3。在另一次新启动的站点和 CPU 模型实例中，每次刷新后通过选择器指定同一模型，运行事件核对模型 ID。三次模型调用数分别为 1、0、0。后两轮由宿主从已核验的上轮结果中取得时间和视频，再独立读库。三轮分别返回 4、2、0，三个页面刷新后都保留正确证据。该测试与单题和 17 项矩阵的 A1 有重合。
