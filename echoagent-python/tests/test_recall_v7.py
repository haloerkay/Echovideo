"""Test model-visible preference selection separately from memory management/search."""

import json
from dataclasses import replace

import pytest
from test_memory_v3 import add, fixture, run

from echoagent.chat_window import size
from echoagent.memory_recall import MAX_BYTES, select


def item(text, seq=1, kind="USER", key="self", *, mid=None):
    return {
        "id": mid or str(seq),
        "sequence": seq,
        "content": {"text": text, "kind": "PREFERENCE", "scope": {"type": kind, "key": key}},
    }


def submitted(messages):
    return next(
        (
            json.loads(message["content"].removeprefix("参考偏好数据："))
            for message in messages
            if message["content"].startswith("参考偏好数据：")
        ),
        [],
    )


async def test_related_user_preference_and_style_beat_unrelated_recent_entries():
    async with fixture(scoped=False) as (c, svc, requests, _, release):
        release.set()
        first = await add(c, "露营路线要有溪流")
        style = await add(c, "我喜欢用中文回答")
        for subject in ("自行车", "咖啡", "草莓", "火锅", "音乐"):
            await add(c, "我喜欢" + subject)
        path = await run(c, svc, "给我一些露营路线建议")
        assert submitted(requests[-1]) == ["露营路线要有溪流", "我喜欢用中文回答"]
        refs = (await c.get(path + "/memory")).raise_for_status().json()["items"]
        assert [r["id"] for r in refs] == [first, style]


@pytest.mark.parametrize("scoped", [True, False])
async def test_topic_and_page_scope_order_under_explicit_opt_in(scoped):
    async with fixture(scoped) as (c, svc, requests, _, release):
        release.set()
        topic = (await c.post("memory-topics", json={"name": "Python"})).json()["id"]
        other = (await c.post("memory-topics", json={"name": "脚本"})).json()["id"]
        await add(c, "按模块分段", "TOPIC", topic)
        await add(c, "Python 脚本相关但主题未点名", "TOPIC", other)
        await add(c, "面向初学者", "VIDEO", "1001")
        await add(c, "Python 脚本属于另一个作品", "VIDEO", "1002")
        await add(c, "Python 初学者先用实例")
        await add(c, "简洁回答")
        path = await run(c, svc, "给点脚本灵感 #python#", "1001")
        expected = ["按模块分段", "面向初学者"] if scoped else []
        expected += ["Python 初学者先用实例", "简洁回答"]
        assert submitted(requests[-1]) == expected
        used = (await c.get(path + "/memory")).raise_for_status().json()["items"]
        assert [r["content"]["text"] for r in used] == expected


@pytest.mark.parametrize("prompt", ["你好", "讲个笑话", "请不要使用记忆，给我些灵感", "聊聊今日天气"])
async def test_no_private_page_or_personal_preference_on_light_or_opted_out_request(prompt):
    async with fixture() as (c, svc, requests, _, release):
        release.set()
        await add(c, "使用中文回答")
        await add(c, "多用近景", "VIDEO", "1001")
        path = await run(c, svc, prompt, "1001")
        assert not submitted(requests[-1])
        assert not (await c.get(path + "/memory")).raise_for_status().json()["items"]


@pytest.mark.parametrize(
    "prompt",
    [
        "Python 练习",
        "帮我讲讲 #Python3#",
        "请解释这段文字“#Python#”",
        "这是代码：\x60#Python#\x60",
        "不要参考 #Python#，讲讲入门知识",
        "这是凭证 Bearer demo #Python#",
    ],
)
def test_marker_is_the_only_way_to_select_an_opted_in_topic(prompt):
    entries = [item("相关的 Python 练习", kind="TOPIC", key="one")]
    assert not select(prompt, None, [{"id": "one", "name": "Python"}], entries)


def test_unrelated_single_han_and_partial_english_do_not_match():
    choices = [item("我喜欢草莓"), item("Python3 适合入门", 2), item("我喜欢使用法语", 3)]
    assert not select("我喜欢草原，帮我介绍 Python", None, [], choices)
    assert select("python3 新手", None, [], choices) == [(2, choices[1])]


def test_sensitive_content_and_nonpreferences_are_never_sent():
    choices = [item("密\u200b钥是演示值"), item("Ｐａｓｓｗｏｒｄ 需要保护", 2), item("只读档案", 3)]
    choices[2]["content"]["kind"] = "PROFILE"
    assert not select("给我些灵感", None, [], choices)


def test_deduplicated_rank_is_deterministic_and_capped():
    choices = [item("python 使用实例", 1), item("ＰＹＴＨＯＮ  使用实例", 2)]
    choices.extend(item("Python 提示" + code, 3, mid=code) for code in "dcba")
    expected = ["2", "a", "b", "c"]
    for group in (choices, reversed(choices)):
        result = select("Python 使用实例", None, [], group)
        assert [entry["id"] for _, entry in result] == expected


def test_preference_json_budget_counts_escapes_and_skips_whole_items():
    # All entries are valid <=1024 UTF-8 bytes. The escaped backslashes double.
    choices = [item("草原" + str(i) + "\\" * 900, i) for i in range(1, 4)] + [item("短句", 0)]
    result = select("草原", None, [], choices)
    assert [entry["id"] for _, entry in result] == ["3", "2", "0"]
    assert size([entry["content"]["text"] for _, entry in result]) <= MAX_BYTES


@pytest.mark.parametrize(
    "text", ["以后回答详细一点", "以后先举例再解释", "我偏好先讲原理", "我喜欢用中文回答", "请用短句回答"]
)
def test_supported_response_style_does_not_require_keyword_overlap(text):
    style = item(text)
    picks = select("小鸭为什么会游泳", None, [], [style, item("摄影时先举例再解释", 2)])
    assert picks == [(2, style)]


async def test_paused_or_not_shared_always_wins_over_exact_topic():
    async with fixture() as (c, svc, requests, _, release):
        release.set()
        topic = (await c.post("memory-topics", json={"name": "摄影"})).json()["id"]
        await add(c, "常用长焦", "TOPIC", topic)
        await add(c, "更多远景", "VIDEO", "1001")
        await add(c, "请用短句回答")
        for version, (mode, share) in enumerate([("READ_ONLY", True), ("OFF", True), ("ON", False)]):
            change = await c.patch("memory-settings", json={"mode": mode, "expectedVersion": version})
            change.raise_for_status()
            svc.settings = svc.ledger.settings = replace(svc.settings, share_preferences=share)
            path = await run(c, svc, "给点创意 #摄影#", "1001")
            assert (await c.get(path)).json()["status"] == "SUCCEEDED"
            expected = ["常用长焦", "更多远景", "请用短句回答"] if mode == "READ_ONLY" else []
            assert submitted(requests[-1]) == expected
            refs = (await c.get(path + "/memory")).raise_for_status().json()["items"]
            assert [entry["content"]["text"] for entry in refs] == expected
