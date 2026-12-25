# 第八轮个人偏好召回与独立复验

**保留默认门槛 0.90，继续默认关闭偏好共享、语义服务和双视图。** 最后独立的 22 个创作场景中，开启共享并使用 0.90 时，正例只正确命中 3/8，负例误带从第七轮的 10/14 降至 1/14。把门槛降至 0.50 没有多命中任何正例，反而把一条素材备份偏好带到了拍摄问题中。双视图也没有拦住这次误选。

## 哪些数字能用于判断效果

每个问句单独执行，只有当前组自造的 `USER/self` 偏好，无主题、页面和历史消息。调用 [evaluate_recall.evaluate](../echoagent-python/scripts/evaluate_recall.py#L43-L78) 比较直接词项结果和 `memory_recall.for_chat` 最终选择。评测只包一层计数与校验，真实调用本机 HTTP 嵌入端点。请求失败、模型不符、索引或向量非法会中止该次报告。**只测召回器，未测意图路由、最终回复或线上用户**。业务请求在实际系统中还可能被分流到工具路径。

正例预期恰好一个 ID，最终列表只有这个 ID 才计为命中。正例错带指返回至少一个意外 ID，包括正确和错误同时返回。正例空选只算漏召。负例预期空列表，选中任何 ID 都算误带。调用数统计 HTTP 请求次数，一次请求能编码多段文本。

| 固定问句与标注 | 正 / 负 | 在开发中的用途 |
| --- | ---: | --- |
| [第七轮原题](../echoagent-python/scripts/fixtures/recall_reference_v7.json) | 7 / 9 | 已知基线，沿用[上轮表格](ROUND7-RECALL.md)的偏好顺序和问题 |
| [新增生活题](../echoagent-python/scripts/fixtures/recall_holdout_v8.json) | 12 / 18 | 开发前固定，首次运行后用于修正规则 |
| [首次独立创作题](../echoagent-python/scripts/fixtures/recall_blind_v8.json) | 8 / 12 | 独立出题，首次暴露误带，此后转为回归题 |
| [最终独立创作题](../echoagent-python/scripts/fixtures/recall_final_v8.json) | 8 / 14 | 召回代码定版后才读取，测后未改规则、阈值或标注 |

### 最后 22 题单独报告

| 实现 | 正例命中 | 正例错带 | 负例误带 | 调用数 |
| --- | ---: | ---: | ---: | ---: |
| 第七轮，0.90 | 2/8 | 3/8 | 10/14 | 15 |
| 第七轮，0.50 | 2/8 | 4/8 | 10/14 | 15 |
| 第八轮，仅词项 | 3/8 | 0/8 | 1/14 | 0 |
| 第八轮，0.90 单视图 | 3/8 | 0/8 | 1/14 | 2 |
| 第八轮，0.90 双视图 | 3/8 | 0/8 | 1/14 | 1 |
| 第八轮，0.50 单视图 | 3/8 | 1/8 | 1/14 | 2 |
| 第八轮，0.50 双视图 | 3/8 | 1/8 | 1/14 | 1 |

命中的是第 2、3、7 题，分别通过“封面 / 配色”“教程”“封面”匹配。失败分布如下。

- 第 1 题问面馆拍摄设备和画幅。A 提到“视频”，未通过进入嵌入服务前的文本过滤。词项无重合，0.90 空选，0.50 的两种配置都误选 F。**两个查询都同意，也可能只是从缺少正确答案的集合里选出了相同的错误项。**
- 第 4、8 题问如何用本人的口吻回复反馈。问句与 D 缺乏有效重合词，建议意图也未命中。D 中的“评论”还会阻止发送给嵌入服务。
- 第 5、6 题有“通勤”“原始”等重合词。口语化推荐和本人习惯查询未触发建议意图，均漏召。
- 第 13 题“筛选最近三天的负面评论”中的“选”被当作建议意图，又与 D 共享“负面评论”，词项直接误带。该题没有发送嵌入请求。下一步应独立区分业务筛选与个人选择，并为个人习惯回查另设场景。应继续保护含视频和评论的文本，避免为提高命中率放松发送边界。

### 先前 66 题的回归结果

每格按“正例严格命中，负例误带”记录。第七轮原题与新增生活题均无正例错带。首次独立创作题另有正例错带，详见下文。

| 实现 | 第七轮原题 | 新增生活题 | 首次独立创作题 |
| --- | --- | --- | --- |
| 第七轮，0.90 | 1/7，0/9 | 5/12，10/18 | 6/8，10/12 |
| 第七轮，0.50 | 5/7，1/9 | 11/12，10/18 | 7/8，10/12 |
| 第八轮，生活题首测，0.50 双视图 | — | 11/12，1/18 | — |
| 第八轮，首次独立创作题首测，0.50 双视图 | 5/7，0/9 | 11/12，0/18 | 7/8，7/12 |
| 第八轮定版，仅词项或 0.90 单 / 双视图 | 1/7，0/9 | 5/12，0/18 | 7/8，0/12 |
| 第八轮定版，0.50 单 / 双视图 | 5/7，0/9 | 11/12，0/18 | 8/8，0/12 |

生活题首测第 16 题“耳机的降噪原理是什么？”带入了选购偏好。补充知识问句的判断后才消除。首次独立创作题的第 8 题既选中了正确的 A，也因为共用“视频”而多带 D。第七轮和该组首测版本均有这 1 条正例错带。首测的第 9、11、13、14、16、19、20 题共 7 条负例都在词项阶段误带，包括“不必照着我的习惯来”。由此调整拒用、限定依据、第三方、知识问答和通用词判断。定版 0.50 仍漏掉原题的登山、旅馆以及生活题的锻炼。

全量 88 题合并仅用于回归核对。第七轮 0.90 为 14/35 命中、4/35 正例错带、30/53 负例误带。第八轮 0.90 为 16/35、0/35、1/53，与仅词项一致。0.50 为 27/35、1/35、1/53。两种门槛下双视图都把 31 次请求减到 19 次，实际选择相同。**本次只观察到请求次数减少，未证明延迟下降或双视图提高准确率。** 这些样本量小，前三组已经参与开发，不据此推断生产表现。

## 选择与发送边界

1. [memory.for_chat](../echoagent-python/src/echoagent/memory.py#L636-L677) 先检查记忆总开关、共享开关、拒用、账号设置、版本与可见性，在用户所属快照中构建候选。结果引用继续携带版本和授权信息。
2. [memory_recall.declined](../echoagent-python/src/echoagent/memory_recall.py#L15-L29) 识别明确拒绝及“只基于某材料”等限定依据，匹配时连回答风格也停用。[select](../echoagent-python/src/echoagent/memory_recall.py#L140-L183) 对可识别的事实问题、文字转换和替他人选购等请求保留风格但抑制兴趣。一般建议要求主题重合，同时兼容短关键词、明确的开放灵感请求与已授权的命名主题或当前视频。仍使用规则判断，存在上述漏判与误判。
3. [memory_recall.for_chat](../echoagent-python/src/echoagent/memory_recall.py#L191-L250) 先保留直接匹配。页面、带上下文、敏感内容或缺少建议意图等场景跳过语义补充。启用双视图时，若已有具体匹配，或无法从去引文后的问句中删去请求套话生成不同且可发送的主题文本，也跳过请求。两种查询只与本人的至多 12 条合格偏好组成一次明文请求，不带用户或偏好 ID。
4. [memory_semantic._best 与 match](../echoagent-python/src/echoagent/memory_semantic.py#L50-L95) 校验返回模型、索引和向量。双视图各自都要达到门槛，有多个候选时还要各自领先次名至少 0.05，且第一名相同。最多补一条。请求限 8192 字节，超时 0.8 秒，异常或歧义时保留词项结果。
5. [Settings](../echoagent-python/src/echoagent/config.py#L60-L72) 和 [ledger.policy](../echoagent-python/src/echoagent/ledger.py#L61-L69) 保留旧配置的嵌入策略指纹。实验开关 `ECHO_MEMORY_EMBEDDING_VERIFY_TOPIC=1` 需要同时配置本机嵌入端口和模型，开启后指纹额外包含 `verify-topic-v1`。实际共享仍要求 `ECHO_MODEL_PREFERENCES=1`。端口只应交给受信的本机进程，详见[记忆说明](MEMORY.md)。无需为了运行服务安装 BGE。

## 数据与复现

[逐题报告](round8-recall.json) 中 `files`、`code`、`data` 记录模型目录六个文件、两份召回源文件及输入文件的 SHA256。`runs` 中 `min_cosine=null` 代表仅词项。各组 `lexical`、`selected`、`requests` 与 `data.expected` 按原题顺序一一对应。报告不含原始用户数据、聊天记录或向量。`baseline` 对应提交 `9b74692a38ef1c9c69aa55b1ee73189f4d935483`，`final` 为定版。`holdout_replay` 是用早期变更脚本重建的首测版本，`blind_first` 是首次独立创作题测试时保留的源码快照。中间版本没有单独提交，仓库中保留其哈希和逐题记录。

早期首测临时用本机 Accelerate 编码相同权重，随后使用 [PyTorch 本地服务](../echoagent-python/scripts/fixtures/bge_server.py#L14-L33) 复核。生活题首测重建的 30 题，以及首次独立创作题版本的全部 66 题，在 0.90 单视图、0.50 单视图、0.50 双视图三种配置下，选择和调用数逐项一致。报告中有嵌入的各项均采用 PyTorch 跑出的记录。定版与最后独立题只以 PyTorch 结果计分。

实测环境为 Intel macOS，推理环境 Python 3.11.3、PyTorch 2.2.2、Transformers 4.46.3、safetensors 0.8.0。使用[第七轮列出的同一固定版本](ROUND7-RECALL.md#复现方法)，权重大小 95,827,648 字节，SHA256 为 `354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026`。CPU 双线程、FP32、无检索前缀、取首个 token 并做 L2 归一化，输出 512 维向量。仅加载本地文件，不下载模型。

从 `echoagent-python/` 运行。第一终端的 `INFER_PYTHON` 指向独立推理环境解释器，`BGE_MODEL` 指向上述六个文件所在的本地目录。此服务只用于合成数据评测。

```sh
"$INFER_PYTHON" scripts/fixtures/bge_server.py --model-dir "$BGE_MODEL" --port 18478
```

待显示就绪后，在第二终端使用装有项目依赖的 Python。文件已存在时评测程序拒绝覆盖。可追加 `--group final_v8` 单测最后一组。

```sh
work=$(mktemp -d)
export PYTHONPATH="$PWD/src"
python scripts/evaluate_recall.py --output "$work/lexical.json"
python scripts/evaluate_recall.py --port 18478 --output "$work/single-090.json"
python scripts/evaluate_recall.py --port 18478 --verify-topic --output "$work/paired-090.json"
python scripts/evaluate_recall.py --port 18478 --minimum 0.50 --output "$work/single-050.json"
python scripts/evaluate_recall.py --port 18478 --minimum 0.50 --verify-topic --output "$work/paired-050.json"
git archive 9b74692a38ef1c9c69aa55b1ee73189f4d935483 src | tar -xf - -C "$work"
PYTHONPATH="$work/src" python scripts/evaluate_recall.py --port 18478 --output "$work/base-090.json"
PYTHONPATH="$work/src" python scripts/evaluate_recall.py --port 18478 --minimum 0.50 --output "$work/base-050.json"
```

复现后可在第一终端按 Ctrl+C 结束服务。[合成边界测试](../echoagent-python/tests/test_memory_recall_v8.py) 覆盖拒用和限定来源、事实与第三方请求、同词误带、双视图分歧、分差不足、畸形向量、策略指纹和最终引用。常规测试无需安装推理包或下载权重。
