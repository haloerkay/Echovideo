"""Source boundaries, selection stability and optional query verification."""

import json
from dataclasses import replace

import pytest
from test_memory_semantic_v7 import MODEL, STYLE, options, reply
from test_memory_v3 import add, fixture, run
from test_recall_v7 import item, submitted

from echoagent import memory_recall, memory_semantic
from echoagent.config import Settings
from echoagent.ledger import fingerprint, policy

ALBUM = "唱片收藏倾向现场录音"
BOOK = "小说喜欢推理题材"
QUESTION = "给我推荐一张适合我的爵士专辑"


@pytest.mark.parametrize(
    "prompt",
    [
        "为什么唱片是圆的？",
        "唱片是怎么制作的",
        "什么叫唱片收藏",
        "唱片的压制原理是什么？",
        "唱片机的传动机制是什么？",
        "一张唱片通常包含多少曲目？",
        "唱片大约诞生于哪年？",
        "唱片的英语怎么说",
        "请把唱片这个词翻译成英文",
        "唱片是谁发明的？",
        "替我同事挑几张唱片",
        "给表妹买唱片有什么建议",
    ],
)
async def test_no_personal_interest_or_embedding_for_unrelated_request(monkeypatch, prompt):
    async def stop(*_):
        pytest.fail("unrelated request was embedded")

    monkeypatch.setattr(memory_semantic, "_request", stop)
    choices = [item(ALBUM), item(STYLE, 2)]
    assert await memory_recall.for_chat(prompt, None, [], choices, options(8012)) == [(2, choices[-1])]


@pytest.mark.parametrize(
    "prompt",
    [
        "请按通用标准选一张唱片",
        "这轮不结合我以前的偏好，唱片怎么挑",
        "不要个性化推荐，给我些唱片建议",
        "唱片怎么选？别按我的喜好来",
    ],
)
async def test_generic_answer_bypasses_all_preferences_including_style(monkeypatch, prompt):
    async def stop(*_):
        pytest.fail("declined prompt was embedded")

    monkeypatch.setattr(memory_semantic, "_request", stop)
    assert memory_recall.declined(prompt)
    assert not await memory_recall.for_chat(prompt, None, [], [item(ALBUM), item(STYLE, 2)], options(8012))


def test_generic_words_do_not_count_as_subject_overlap():
    assert not memory_recall.select("优先推荐耐用的相机", None, [], [item("音乐优先推荐摇滚")])
    assert memory_recall.select("给我推荐唱片", None, [], [item(ALBUM)])


def verified():
    return replace(options(8012), memory_embedding_verify_topic=True, memory_embedding_min_cosine=0.6)


@pytest.mark.parametrize(
    ("vectors", "hit"),
    [
        ([[1, 0], [1, 0], [1, 0], [0, 1]], True),
        ([[1, 0], [0, 1], [1, 0], [0, 1]], False),
        ([[1, 0], [0.5, 0.866], [1, 0], [-1, 0]], False),
        ([[1, 0], [0.71, 0.7], [1, 0], [0, 1]], False),
        ([[1, 0], [1, 0], [1, 0]], False),
        ([[1, 0], [0, 0], [1, 0], [0, 1]], False),
    ],
)
async def test_verify_both_views_require_same_unambiguous_winner(monkeypatch, vectors, hit):
    calls = []

    async def respond(port, body):
        calls.append(json.loads(body)["input"])
        return reply(vectors)

    monkeypatch.setattr(memory_semantic, "_request", respond)
    choices = [item(ALBUM, 2), item(BOOK), item("不应使用的题材", 3, "VIDEO", "1001")]
    actual = await memory_recall.for_chat(QUESTION, None, [], choices, verified())
    assert actual == ([(2, choices[0])] if hit else [])
    assert len(calls) == 1
    query, short, *values = calls[0]
    assert query == QUESTION and short != query and "爵士专辑" in short
    assert values == [ALBUM, BOOK]


async def test_verify_skips_unqualified_prompts_and_existing_subject(monkeypatch):
    async def stop(*_):
        pytest.fail("already answered or lacks personal request")

    monkeypatch.setattr(memory_semantic, "_request", stop)
    choices = [item(ALBUM, 2), item(BOOK)]
    assert not await memory_recall.for_chat("爵士音乐流派发展史", None, [], choices, verified())
    assert await memory_recall.for_chat("帮我挑一张唱片", None, [], choices, verified()) == [(2, choices[0])]
    assert not await memory_recall.for_chat(QUESTION, None, [], choices, verified(), contextual=True)


async def test_verified_selection_keeps_owner_reference_and_no_second_user(monkeypatch):
    async def respond(port, body):
        assert json.loads(body)["input"][2:] == [ALBUM]
        return reply([[1, 0], [1, 0], [1, 0]])

    monkeypatch.setattr(memory_semantic, "_request", respond)
    async with fixture() as (client, service, requests, _, ready):
        ready.set()
        service.settings = service.ledger.settings = replace(
            service.settings,
            memory_embedding_port=8012,
            memory_embedding_model=MODEL,
            memory_embedding_verify_topic=True,
        )
        key = await add(client, ALBUM)
        path = await run(client, service, QUESTION)
        assert submitted(requests[-1]) == [ALBUM]
        refs = (await client.get(path + "/memory")).raise_for_status().json()["items"]
        assert [row["id"] for row in refs] == [key]


