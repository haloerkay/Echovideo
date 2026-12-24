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
| `GET /notes/{jobId}` | 查询本人的任务。重启后后台检查过期租约，也可由本人查询触发检查 |
| `GET /notes/{jobId}/document` | 仅在 READY 时可取。正文块含来源摘要、模态及完整依赖范围，文字按纯文本显示 |
| `POST /notes/{jobId}/retry` | 仅允许单一失败依赖且符合尝试次数、预算和重新授权条件的 PARTIAL 任务 |

聊天使用 `POST /api/agent/runs`。例如页面上下文为 `{"videoId":"1001","playbackMs":75000,"sourceVersion":"<版本>"}` 时，“刚才讲了什么”取 45 至 75 秒，“刚才的转写”检索最近 60 秒，“读取刚才屏幕文字”跳过音频。“生成视频内容报告”只生成 HTML，沿用受权的报告下载接口。

## 业务模式

用户请求通过网站桥的 `/video-source`、`/video-content-media`、`/video-content-frame` 或 `/content-identity` 获取授权材料。后台处理只使用 `X-Content-Processing-Token`，笔记先向 `/notes-processing` 校验所有人。模型只接收已校验的媒体或文本，用户和平台凭证都不会传入。真实模式失败时不会转成演示。

| 环境变量 | 生效范围 |
|---|---|
| `ECHO_VIDEO_BASE_URL`、`ECHO_VIDEO_API_KEY`、`ECHO_VIDEO_MODEL` | OpenAI 兼容服务前缀、密钥和支持图像及 JSON 的模型名。服务前缀通常以 `/v1` 结尾。视觉请求调用 `/chat/completions` |
| `ECHO_VIDEO_ASR_MODEL` | 同一服务的 `/audio/transcriptions`，使用 `verbose_json` 和相对秒数。缺省时普通分析仅用采样帧。后台转写和笔记也可单独选用百炼 |
| `ECHO_VIDEO_PARALLEL=1` | 普通视频分析采用独立的音频和视觉请求，最多两组并发。默认按先转写后视觉的顺序执行，缓存按策略隔离 |
| `ECHO_VIDEO_BAILIAN_REGION`、`ECHO_VIDEO_BAILIAN_KEY` | 显式选择 `beijing` 或 `singapore` 并提供独立密钥，后台转写和笔记会将已校验的音频提交至对应百炼端点。未设置地区时使用普通 ASR 适配器 |
| `ECHO_VIDEO_TRANSCRIPT_WORKER=1` | 运行显式受理的转写任务并恢复过期租约。与转写查询开关独立 |
| `ECHO_VIDEO_TRANSCRIPT_QUERY=1` | 开启身份与只读转写查询，网站需开启内容读取。未发布的区间只报告缺口 |
| `ECHO_VIDEO_TRANSCRIPT_CHAT=1` | 开启明确请求转写的聊天分支，同时需要查询开关以及播放器版本和范围 |
| `ECHO_TRANSCRIPT_STAGE` | 绑定已发布回执的阶段，普通 ASR 默认 `transcribe-v1`，百炼默认 `bailian-qwen-audio-3.0-asr-flash-wav16k-v1`。更换处理规则或转写模型时应切换阶段 |
| `ECHO_VIDEO_NOTES=1` | 开启笔记。需要网站开启内容读取、处理和笔记授权，还要配置主服务的 `ECHO_MODEL_URL`、`ECHO_MODEL_NAME`、`ECHO_MODEL_TOKEN` 或主服务的模型目录，供结构化笔记生成和质量检查使用 |
| `ECHO_CONTENT_PROCESSING_TOKEN_FILE` | 业务平台处理令牌文件。后台转写与笔记共用，文件中为 32 至 256 个可打印 ASCII 字符 |

业务模式的转写查询、转写对话、后台转写与笔记默认关闭。演示模式这四项默认开启，可用 0 关闭。路由目录保持固定，关闭的查询和笔记入口返回 404。查询转写不会触发生产。创建笔记和建立索引可能产生模型费用。

## 显式转写与恢复

网站宿主在取得已授权的播放范围后调用 [admit_transcript](production.py)。返回值是该媒体单元的任务编号。用户侧继续走原有查询和引用接口。没有增加浏览器提交转写的 HTTP 接口。以下代码以演示账号读取 2001 为例，`svc` 由主服务完成启动。

