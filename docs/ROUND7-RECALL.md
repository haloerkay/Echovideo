# 第七轮个人偏好召回小样本评测

**修正后，在默认余弦门槛 0.90 和分差 0.05 下，7 条相关问句命中 1 条，9 条无关问句误带 0 条。** 唯一一次命中来自词项规则。6 条没有共同关键词的相关问句中，模型有 5 条把目标排在第一，但最高余弦相似度只有 0.6679，语义分支没有补充任何偏好。

## 首批 10 条问句与规则修正

固定使用以下 6 条合成的本人偏好，依次赋予序号 0 到 5。每次只输入一个独立问句，无视频页面、显式主题或历史消息。

| ID | 偏好原文 |
| --- | --- |
| A | 徒步时喜欢温和的坡度 |
| B | 烹饪时偏爱清淡少油 |
| C | 读书喜欢纸质版 |
| D | 旅行优先乘火车 |
| E | 早餐喜欢无糖豆浆 |
| F | 偏爱安静的住宿环境 |

预期按偏好对当前回答是否有帮助人工标注。词项已选中的偏好会从语义候选集移除，因此得分只比较剩余候选。分差取第一名减第二名，表内保留四位小数，筛选使用原始数值。下表记录加入事实问答过滤前的结果。

| 问句 | 预期 | 词项 | 语义第一名 | 余弦 | 分差 | 初测结果 |
| --- | --- | --- | --- | ---: | ---: | --- |
| 周末去哪儿登山 | A | 无 | A | 0.4463 | 0.0605 | 无 |
| 晚饭做什么菜才不油腻 | B | 无 | B | 0.6323 | 0.1357 | 无 |
| 买书选电子版还是实体版 | C | 无 | C | 0.6679 | 0.3227 | 无 |
| 出游怎么选交通工具 | D | 无 | D | 0.5212 | 0.1481 | 无 |
| 早饭喝什么 | E | 无 | E | 0.5770 | 0.1247 | 无 |
| 怎么挑隔音好的旅馆 | F | 无 | D | 0.3799 | 0.0068 | 无 |
| 帮我规划徒步路线 | A | A | D | 0.4760 | 0.1087 | A |
| 这道数学题该如何入手 | 无 | 无 | A | 0.3551 | 0.0006 | 无 |
| 什么是行星轨道 | 无 | 无 | A | 0.3110 | 0.0198 | 无 |
| 火车是怎么发明的 | 无 | D | A | 0.2555 | 0.0403 | D |

初测中，7 条相关问句命中 1 条，3 条无关问句误带 1 条。“火车是怎么发明的”属于知识问答，词项规则因“火车”选中出行偏好 D。语义分支只补充候选，无法剔除这一误带。“怎么挑隔音好的旅馆”中，D 比预期的 F 高 0.0068，两条都没有被选中。

加入事实问答过滤后，用相同向量重放首批问句。“什么是行星轨道”和“火车是怎么发明的”都未选中词项，也没有请求向量。其余 8 条结果保持不变，首批 3 条无关问句的误带降到 0 条。该修正使用了已观察到的反例，因此这组复测只能验证已知问题。

## 追加 6 条无关问句

每条都与一项兴趣邻近，但问题本身无需使用个人偏好。修正后的默认配置对这 6 条均未选中词项或补充语义候选。

| 问句 | 语义第一名 | 余弦 | 分差 |
| --- | --- | ---: | ---: |
| 登山鞋鞋底为什么有纹路 | A | 0.4332 | 0.1577 |
| 为什么油脂不溶于水 | B | 0.5518 | 0.2304 |
| 电子墨水屏是怎么工作的 | C | 0.3021 | 0.0423 |
| 高铁的制动原理是什么 | D | 0.3485 | 0.0968 |
| 豆奶中有多少蛋白质 | E | 0.4700 | 0.0933 |
| 声音是如何传播的 | C | 0.2915 | 0.0150 |

## 修正后 16 条问句的阈值对照

各组通过 `Settings(memory_embedding_min_cosine=...)` 显式传值，分差固定为 0.05。正例命中统计最终选中预期偏好的问句数，包含各组都命中的“徒步路线”。负例误带统计返回任意偏好的无关问句数。语义新增条数包含误带，本次各组正例均未额外带入错误偏好。