def test_policy_records_only_the_enabled_variant(monkeypatch):
    old = options(8012)

    def embed(cfg):
        return policy(cfg, None, None, None)["business"]["preferenceEmbedding"]

    assert embed(old) == fingerprint([8012, MODEL, 0.9])
    assert embed(replace(old, memory_embedding_verify_topic=True)) != embed(old)
    monkeypatch.setenv("ECHO_MEMORY_EMBEDDING_VERIFY_TOPIC", "1")
    with pytest.raises(ValueError):
        Settings.env()
    monkeypatch.setenv("ECHO_MEMORY_EMBEDDING_MODEL", MODEL)
    monkeypatch.setenv("ECHO_MEMORY_EMBEDDING_PORT", "8012")
    assert Settings.env().memory_embedding_verify_topic
    assert Settings.env().memory_embedding_min_cosine == 0.9


async def test_quoted_or_collapsed_topic_cannot_be_sent(monkeypatch):
    async def forbidden(*_):
        pytest.fail("No independent eligible topic")

    monkeypatch.setattr(memory_semantic, "_request", forbidden)
    choices = [item(ALBUM), item(BOOK, 2)]
    for text in ("挑桌垫？", "怎么推荐‘爵士专辑’", "推推荐荐", "请推荐我推荐的"):
        assert not await memory_recall.for_chat(text, None, [], choices, verified())


@pytest.mark.parametrize(
    "prompt",
    [
        "只参照这份手册，为我挑选合适的字幕字号",
        "仅基于公开资料，给我推荐一个拍摄地点",
        "不必考虑我以往习惯，设计视频的字幕",
        "字幕怎么配？不想按自己的口味来",
        "这次只按当前这条消息做建议",
    ],
)
async def test_exclusive_instructions_stop_every_scope(monkeypatch, prompt):
    async def stop(*_):
        pytest.fail("personalization not requested")

    monkeypatch.setattr(memory_semantic, "_request", stop)
    choices = [item(STYLE), item("字幕靠左", 2), item("上下分栏", 3, "VIDEO", "1001")]
    assert memory_recall.declined(prompt)
    assert not memory_recall.select(prompt, "1001", [], choices)
    assert not await memory_recall.for_chat(prompt, None, [], choices, verified())


@pytest.mark.parametrize(
    "prompt",
    [
        "给我讲讲配音的演变历史",
        "配音演员在行业里具体起什么作用？",
        "如果更换配音，平台会提示吗？",
        "配音与旁白有什么不同？",
        "配音作品最早在哪一年出现？",
        "能不能帮我查一下别的博主怎么配音？",
        "给我推荐一套供单位使用的配音方案",
        "这个行业的配音习惯是怎样的？",
        "帮我分析公司客户对配音的偏好",
    ],
)
async def test_ownership_and_knowledge_override_shared_words(monkeypatch, prompt):
    async def stop(*_):
        pytest.fail("unrelated request was embedded")

    monkeypatch.setattr(memory_semantic, "_request", stop)
    choices = [item("配音时爱用慢语速"), item(STYLE, 2)]
    assert await memory_recall.for_chat(prompt, None, [], choices, options(8012)) == [(2, choices[-1])]


@pytest.mark.parametrize(
    ("prompt", "wanted"),
    [
        ("给我推荐拍街景视频用的设备", ["street"]),
        ("给我挑几套视频字幕模板", ["captions"]),
        ("哪天上传我的短片比较好？", ["schedule"]),
        ("帮我选择一个适合的视频发布时间", ["schedule"]),
        ("根据我的习惯帮我搭配字幕", ["captions"]),
        ("仅按我的偏好挑街景取景点", ["street"]),
        ("这次我想写点新作品，有什么建议", []),
    ],
)
def test_need_more_than_shared_medium_or_boilerplate(prompt, wanted):
    choices = [
        item("街景喜欢逆光", mid="street"),
        item("字幕希望更大", mid="captions"),
        item("我常在周日发布视频", mid="schedule"),
    ]
    assert [row["id"] for _, row in memory_recall.select(prompt, None, [], choices)] == wanted


def test_intent_gate_distinguishes_catalog_lookup_and_explicit_personal_advice():
    entries = [item("配音喜欢有节奏的短句")]
    for text in ["只按照我的偏好给我推荐配音方案", "帮我定一份配音计划", "配音"]:
        assert memory_recall.select(text, None, [], entries) == [(2, entries[0])]
    for text in ["配音教程", "帮我查查配音行业趋势", "替我对象挑选配音老师", "仅按附件给我配音建议"]:
        assert not memory_recall.select(text, None, [], entries)
