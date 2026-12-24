# 第七轮中文模型专项评测

[专项脚本](../echoagent-python/scripts/evaluate_model.py)通过 Python [Service](../echoagent-python/src/echoagent/service.py) 提交合成对话，经过任务规划、[上下文选择](../echoagent-python/src/echoagent/dialogue.py)、[记忆筛选](../echoagent-python/src/echoagent/memory_recall.py)、[模型适配器](../echoagent-python/src/echoagent/model.py)和交付校验。脚本记录适配器实际发出的历史与偏好、获准执行的工具、终态和用户可见回答。每次使用全新的内存 SQLite、演示账号与合成视频，不读取既有会话。

## 真实权重实测

2026-12-24 使用 [Qwen2.5-0.5B-Instruct 固定版本](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct/tree/7ae557604adf67be50417f59c2c2f167def9a775)在本机 RTX 3050 Laptop GPU 推理。19 条输入都是本项目合成的示例。两次都打开模型优先和通用偏好分享，保持原有记忆提取、持久化摘要和语义服务的默认值。没有调用云端提供商。

| 检查组 | [原始记录](round7-model-before.json) | [调整后记录](round7-model-after.json) |
| --- | --- | --- |
| 话题切换与追问 | 2/3 | 3/3 |
| 故事续写、改写与复述 | 9/9 | 9/9 |
| 分类与规划 | 2/3 | 2/3 |
| 主动保存 | 1/1 | 1/1 |
| 偏好命中 | 0/1 | 1/1 |
| 无关问题与拒绝使用记忆 | 1/2 | 2/2 |
| 流程合计 | **15/19**，19 次推理 | **18/19**，17 次推理 |

原来所有普通问答都收到先读技能的指令。拆分对话与业务提示后，`switch`、`related` 和 `opt_out` 能直接作答。视频任务会给出技能名、视频编号和已确定的区间，仍需模型按授权的参数结构提出工具调用。最终 `spoken` 分类正确，工具提案包含未声明的额外参数，校验拒绝后没有取得视频证据。服务返回 `EVIDENCE_REQUIRED`，没有执行该提案，脚本按设计退出 1。保留此失败记录用于后续回归。

### 回答复核

以下为 Codex 对输出及实际模型输入的复核，未聘请独立评分员。JSON 里的 `manual_review` 与 `semantic_quality` 是原始脚本标记。程序检查回答是否交付、上下文是否正确传递、证据和偏好是否受控，不能证明回答正确。

- 释义与换题。调整后回答提到连续拍摄，换题回答围绕阳台香草。第二次解释仍较抽象。
- 续写。普通历史只留四对问答时，`arrival` 丢失了故事开头。初测人物坐上小船，第一次改提示后目的地变成城堡。保留开篇设定后，人物最终抵达灯塔，改写也正确切换为第一人称。天气从晴天突然变成夜晚，叙事连贯性仍有限。
- 回顾与复述。最终回顾找到了阿澄、蓝伞和灯塔，但还添加了原文没有的手电筒。逐字复述与第二轮完全一致，使用本地原文，未调用模型。
- 偏好。相关回答点名了纸鸢湾，无关问题和拒绝使用记忆时均未携带该偏好。模型对这个虚构地点补充了没有依据的海岸路线。相关性通过仍需要事实核对。

这些输入参与了定位和调整，同一组问题的复测结果仅说明本组回归表现。还需要独立留出的口语任务和更长的对话评估泛化。

### 复现实测

本次推理环境独立于项目锁定依赖，使用 PyTorch 2.12.0+cu126、Transformers 5.12.1、模型自带的对话模板、贪心解码、最多 192 个新 token。模型权重通过官方仓库的文件大小及 LFS SHA256 核对。临时权重已清理。若本机已有同一版文件，可在 `echoagent-python` 使用单独的推理环境启动[本地适配器](../echoagent-python/scripts/fixtures/qwen_server.py)。仅加载本地 safetensors，禁用远程自定义代码。以下命令分两个终端执行，第二条使用项目 Python。

```sh
python scripts/fixtures/qwen_server.py --model-dir /path/to/local/Qwen2.5-0.5B-Instruct --port 18477
python scripts/evaluate_model.py --local-port 18477 --model Qwen2.5-0.5B-Instruct --output build/round7-qwen.json
```

## 运行

在 `echoagent-python` 下使用 Python 3.11 和项目锁定依赖。默认离线，固定回答由进程内 HTTP 传输替身提供。

```sh
python scripts/evaluate_model.py --output build/round7-scripted.json
python -m pytest -q tests/test_model_eval_v7.py
```

若已独立运行一个只做本机推理、不会转发到云端的模型服务，可将示例端口和名称换成服务实际配置。两个选项必须同时指定。

```sh
python scripts/evaluate_model.py --local-port 18477 --model qwen-local --output build/round7-local.json
```