```python
from uuid import uuid4

from echoagent.video import admit_transcript, prepare_transcript
from echoagent.video.bridge import video

p = await svc.bridge.principal("demo")
identity = await video(svc).identity(p, "2001")
request = dict(
    request_id=uuid4(),
    source_version=identity["asset"]["sourceVersion"],
    start=0,
    end=30000,
    anchor=30000,
)
job_id = await admit_transcript(svc, p, "2001", **request)
```

单元时长最多 30 秒，结束位置不能超过观看点。保留同一个请求编号，重复提交会核对请求人、资产、阶段、播放点及区间。同一租户、公共资产、撤销代次、处理阶段和区间可复用同一任务。已有调用方可继续用 `await prepare_transcript(svc, p, "2001", **request)` 等待结果，这条显式调用不依赖后台开关。

- [workers.py](workers.py) 跟随服务启停。转写和笔记分别轮询。单个转写工作者串行处理，首次认领后最多再尝试一次。平台授权在受理、领取、模型调用前和提交时分别检查。长调用每 30 秒检查授权并续租，租约不超过平台授权有效期。
- [production.py](production.py) 在发布前暂存回执。提交暂时失败时保留材料，30 秒后可重领，旧代次无法覆盖新结果。重启后只处理模型配置与阶段匹配的工作。已失败或过期的任务可用原请求显式调用 `prepare_transcript` 重新申请授权，累计尝试最多 10 次。撤销不允许这样重试。向供应商发请求前先记录派发标记。如果没有可验证的回执，超时或租约过期后会转入 `UNKNOWN`，停止自动重发，需要人工核实费用和结果。标记写入后、真正发出请求前崩溃也会保守地停住。
- [transcripts.py](transcripts.py) 在交付和引用回读前复验公开身份。查询按资产和阶段读取候选，再限制至 128 条、4 MiB、12 段和 8000 个 UTF-16 代码单元。回执损坏时保留缺口，单独回读损坏引用返回 503。大型资产仍需要数据库范围索引。

## 索引和全片笔记

[索引](index.py) 按 120 秒分段，两名工作者，最多 16 个等待任务，每用户最多两个。取消后会停止无人共用的分析。服务正常关闭时取消本进程索引。异常中断后，若心跳超过 120 秒，查询会返回 `INDEX_INTERRUPTED`。用户重新 POST 时复用已完成的同版本区间缓存。不会把用户登录令牌写入任务。未返回用量的普通分析按每次 8192 个 token 预留，无法据此推断实际计费。

[笔记任务](notes.py) 按 30 秒切段，每侧最多重叠 1 秒，分别生成转写和最多四帧的视觉材料。后台轮询本版本创建的任务，无需浏览器持续打开。任务中断后先检查租约。已暂存结果通过摘要和重新授权校验后可继续提交。只有调用标记而无结果时，租约到期后记为 `UNKNOWN`，任务进入 `PARTIAL`，用户获准重试才会把预留额计入已用预算。缺音轨、缺素材和未通过检查的文档不会发布。

[结构化正文和质量检查](synthesis.py) 在业务模式下使用同一个主服务模型，先生成草稿并复核。发现重大问题后修订一次，复检仍有问题才单独调用仲裁。每次调用单独记账。正文支持段落、列表、表格、公式和代码。服务端校验每块引用、章节顺序与全部已处理区间，并用素材重建依赖范围和摘要。此检查无法证明语义正确。演示模式使用固定样本和模拟复核。单次合成材料上限为 58000 字节，模型适配器另有预算。超过限制会停止生成，不会截断素材冒充完整笔记。

## 验证边界

- 使用主服务单写者 SQL 文档仓库，开发默认内存库，跨进程恢复须配置持久库。视频回执、笔记材料和文档仍存 SQL，未接入 Java 结果目录和外部对象存储。升级前的旧任务没有后台队列索引，旧策略的未完成笔记不能自动迁移。已发布笔记可按编号复验原策略和授权。
- 已实现相同区间的分析缓存。未覆盖原版可选的跨区间片段复用和 HTML 缩略图。后台轮询与主服务在同一个进程，未验证多进程调度。
- [旧测试](../../../tests/test_video.py) 和 [新增测试](../../../tests/test_video_v2.py) 采用内存或临时 SQLite、合成文本与 HTTPX 模拟服务检查授权、取消、回执、恢复、仲裁和查询契约。没有连接真实媒体、百炼、视觉模型或线上业务桥，无法据此推断真实质量、计费和吞吐量。