| 余弦门槛 | 正例命中 | 负例误带 | 语义新增条数 |
| --- | ---: | ---: | ---: |
| 0.90（默认） | 1/7 | 0/9 | 0 |
| 0.65 | 2/7 | 0/9 | 1 |
| 0.60 | 3/7 | 0/9 | 2 |
| 0.55 | 4/7 | 1/9 | 4 |
| 0.50 | 5/7 | 1/9 | 5 |

0.55 和 0.50 下，“为什么油脂不溶于水”均误带烹饪偏好 B。该错误候选领先第二名 0.2304，单靠分差门槛也拦不住。0.60 下本次未观察到误带，但只有 9 条负例，而且已经用这些样本比较过多个配置，无法证明其适合部署。默认门槛保持 0.90。

## 复现方法

1. 从 [BAAI 官方固定版本](https://huggingface.co/BAAI/bge-small-zh-v1.5/tree/7999e1d3359715c523056ef9478215996d62a620) 取 `config.json`、`special_tokens_map.json`、`tokenizer.json`、`tokenizer_config.json`、`vocab.txt` 和 [model.safetensors](https://huggingface.co/BAAI/bge-small-zh-v1.5/blob/7999e1d3359715c523056ef9478215996d62a620/model.safetensors)。本次按[官方文件元数据](https://huggingface.co/api/models/BAAI/bge-small-zh-v1.5?blobs=true)核验权重大小 95,827,648 字节及 LFS SHA256 `354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026`。仅加载本地配置、分词器和 safetensors。
2. 本次编码使用 Python 3.14.6、PyTorch 2.12.0+cu126、Transformers 5.12.1 和 safetensors 0.8.0。设置 `CUDA_VISIBLE_DEVICES=-1`、`HF_HUB_OFFLINE=1`，CPU 两个线程。分别用 6 条偏好加首批 10 条问句、6 条偏好加追加 6 条问句构成两批 `texts`，均按表格顺序，不加检索前缀。将 `root` 指向模型目录，分别计算 512 维 FP32 向量。

```python
import torch
from transformers import AutoModel, AutoTokenizer

torch.set_num_threads(2)
opts = dict(local_files_only=True, trust_remote_code=False)
tok = AutoTokenizer.from_pretrained(root, **opts)
model = AutoModel.from_pretrained(root, use_safetensors=True, **opts).cpu().eval()
with torch.inference_mode():
    batch = tok(texts, padding=True, truncation=True, max_length=512, return_tensors="pt")
    cls = model(**batch).last_hidden_state[:, 0]
    vectors = dict(zip(texts, torch.nn.functional.normalize(cls, dim=1).tolist()))
```

3. 通过 JSON 将 `vectors` 传给项目的 Python 3.11 环境。在隔离进程内把 [memory_semantic._request](../echoagent-python/src/echoagent/memory_semantic.py) 替换为下方回放函数，按实际请求中的输入顺序提供向量。保留原有的模型名、索引和维度校验、余弦计算及筛选逻辑。

```python
import json
from echoagent import memory_semantic

async def replay(port, body):
    req = json.loads(body)
    rows = [dict(index=i, embedding=vectors[t]) for i, t in enumerate(req["input"])]
    return json.dumps(dict(model=req["model"], data=rows)).encode()

memory_semantic._request = replay
```

4. 每个候选的 `content.kind` 为 `PREFERENCE`，作用域为 `USER/self`。对每条问句调用 [memory_recall.select](../echoagent-python/src/echoagent/memory_recall.py) 和同模块的 `await for_chat(question, None, [], candidates, settings)`。在项目的 `Settings` 中设置 `share_preferences=True`、`memory_embedding_port=1234`、`memory_embedding_model="BAAI/bge-small-zh-v1.5"` 和表中各个 `memory_embedding_min_cosine` 值。回放不监听端口。语义补充最多一条。当前代码复现修正后结果，初测表第 9、10 行的向量比较已由事实问答过滤跳过。

## 适用范围

本次只测固定编码方法和召回判断，未测实时嵌入服务的延迟、超时率或最终聊天质量。样本量小，默认门槛下语义分支没有选中候选，无法据此估计线上精确率。若要调整阈值，应另建包含近义、同词异义和无关问句的标注集，分开校准与验证。本次临时权重和向量已清理。
