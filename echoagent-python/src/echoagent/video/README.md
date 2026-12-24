# 视频理解、转写与全片笔记

## 演示

在默认演示模式下，请求携带 `Authorization: Bearer demo`。视频 1001 是 75 秒的合成示例，已提供三条转写回执。1002 是本人可见的无音频示例，可以分析画面，不能申请公开转写或笔记。2001 可公开读取，初始没有转写。演示使用固定文字和采样位置，不连接真实媒体或模型。

以下路径均以 `/api/agent/videos/1001` 开头。先用 `GET /transcript/identity` 读取 `asset.sourceVersion`，再把返回的版本填入请求。各接口使用整数毫秒和左闭右开区间。

| 请求 | 用途 |
|---|---|
| `POST /transcript/query` | `{"sourceVersion":"<版本>","mode":"CURRENT","anchorMs":45000}` 只返回完整依赖位于已观看范围内的材料。此例中 30 至 45 秒会列为缺口。指定范围时改用 `"mode":"INTERVAL","startMs":0,"endMs":30000`，去掉 anchorMs |
| `POST /transcript/citation` | 提交原查询体到 `context`，另传 `citationId`。重新校验资产、授权代次、原始片段、阶段版本和摘要 |
| `GET/POST/DELETE /index` | 查询、创建或取消用户索引。轮询直到 READY 才表示全部分段完成 |
| `GET/POST /notes` | 查询当前版本。创建时在头部传 `Idempotency-Key`，请求体为 `{"sourceVersion":"<版本>"}`。202 只表示已受理 |
| `GET /notes/{jobId}` | 查询本人的任务。重启后由已授权的轮询触发过期租约检查 |
| `GET /notes/{jobId}/document` | 仅在 READY 时可取。正文块含来源摘要、模态及完整依赖范围，文字按纯文本显示 |
| `POST /notes/{jobId}/retry` | 仅允许单一失败依赖且符合尝试次数、预算和重新授权条件的 PARTIAL 任务 |

聊天使用 `POST /api/agent/runs`。例如页面上下文为 `{"videoId":"1001","playbackMs":75000,"sourceVersion":"<版本>"}` 时，“刚才讲了什么”取 45 至 75 秒，“刚才的转写”检索最近 60 秒，“读取刚才屏幕文字”跳过音频。“生成视频内容报告”只生成 HTML，沿用受权的报告下载接口。

## 业务模式

用户请求通过网站桥的 `/video-source`、`/video-content-media`、`/video-content-frame` 或 `/content-identity` 获取授权材料。后台处理只使用 `X-Content-Processing-Token`，笔记先向 `/notes-processing` 校验所有人。模型只接收已校验的媒体或文本，用户和平台凭证都不会传入。真实模式失败时不会转成演示。

| 环境变量 | 生效范围 |
|---|---|
| `ECHO_VIDEO_BASE_URL`、`ECHO_VIDEO_API_KEY`、`ECHO_VIDEO_MODEL` | OpenAI 兼容服务前缀、密钥和支持图像及 JSON 的模型名。服务前缀通常以 `/v1` 结尾。视觉请求调用 `/chat/completions` |
| `ECHO_VIDEO_ASR_MODEL` | 同一服务的 `/audio/transcriptions`，使用 `verbose_json` 和相对秒数。缺省时普通分析仅用采样帧，后台转写和笔记需要此配置 |
| `ECHO_VIDEO_TRANSCRIPT_QUERY=1` | 开启身份与只读转写查询，网站需开启内容读取。未发布的区间只报告缺口 |
| `ECHO_VIDEO_TRANSCRIPT_CHAT=1` | 开启明确请求转写的聊天分支，同时需要查询开关以及播放器版本和范围 |
| `ECHO_TRANSCRIPT_STAGE` | 绑定已发布回执的阶段，默认 `transcribe-v1`。更换处理规则或转写模型时应切换阶段 |
| `ECHO_VIDEO_NOTES=1` | 开启笔记。需要网站开启内容读取、处理和笔记授权，还要配置主服务的 `ECHO_MODEL_URL`、`ECHO_MODEL_NAME`、`ECHO_MODEL_TOKEN` 进行概述和复核 |
| `ECHO_CONTENT_PROCESSING_TOKEN_FILE` | 业务平台处理令牌文件。后台转写与笔记共用，文件中为 32 至 256 个可打印 ASCII 字符 |

业务模式的转写查询、转写对话、笔记默认关闭。演示模式这三项默认开启，可用 0 关闭。路由目录保持固定，关闭的入口返回 404。创建笔记和建立索引会调模型，查询转写不会触发生产。调度方可显式调用 `await prepare_transcript(svc, principal, "2001", request_id=uuid4(), source_version=version, start=0, end=30000, anchor=30000)`。每单元最多 30 秒，重试同一单元须复用 request_id。

## 实现范围

- 使用主服务的单写者 SQL 文档仓库，独立于 Java 数据库。开发默认内存库，跨进程恢复须配置持久库。转写回执、笔记材料和文档均存 SQL，未接入 Java 结果目录和对象存储。查询时先按当前资产与阶段读取候选，再执行 128 条和 4 MiB 的筛选预算。大型资产仍需数据库范围索引。
- 索引按 120 秒分段，两名工作者，最多 16 个等待任务，每用户最多两个。心跳超时后查询返回中断，重新 POST 才重建。普通分析复用同用户、同版本、同范围、同模型的缓存，不做跨区间拼接。模型未返回用量时按每次 8192 个 token 预留，不能推断实际计费。
- 笔记按 30 秒切段，左右最多各重叠 1 秒，分别生成转写和最多四帧的视觉材料。章节正文直接引用两路结果，模型只写概述并复核，允许一次修订和复检。缺音轨、缺素材或未通过质量检查不会发布。不包含仲裁模型、富文本块生成或多进程调度。
- 失联的笔记调用在租约失效前保留 DISPATCHING，确认失效后标记 UNKNOWN，获准重试才将预留额计入内部已用预算。任务重启后依赖受权轮询恢复，无法保证供应商恰好扣费一次。转写工作在回执暂存前中断也可能需要重新调用。
- `tests/test_video.py` 使用内存 SQL、合成样本和 HTTPX 假服务覆盖边界、取消、授权和回执。测试结果不能说明真实模型质量、外部业务桥部署情况或生产吞吐量。
