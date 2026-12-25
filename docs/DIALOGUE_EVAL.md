# 会话、澄清与记忆的双版本对照

比较仓库内 Java Agent 和 Python Agent 的实际 HTTP 行为。所有输入均为演示数据，使用 `demo-alice` 及独立的 `demo-bob`。不设置真实模型或网站凭据，不调用草稿确认、发布或线上写入接口。

每类结果和未验证范围见[第七轮实测](ROUND7-INTEGRATION.md)。

## 为什么分两次测

- [Java 普通演示](../EchoVideo/agent/src/main/java/com/tianmu/agent/demo/DemoAdapters.java#L94-L115)只为当前账号提供一个视频，日指标固定为 128。模型会按脚本选择工具，部分自然语言请求落入[通用澄清分支](../EchoVideo/agent/src/main/java/com/tianmu/agent/demo/DemoAdapters.java#L148-L160)。[内存仓库](../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/storage/MemoryRunRepository.java#L56-L76)对某些补答会直接返回 `STORAGE_REQUIRED`。个人记忆接口也依赖[配置开关](../EchoVideo/agent/src/main/java/com/tianmu/agent/api/PersonalMemoryController.java#L21-L22)。
- [持久化演示](../echoagent-python/scripts/compare_persistent.py)使用 Java `demo,persistent`、临时 MySQL 与文件对象存储，Python 使用临时文件 SQLite。Java 从[测试表](../EchoVideo/agent/src/main/java/com/tianmu/agent/adapters/business/DemoMysqlBusinessQueryAdapter.java#L42-L59)读指标，脚本只为视频 1001 的上海昨日与前日各写入 128 条这一统计值。两端均启用记忆管理，用同一组问句观察身份、澄清和记忆引用。两端的自动学习默认值可以不同。

## 复验命令

在仓库根目录开始。需要已安装依赖的 Python 虚拟环境、JDK 17 和仓库内构建的 Java Agent JAR。持久化测试还需要 MySQL 8.4 发布包中的服务端和客户端。不要把实验指向已有服务或已有数据库。

第一组先在单独的终端启动全新 Java 演示实例。以项目实际构建的 JAR 路径为准。

```sh
java -jar EchoVideo/agent/target/operations-agent-0.7.0-SNAPSHOT.jar \
  --server.address=127.0.0.1 --server.port=18121 --spring.profiles.active=demo
```

另开终端进入 `echoagent-python/`，激活项目虚拟环境后运行。普通演示的地址限定在本机回环。要复验缺少画面时先确认的策略，重启 Java 演示实例后在第一条命令末尾增加 `--require-visual`。

```sh
python scripts/compare_demo.py --demo-port 18121 --extended --dialogues
python -m pytest -q tests/test_dialogue_eval_v7.py
```

第二组由脚本独立启动、关闭并回收临时环境。下面的 `JAVA_HOME`、`MYSQL_HOME` 指向本机解压目录，不传数据库地址。

```sh
python scripts/compare_persistent.py \
  --java-home "$JAVA_HOME" --mysql-home "$MYSQL_HOME" \
  --jar ../EchoVideo/agent/target/operations-agent-0.7.0-SNAPSHOT.jar
```

## 读数口径

[原有 20 个样例](../echoagent-python/scripts/compare_demo.py#L27-L59)仍由 `--extended` 开启。新增的 [18 个对话步骤](../echoagent-python/scripts/compare_demo.py#L152-L171)独立统计，部分步骤必须依赖前一轮成功受理。每个实现只使用自己返回的运行和会话编号，互不传递历史、候选结果或临时状态。

| 步骤 | 检查目的 |
| --- | --- |
| 1–6 | 昨日查数、复述证据、追问前日、切换到能力问答、切换后再次追问、空会话追问。另以其他账号访问首轮，检查隔离 |
| 7–10 | 缺视频时补编号，带页面但意图不明确时补需求。补答使用原 `replyToRunId`。受理后同键重投必须复用运行，换键重复补答应被拒绝 |
| 11–16 | 按标题查数、排除发送、排除报告、要求略过画面又追问视觉细节、查数与草稿并存、混合未授权账号 |
| 17–18 | 查询个人记忆总览及偏好。普通演示的记忆接口若返回 404，应结合配置差异解释 |

[对照逻辑](../echoagent-python/scripts/compare_demo.py#L186-L269)验证每次受理后事件序号连续、唯一的 `DONE` 与快照状态一致、会话及轮次正确。控制台每行按 Java、Python 排列。

- `paired` 表示双方均受理并取得终态的步骤。服务拒绝或前序未产生所需澄清的步骤单列，不计为成功匹配。
- `terminal` 比较状态、错误码与停止原因。相同的澄清或失败也可能计为终态一致。
- `task` 只在至少一方有任务类型时比较类型。两端都没有类型的记录不增加分数。
- `daily evidence` 只在至少一方返回日弹幕数证据时比较，读取该轮所有引用，逐项核对视频、日期、指标、值、时区和完整性。两端都返回 128 仍可能选错日期。

持久化组还用[独立的三条合成记忆](../echoagent-python/scripts/compare_persistent.py#L20-L54)校验手动保存和同键回放，另一个账号的列表应为空。总览、偏好、目标三个问题应分别给出 3、2、1 条实际引用，原文与引用 ID 在本端逐项核对。跨实现不比较随机 ID，也不把语句措辞或条目顺序视为硬性条件。这组手动写入检查不评估自动抽取质量。

双端结果用于定位差异。状态一致不代表答案正确，状态不同也不能推断哪一端更好。这里没有真实模型推理、长聊天质量评分、真实账号或中间件压测。[本地脚本回归](../echoagent-python/tests/test_dialogue_eval_v7.py)只复核 Python 和统计规则，不能替代双版本运行。