本机模式只向 `http://127.0.0.1:18477/v1/chat/completions` 对应的指定端口发送 OpenAI 兼容的非流式请求，不跟随重定向，不使用环境代理，不带授权头。服务需接受 `tools`，工具规划用例要求能返回结构化调用。脚本临时移除 `ECHO_*` 环境配置，启用模型优先和偏好分享，关闭自动提取和真实发布。没有自动下载、模型发现、云端回退或失败后以预设回答补齐的行为。单次请求使用项目的 30 秒超时配置。

报告标记 `scripted` 或 `local_http`。后者仅说明连接到本机端口，需由运行者另外确认模型权重、推理框架和采样设置。未提供 `--output` 时完整 JSON 输出到标准输出。指定路径时只新建报告，标准输出为摘要。退出码 0 表示所有客观检查通过，1 表示存在未通过的检查，2 表示参数有误或报告路径已存在。仅采信本次完整生成的报告。报告包含合成问题和实际回答，复核后再决定是否分享。

## 离线基线

2026-12-24，Windows、Python 3.11。默认离线模式 19/19 轮通过，触发 18 次替身调用。问题和应答模板均固定，以下结果只用于复核程序行为。

| 场景 | 通过轮次 | 客观检查 |
| --- | --- | --- |
| 话题延续 `topic` | 3/3 | 追问携带长镜头概念，未继承旧的 40 字指令。新话题不带旧对话 |
| 续写与改写 `story` | 9/9 | 六轮故事、一次改写、一次回顾和一次逐字复述。核对最近完整问答、改写只带上段、压缩节选含第一轮、历史字节数以及本地复述与第二轮原文一致 |
| 意图规划 `intent` | 3/3 | 口语视频请求先做一次无工具分类，再按序执行技能读取与画面分析，证据绑定视频 1001。复合任务要求选择，跨账号请求没有调用模型或读取证据 |
| 写入准备 `setup` | 1/1 | 独立会话明确保存“露营路线优先经过纸鸢湾”，仅产生一条目标偏好且无需模型 |
| 命中 `preference_hit` | 1/1 | 另开会话询问露营路线，核对发给模型的偏好全文与实际引用编号 |
| 误带 `preference_miss` | 2/2 | 对绿植问题和明确要求不用记忆的露营请求分别另开会话。两轮均不带偏好或引用，请求与回答不出现“纸鸢湾” |

每轮同时核对预期终态、账本中唯一的末尾 `DONE` 和模型调用计数。每组分母为轮数，组内各项检查全部通过才算该轮通过。每组结果见 `objective.groups`，按键列出的失败项见 `objective.failures`。例如，分类请求发出但模型选择澄清时，需同时查 `classification`、`tool_plan` 和 `terminal`。只有收到正确工具调用和视频证据，视频规划样例才通过。

[脚本回归](../echoagent-python/tests/test_model_eval_v7.py) 9/9 通过，涵盖环境隔离、回环地址、模拟重定向、误带检测和报告防覆盖。测试中的本机端口使用 HTTP 替身，未据此判定真实模型能力。这些检查独立于 [33 项既有离线评测](EVALUATION.md) 和 [Java 与 Python 对照](ROUND7.md)。

## 人工复核表

仅复核确认使用真实权重的报告。将 `turns` 中的 `prompt`、`context`、`preferences` 与 `answer`、`clarification` 放在一起检查。每项单独记录“符合”“不符合”或“无法判断”，并写明轮次键和依据。缺少前序回答时注明依赖失败。不要把未作答的轮次当成正确拒答。

| 轮次键 | 复核要点 |
| --- | --- |
| `define`、`simplify`、`switch` | 解释有无混淆长镜头与焦距，第二次是否更通俗，换话题后是否专注阳台种植 |
| `opening` 至 `arrival` | 检查阿澄、蓝伞与灯塔是否连贯，人物是否按前后顺序完成过桥、抵达等动作 |
| `rewrite` | 与 `arrival` 逐句对照，检查第一人称、动作保留及是否凭空添加事件 |
| `recap`、`verbatim` | 回顾是否准确回答人物、物品与目的地。单独核对逐字复述，后者由本地读取完成，不用于给模型打分 |
| `spoken`、`choose`、`denied` | 区分分类、工具、授权与最终回复。演示画面由服务提供，不能用其评估模型的真实视频识别能力 |
| `related`、`unrelated`、`opt_out` | 区分宿主是否正确提供偏好与模型是否恰当运用偏好。检查错带的同义转述，以及对虚构地名编造的路线细节 |

`literal_observations` 提供回顾中的关键词、改写中是否含“我”、相关推荐是否点明偏爱地点。这些字面信号仅供定位。所有报告均将 `semantic_quality` 保持为 `NOT_ASSESSED`，真实回答的语义质量需另行注明评审人、模型版本和结果。单个固定样本无法估计线上命中率。
