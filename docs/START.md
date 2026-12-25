# 在本机启动 EchoVideo

在仓库根目录执行命令。准备 Python 3.11+、Node.js 22.13+ 或 24 LTS 和 npm。Windows 可将 `python3` 换成 `py -3.11`。首次构建需要网络，`npm ci` 会重新安装前端依赖。

## 先看视频社区

```sh
python3 scripts/run_site.py preview
```

打开 [静态预览](http://127.0.0.1:4173/EchoVideo/)。入口依次运行 [前端](../EchoVideo/front/package.json) 的 `npm ci`、`npm run build:pages` 和 `npm run preview:pages`，使用仓库自带素材与演示数据。无须 Java、数据库或模型密钥。登录、上传与真实业务问答请使用开发模式。

## 在 Vue 页面里向 Python 助手提问

```sh
python3 scripts/run_site.py assistant
```

打开 [本地助手](http://127.0.0.1:8210/agent)。可以依次输入“查询视频1001昨天的弹幕数”“那前天呢？”“给视频1001生成观众反馈报告”。页面从 Python 服务获取本轮事件、证据和报告。本地演示使用合成数据，不需要 Java、数据库服务或模型密钥。不会向网站写入。与静态体验版分开运行，两个模式可复用同一次克隆。

要体验画面不可用时的确认流程，停止上一个演示后执行以下命令。

```sh
python3 scripts/run_site.py assistant --require-visual --skip-build
```

发送“给视频1001做一份观众反馈报告”。演示服务会在没有画面证据时暂停。保持在同一个会话，回复“只看评论和弹幕”继续，或回复“取消”。首次运行请去掉 `--skip-build`。此开关只用于 `assistant`，开发站点使用 `ECHO_FEEDBACK_REQUIRE_VISUAL=1`。

只在本机使用。此入口在 8210 端口托管 Vue 正式构建，给浏览器植入固定的演示账号 `demo`。若该地址已有其他登录信息，请改用独立浏览器窗口。服务重启会清空内存任务。支持助手与 Trace 页面，其他网站功能请使用完整开发站点。模型和业务相关的环境变量不会传给演示服务。

### 接入本机模型

先确认本机推理服务支持 Chat Completions、工具调用和 `tool_choice=required`。以下示例假设已在 18477 端口加载对应别名，且服务还支持 JSON Schema 和 `parallel_tool_calls=false`。首次启动不加 `--skip-build`。

```sh
python3 scripts/run_site.py assistant --local-port 18477 --model Qwen2.5-1.5B-Instruct --structured
```

`--local-port` 和 `--model` 必须成对使用。只支持 `127.0.0.1` 上的独立端口。启动器不会下载或拉起模型。若服务不支持结构化输出，去掉 `--structured`，仍然保留分步工具。启动器的 `--check` 只检查环境和参数。服务不可达、格式不兼容或模型放弃执行时，可能得到失败或澄清。

可以输入“视频1002开头那段在演啥呀？”再打开追踪页，分别查看意图判断、工具执行与最后的证据。这里用的仍是演示资料，未接入真实视觉分析。用户输入、对话上下文和工具材料可能发往指定进程，请只连接可信服务，勿填入敏感信息。关闭入口后重新运行不带模型参数的 `assistant` 可回到默认演示。[实测和限制](ROUND9.md)

## 完整开发站点

请使用隔离的开发环境。原站点有真实写入和消息消费能力，不能连接生产库、线上队列或真实用户数据。先按 [站点部署说明](../EchoVideo/docs/DEPLOYMENT.md) 准备以下服务，启动器不会安装中间件、导入 SQL、创建用户或清空旧库。

- 安装 JDK 17，设置 `JAVA_HOME`，使用项目自带 Maven Wrapper。Linux 上还要确保 Python 可用 `venv`。
- MySQL 默认在 3306，库和用户均为 `tianmu`。在空开发库中导入[业务表](../EchoVideo/deploy/site/business-schema.sql)，新库无需重复执行升级脚本。已有开发库按[站点部署说明](../EchoVideo/deploy/site/README.md)检查差异和迁移。准备可登录的测试账号和视频数据。使用 Redis 6379 保存登录状态。登录和业务桥的 Redis 数据库编号必须一致。
- 准备 MinIO 9000 与 `tianmu-upload` 桶，保证浏览器可访问上传地址并允许开发站点跨域。准备 Elasticsearch 9200、对应 IK 分词器与索引、RocketMQ NameServer 9876 与可达的 Broker、Canal 11111 与匹配的 MySQL binlog 和 destination。邮件验证码还需要 SMTP。
- 参照 [环境变量模板](../EchoVideo/.env.example) 与 [网站配置](../EchoVideo/src/main/resources/application.yml)，将配置注入启动终端。不会自动读取根目录的 .env。必填项为 `TIANMU_DB_PASSWORD`、`TIANMU_MINIO_ACCESS_KEY`、`TIANMU_MINIO_SECRET_KEY`、`JWT_SECRET_BASE64`（至少 32 字节随机密钥的 Base64）和 `BUSINESS_ACTIVE_USER_STATES`（依实际有效账号状态填写，例如 `normal`）。请勿提交密钥。

```sh
python3 scripts/run_site.py dev --check
python3 scripts/run_site.py dev
```

等待 Vue 编译成功后打开 [开发站点](http://127.0.0.1:8080/)，登录后访问助手。Vue 代理网站 API 至 8101 的 `/api`，代理助手至 8201。弹幕直连 Netty 9101。网站内嵌业务桥，无须另启 8202。开发端口仅供本地使用，注意防火墙限制 Netty 对外访问。

默认使用 Python Agent。启动器在 `echoagent-python/.venv` 安装锁定依赖，以单进程 business 模式连接业务桥，强制关闭 Python Agent 发布。首次使用独立的 `echoagent-python/site-local.db`，以后复用，请勿复制演示库或 Java 数据库到此位置。未配置模型时仅使用本地规则能力。如需模型，参见 [Python Agent 说明](../echoagent-python/README.md)。接入外部模型会发送请求并可能计费。

### 可选原版 Java Agent

```sh
python3 scripts/run_site.py dev --agent java
```

改用 `business,deepseek,persistent`，额外提供 `DEEPSEEK_API_KEY`、`AGENT_JDBC_URL`、`AGENT_DB_USER`、`AGENT_DB_PASSWORD`，为其准备独立且与业务库不同名的空 MySQL 库，允许 Flyway 迁移。原版 Agent 在 MySQL 8.4.2 测试时使用新建的 `utf8mb4`、`utf8mb4_bin` 库，详见 [V7 外键与排序规则记录](MEMORY.md)。配置 `AGENT_REDIS_*`，本地对象存储默认 `file`。此模式可能产生模型费用，保留原版确认和写入行为。启动器不会发送发布请求。

## 复用与停止

以上启动命令均可追加 `--check` 做本地环境和端口检查，不访问中间件或验证凭证。构建成功后可追加 `--skip-build` 复用当前产物与依赖，源码或依赖变更后重新构建。按 Ctrl+C 停止本次启动的进程。任一服务异常退出或等待单个端口超过 180 秒时启动器会停止其余进程。端口可用仅代表已监听，遇到错误请检查上方各服务日志。
