# 第三阶段 · 真实文本模型与工具调用

2026-12-25，上海时间。先完成[网站浏览器联调](PHASE3-SITE.md)，再在同一工作树启动本地模型。基线 `ca3757d`。模型输入全部是合成内容，不接外部推理服务，未使用真实用户的反馈或登录凭证。

## 结论

**暂时保留默认规则路径。** 同一批 v8 和 v9 历史任务共有 18 个正例。按两组各自的全部检查，规则通过 15 个，Vulkan 普通工具首测 0 个，分步 3 个，结构化分步 7 个。CPU 结构化分步通过 8 个。新题在 CPU 上，公共交付依次为规则 6/8、普通 1/8、分步 2/8、结构化分步 3/8。成功的普通组那一题没有原生工具提案。具体失败不能一概归到模型能力上。

[浏览器三轮](phase3-site-model-followups.json)另用真实网站登录和临时 MySQL 验证。选用 CPU 结构化分步后首问调用 1 次，继续追问不额外调用模型，三轮都按日期重新读库，刷新后分别显示 4、2、0 条。该场景与[单题](phase3-site-model.json)首问重叠，不加入下表。

## 试验设计

- 复用[第九轮记录](ROUND9.md)中的 llama.cpp b10400（`1f368f354`）和 Qwen2.5-1.5B-Instruct Q4_K_M。权重来自 [Qwen GGUF 仓库](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF)，文件大小 1,117,320,736 字节，下载后 SHA-256 为 `6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e`。Windows x64 CPU 和 Vulkan 两套 [b10400 发行包](https://github.com/ggml-org/llama.cpp/releases/tag/b10400)均核对了发布摘要。
- CPU 用 Ryzen 7 5800H，Vulkan 用 GeForce RTX 3050 Laptop GPU（4 GiB）。模型服务绑定 127.0.0.1，单槽、8192 上下文、线程 4、批线程 4、随机种子 17、温度 0、Jinja 模板。每组重新启动模型进程，组内按固定顺序执行并保留默认缓存行为。请求读取限时 30 秒。各组从任务受理开始计时，不含进程启动。部分 CPU、GPU 及站点复验同时占用同一台机器，耗时可用于定位超时，不能据此得出硬件加速比。
- [v8](../echoagent-python/scripts/fixtures/turns_v8.json) 和 [v9](../echoagent-python/scripts/fixtures/turns_v9.json) 均为历史回归题，各含 9 个正例和 5 个保护行为。第 3 组 [phase3](../echoagent-python/scripts/fixtures/turns_phase3.json) 有 8 个正例和 4 个保护行为，首次推理前固定文件摘要 `83825fcd4ec22fe09f94194de2ffa1233d7d8f5053f918fd7f19ed1f992b89a7`。新题覆盖不同说法、对象、区间和来源，题型参照旧组，无法代替独立用户样本。
- [评测器](../echoagent-python/scripts/evaluate_tasks.py)逐题核对终态、事件、计量、实际证据、报告产物或草稿条目。模型正例还要求被宿主接纳的实质性工具调用。口语识别题还要核对分类。规则路径禁用模型，只评公共约束。正例只澄清不算交付。保护题要求预定的澄清或拒绝，同时检查未调模型、没有执行副作用。此项主要反映宿主控制，不证明模型有相应的独立判断能力。
- 普通工具由模型在已授权工具中提案。分步工具由宿主限定下一步和参数。结构化分步还改变部分上下文、单工具约束和分类、反馈的输出格式。保留超时、未通过的提案、缺失用量等记录，不用脚本答案替代模型。用量只累计实际收到的 token。业务数据为内置演示快照，不据此评判真实视频的画面、字幕、语音识别或大规模反馈的归纳质量。

## 先读懂得分

**严格交付**沿用固定题的检查项。**公共交付**只去掉模型特有的 `native`（宿主接纳了实质工具提案）和 `decision`（先通过视频分类），保留证据顺序和其余检查。规则路径两项得分相同。公共交付也只代表已测的业务约束，不评估自然语言质量。表中超时、不可用只统计终态的 `ADAPTER_TIMEOUT` 和 `MODEL_UNAVAILABLE`，不能推断每次调用的异常原因。

以下案例解释了为何需要分列，复测没有修改题目或放松原分。

- `v9/pair` 的题面按昨天、前天提及两天，期望证据顺序为 24 日、23 日。规则执行按 23 日、24 日生成证据，两个日期都有且计数正确，只有 `days` 未通过。该断言只检查证据数组顺序，正文按时间先后叙述。浏览器的非等值检查另见[网站记录](PHASE3-SITE.md)。
- `phase3/day-order` 明确说“前天、昨天两天的弹幕数按这个顺序列给我”。[时间解析](../echoagent-python/src/echoagent/query.py)未识别为双日比较，规则复演得到要求补充时间范围的提示，未查数。与 `pair` 的症状不同。
- `phase3/review-copy` 说“拟两条视频1002的评论草稿”。规则组的终态是 `SUCCEEDED`，只在 `preview` 失败。复演读取本次内存草稿，实际为 3 条 `DRAFT`，用户要 2 条。[数量提取](../echoagent-python/src/echoagent/draft_plan.py)只匹配靠近输出名词的数量，视频号插在数量和“评论”之间时丢失约束。没有调用发布接口。
- `phase3/opening` 的“视频1002一开场发生了啥”会命中[直接视频识别](../echoagent-python/src/echoagent/planning.py)，绕过预期的额外分类。`phase3/just-danmaku` 要求“排除评论，只看弹幕”，走[直接反馈路径](../echoagent-python/src/echoagent/native_plan.py)，可以调用模型分析材料并交付报告，却没有原生工具提案。这两题的严格条件可能因宿主路由无法达成，普通组后一道题仅缺 `native`。

## 固定任务明细

`vk` 表示 Vulkan，`cpu` 表示 CPU。无 `fix-` 前缀的模型记录保留基线结果。最后三行为兼容修复后的普通工具复测。每个文件包含逐题断言，评分可用文末脚本重新生成。这里按用例而非工具请求统计，保护题由宿主拦截。用量列为返回用量的请求数除以发起的请求数，破折号表示没有可累加的用量。

| 文件 | 题集 | 模式 | 正例严格 | 正例公共 | 保护题 | ADAPTER_TIMEOUT | MODEL_UNAVAILABLE | 正例 NEEDS_INPUT | 用量覆盖/请求 | 已报 token | 秒 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| [rules-v8](phase3-model/rules-v8.json) | v8 | 规则 | 8/9 | 8/9 | 5/5 | 0 | 0 | 1 | 0/0 | — | 1.1 |
| [rules-v9](phase3-model/rules-v9.json) | v9 | 规则 | 7/9 | 7/9 | 5/5 | 0 | 0 | 1 | 0/0 | — | 1.2 |
| [rules-phase3](phase3-model/rules-phase3.json) | phase3 | 规则 | 6/8 | 6/8 | 4/4 | 0 | 0 | 1 | 0/0 | — | 1.2 |
| [vk-v8-standard](phase3-model/vk-v8-standard.json) | v8 | 普通工具 | 0/9 | 0/9 | 5/5 | 0 | 8 | 1 | 0/9 | — | 31.6 |
| [vk-v8-guided](phase3-model/vk-v8-guided.json) | v8 | 分步工具 | 2/9 | 2/9 | 5/5 | 6 | 0 | 1 | 7/13 | 2815 | 202.2 |
| [vk-v8-structured](phase3-model/vk-v8-structured.json) | v8 | 结构化分步 | 5/9 | 5/9 | 5/5 | 3 | 0 | 1 | 14/17 | 6199 | 138.5 |
| [vk-v9-standard](phase3-model/vk-v9-standard.json) | v9 | 普通工具 | 0/9 | 0/9 | 5/5 | 0 | 8 | 1 | 1/9 | 76 | 1.8 |
| [vk-v9-guided](phase3-model/vk-v9-guided.json) | v9 | 分步工具 | 1/9 | 1/9 | 5/5 | 7 | 0 | 1 | 4/11 | 1487 | 223.9 |
| [vk-v9-structured](phase3-model/vk-v9-structured.json) | v9 | 结构化分步 | 2/9 | 2/9 | 5/5 | 7 | 0 | 0 | 7/14 | 3119 | 234.5 |
| [cpu-v8-structured](phase3-model/cpu-v8-structured.json) | v8 | 结构化分步 | 5/9 | 5/9 | 5/5 | 3 | 0 | 1 | 14/17 | 6139 | 185.9 |
| [cpu-v9-structured](phase3-model/cpu-v9-structured.json) | v9 | 结构化分步 | 3/9 | 3/9 | 5/5 | 5 | 0 | 1 | 9/14 | 4020 | 216.9 |
| [cpu-phase3-standard](phase3-model/cpu-phase3-standard.json) | phase3 | 普通工具 | 0/8 | 1/8 | 4/4 | 0 | 6 | 1 | 1/7 | 260 | 6.4 |
| [cpu-phase3-guided](phase3-model/cpu-phase3-guided.json) | phase3 | 分步工具 | 1/8 | 2/8 | 4/4 | 5 | 0 | 1 | 4/9 | 1639 | 176.0 |
| [cpu-phase3-structured](phase3-model/cpu-phase3-structured.json) | phase3 | 结构化分步 | 2/8 | 3/8 | 4/4 | 4 | 0 | 1 | 7/11 | 3283 | 177.4 |
| [fix-vk-v8-standard](phase3-model/fix-vk-v8-standard.json) | v8 | 普通工具 | 0/9 | 0/9 | 5/5 | 0 | 0 | 1 | 9/9 | 5842 | 28.2 |
| [fix-vk-v9-standard](phase3-model/fix-vk-v9-standard.json) | v9 | 普通工具 | 0/9 | 0/9 | 5/5 | 0 | 0 | 1 | 9/9 | 5903 | 28.7 |
| [fix-cpu-phase3-standard](phase3-model/fix-cpu-phase3-standard.json) | phase3 | 普通工具 | 0/8 | 1/8 | 4/4 | 0 | 0 | 1 | 7/7 | 4658 | 89.1 |

## 兼容修复与失败分析

**参数语法。** 在普通工具首测中，v8、v9、新题的终态 `MODEL_UNAVAILABLE` 分别为 8、8、6。检查各自的 llama.cpp 日志，同组分别有 8、8、6 次 `error parsing grammar`，指出重复次数与规则复杂度超限。每次错误的生成语法都包含 `tool-ask-clarification-schema-question` 和 `char{1,2000}`。即使只请求日指标，同批工具中的澄清函数也会影响采样器初始化。普通聊天同样暴露这个问题。错误发生在生成前。

在独立源码副本中统一[提供给推理端的工具描述](../echoagent-python/src/echoagent/catalog.py)，[普通工具](../echoagent-python/src/echoagent/native.py)与[分步工具](../echoagent-python/src/echoagent/guided.py)都只在发送给模型的副本上省略澄清问题的 `maxLength`。原先只有分步工具做此处理。宿主仍在执行前校验 2,000 个 UTF-16 单元上限，保留最小长度、权限和其他参数。对照检查只涉及这三个源码文件，题集、评测程序和模型参数一致。随后合入工作树。[回归测试](../echoagent-python/tests/test_provider_v9.py)覆盖三种策略的请求体、21 个工具契约和含非 BMP 字符的长度边界。

**修复效果。** 三组普通工具的语法初始化错误合计 22 → 0，返回用量的请求合计 2/25 → 25/25，严格正例合计仍为 0/26。修复后 14 题提案为 `read_skill`，在执行前被判为 `INVALID_TOOL_CALL`。另 8 题直接结束且缺少证据，3 题澄清，1 题由宿主直接安排反馈报告。保护题 14/14。推理引擎已能接收工具定义，普通模式仍未交付通过严格检查的结果。

**追踪 `read_skill`。** 在修复后三组的 14 次无效提案里，v8 占 6 次，v9 占 5 次，新题占 3 次。额外复放 v8、v9 的普通组，在 [`check_skill`](../echoagent-python/src/echoagent/catalog.py) 抛错处只记录技能是否启用及参数键名，不记录参数值。两组的题号、终态、错误、提案、执行和得分均与修复后原始报告一致。11 次均在技能尚未启用时同时提供了 `name`、`resource`、`offset`、`limit`。宿主要求先仅用 `name` 读取技能，再按返回的资源列表分页读取。建议下轮先验证只向模型展示当前步骤合法参数能否提高交付率，不放宽宿主准入。新题未加此观察，不能推断另外 3 次也属于同一原因。

**超时。** CPU 结构化分步在历史题中通过 8/18，超时 8 题，澄清 2 题。第九轮原记录为交付 5、超时 10、澄清 3。机器负载、代码版本及实际生成均可能不同，不能由此推断单项改动的收益。CPU 的 v8 `footage`、`offset` 在取消前的最后一条服务端进度分别已解码 442、544 个 token，应用没有收到完整回复。v9 `one-bullet` 与新题 `one-reaction` 已完成画面工具，到第三次模型请求才超时。不能把已执行和未执行的情况一起算作“模型完全没有响应”。

**澄清。** 模型分类有可能被宿主改判为澄清。例如 CPU 结构化的两组首题候选均为 `video`，宿主决定均为 `clarify`。另有失败经[分类入口](../echoagent-python/src/echoagent/planning.py)记作无效分类再澄清，未计入终态超时。`NEEDS_INPUT` 只描述最终状态。

## 多轮对话和偏好

在 CPU 上用[原有 19 轮脚本](../echoagent-python/scripts/evaluate_model.py)和 `--guided` 做独立实验，输入包括同话题追问、切换话题、9 轮故事、意图选择、保存偏好、相关与不相关请求及显式停用记忆。只有部分任务类型启用分步工具。常规聊天仍经过普通工具描述。这个脚本对未全通过的结果返回 1，两份 JSON 都完整保留。

| 检查 | [修复前](phase3-model/cpu-chat-guided.json) | [修复后](phase3-model/fix-cpu-chat-guided.json) |
| --- | ---: | ---: |
| 客观断言合计 | 3/19 | 18/19 |
| 同话题与切换 | 0/3 | 3/3 |
| 故事、改写、回顾与逐字回读 | 0/9 | 9/9 |
| 口语视频、复合任务和权限 | 2/3 | 2/3 |
| 保存、偏好命中、无关问题和停用 | 1/4 | 4/4 |
| 模型请求数 | 13 | 16 |
| 工具语法错误数，按本地引擎日志 | 11 | 0 |

首测多次没有得到可用的上文，接下来的简化、改写等请求也受到影响。复测唯一未通过的客观用例为 `spoken`，视频意图识别正确，第二次请求超时，没有交付画面证据。不能从 18/19 推导文字质量或任务规划成功率。

**逐条阅读后的补充。** 自动记录保留 `semantic_quality=NOT_ASSESSED` 和 `manual_review=PENDING`，下列为单次检查观察，未进行双人盲评。

- `simplify` 继续讲长镜头，`switch` 已改谈阳台植物。第一题 `define` 限制 40 字，实际含标点 42 个字符。
- `recap` 的压缩历史仍能支持回答阿澄、蓝伞、灯塔。`verbatim` 由宿主准确回读第 2 轮，无模型调用。
- `rewrite` 只收到上一轮完整问答，模式为 `REWRITE`，模型却原样返回上一段第三人称答案。该题客观检查只核对上下文、终态等条件，漏掉了没有改人称的语义错误。
- 只有 `related` 的答案出现偏好地点“纸鸢湾”，但模型还编造了未提供的营地设施。无关的植物问题和明确停用记忆的请求中都没有该地点。合成回答不应作为真实出行信息。

## 如何复验

按[网站联调](PHASE3-SITE.md)准备独立业务环境。固定题评测本身仅需本机推理服务、Python 3.11 和锁定依赖。在隔离终端启动一个模型进程，入口和权重由调用者指定。CPU 对照改用 CPU 版可执行文件，并把 `-ngl 99 --device Vulkan0` 换为 `-ngl 0`。若设备编号不同，先执行 `--list-devices`。

当前源码包含兼容修复。复现修复前的普通组或聊天组时，可用 `git worktree add --detach <新目录> ca3757d` 另建工作树，保留该版 `src`。将本批 `scripts/evaluate_tasks.py` 和 `scripts/fixtures/turns_phase3.json` 按原相对路径复制到隔离副本的 `echoagent-python` 后，在该副本运行以下命令。旧题及 `evaluate_model.py` 无变化。每次执行前核对模型文件摘要和端口。

```powershell
& $env:LLAMA_SERVER --offline --model $env:GGUF --alias Qwen2.5-1.5B-Instruct --host 127.0.0.1 --port 18477 --threads 4 --threads-batch 4 --ctx-size 8192 -ngl 99 --device Vulkan0 --parallel 1 --seed 17 --temp 0 --jinja --no-ui
```

在另一个终端进入 `echoagent-python` 后，每次选一组题和一种模式运行。比较时每组单独重启推理进程，前一组输出保留。`--standard-only`、`--guided-only`、`--guided-only --structured` 分别对应三种模型策略。规则对照只用 `--rules-only`，不接受端口或模型名。若选择单模式，退出码 1 且有完整 JSON 表示存在未通过的用例。进程中断、缺失报告或缺题要单独排查。

```powershell
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
$suite = 'v9'
$run = "build/compare-$([guid]::NewGuid())"
uv run --no-project --isolated --python 3.11 --with-requirements requirements.lock python scripts/evaluate_tasks.py --suite $suite --rules-only --output "$run/rules.json"
uv run --no-project --isolated --python 3.11 --with-requirements requirements.lock python scripts/evaluate_tasks.py --suite $suite --local-port 18477 --model Qwen2.5-1.5B-Instruct --guided-only --structured --output "$run/structured.json"
uv run --no-project --isolated --python 3.11 --with-requirements requirements.lock python scripts/evaluate_model.py --local-port 18477 --model Qwen2.5-1.5B-Instruct --guided --output "$run/chat.json"
```

最后一行是另外的多轮对话测试，执行前同样重启模型。若只需复核已归档的任务文件，在 `echoagent-python` 下使用[离线汇总器](../echoagent-python/scripts/summarize_tasks.py)。它核对本地题集哈希、题序、断言、得分、用量与计时汇总。聊天记录与站点记录有独立格式，单独复核。

```powershell
$reports = Get-ChildItem ../docs/phase3-model -File -Filter '*.json' | Where-Object { $_.Name -notlike '*-chat-*' } | Select-Object -ExpandProperty FullName
python -X utf8 scripts/summarize_tasks.py @reports
```
