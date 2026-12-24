"""Run memory learning through the public API and verify actual versions, sources and receipts."""

from uuid import uuid4

import pytest
from test_memory_v5 import BASE, add, ask
from test_memory_v5 import client as client
from test_native_tools import env as env

from echoagent.config import Settings
from echoagent.service import Service


def entries(c):
    return c.get(BASE + "/memories").raise_for_status().json()["items"]


def choice(usage):
    return usage["jobs"][0]["decision_counts"]


def submit(c, message, parent=None, **kwargs):
    if parent:
        kwargs.update(sessionId=parent["sessionId"], replyToRunId=parent["runId"])
    path = c.post(BASE + "/runs", json=dict(message=message, **kwargs)).raise_for_status().headers["location"]
    assert c.get(path + "/events").text.count("event:DONE") == 1
    return c.get(path).raise_for_status().json()


def forget_session(c, run):
    c.delete(BASE + "/sessions/" + run["sessionId"]).raise_for_status()


def edit(c, item, text):
    body = dict(expectedVersion=item["version"], content={**item["content"], "text": text})
    return (
        c.patch(BASE + "/memories/" + item["id"], json=body, headers={"Idempotency-Key": str(uuid4())})
        .raise_for_status()
        .json()
    )


@pytest.mark.parametrize(
    "before,after",
    [
        ("记一下，我在天津大学", "请记住，我现在转到南开大学了"),
        ("请记住我叫小林", "记下我的名字是小白"),
        ("请记住，以后回答简短一点。", "请记住，以后回答详细一点。"),
        ("请记住我的偏好：先举例", "存入记忆：我偏好先讲原理"),
        ("记住我喜欢用中文回答", "保存到记忆：我希望你用英文回答"),
    ],
)
def test_explicit_revision_keeps_id_and_invalidates_old_reference(client, before, after):
    first, usage = ask(client, before)
    assert choice(usage) == {"ADD": 1}
    [old] = entries(client)
    overview, _ = ask(client, "查看我的记忆")
    current, usage = ask(client, after, first["sessionId"])
    assert current["totalModelCalls"] == 0 and choice(usage) == {"SUPERSEDE_AUTO": 1}
    [new] = entries(client)
    assert new["id"] == old["id"] and new["version"] == new["sequence"] == 2
    assert new["content"]["text"] in after
    old_ref = client.get(BASE + "/runs/" + overview["runId"] + "/memory").json()["items"][0]
    assert old_ref["version"] == 1 and not old_ref["available"] and "content" not in old_ref
    assert choice(ask(client, after)[1]) == {"NOOP_DUPLICATE": 1}
    assert entries(client) == [new]


def test_distinct_facts_are_not_merged(client):
    for prompt in (
        "记住我来自天津大学",
        "记住我的目标是学好后端",
        "记住我喜欢草莓",
        "记住我喜欢唱歌",
        "记住我喜欢用中文回答",
        "记住我偏好简短回答",
    ):
        assert choice(ask(client, prompt)[1]) == {"ADD": 1}
    assert len(entries(client)) == 6


@pytest.mark.parametrize("manual", [True, False])
def test_manual_content_is_never_replaced_by_learning_or_deleted_with_source(client, manual):
    if manual:
        add(client, "我喜欢用中文回答", "PREFERENCE")
    else:
        first, _ = ask(client, "请记住我喜欢用中文回答")
        edit(client, entries(client)[0], "我喜欢用中文回答")
        forget_session(client, first)
    before = entries(client)
    assert len(before) == 1
    conflict, usage = ask(client, "请记住我喜欢用英文回答")
    assert choice(usage) == {"CONFLICT": 1}
    forget_session(client, conflict)
    assert entries(client) == before


def test_deleting_old_source_keeps_correction_but_deleting_current_source_erases_it(client):
    original, _ = ask(client, "记住我来自天津大学")
    new, _ = ask(client, "请记住我现在转到南开大学了")
    add(client, "手工内容")
    forget_session(client, original)
    assert len(entries(client)) == 2
    forget_session(client, new)
    assert [e["content"]["text"] for e in entries(client)] == ["手工内容"]


@pytest.mark.parametrize("confirm", ["存", "是的", "好", "确认", "请记住这一点"])
def test_two_user_turns_are_required_for_short_confirmation(client, confirm):
    source = submit(client, "我来自天津大学")
    assert source["status"] == "NEEDS_INPUT" and "记忆" in source["clarification"]
    assert entries(client) == []
    result = submit(client, confirm, source)
    assert result["status"] == "SUCCEEDED" and result["totalModelCalls"] == 0
    [saved] = entries(client)
    assert saved["content"]["text"] == "我来自天津大学"
    stale = client.post(
        BASE + "/runs",
        json=dict(message=confirm, sessionId=source["sessionId"], replyToRunId=source["runId"]),
    )
    assert stale.status_code == 409


def test_pending_kind_uses_only_explicit_reply(client):
    prompt = submit(client, "请记住我的偏好")
    assert prompt["status"] == "NEEDS_INPUT" and not entries(client)
    other = submit(client, "先举例")
    assert not entries(client)
    reply = submit(client, "先举例", prompt)
    assert reply["status"] == "SUCCEEDED" and reply["sessionId"] != other["sessionId"]
    [item] = entries(client)
    assert item["content"]["text"] == "先举例" and item["content"]["kind"] == "PREFERENCE"


@pytest.mark.parametrize("change", ["reset", "off", "new", "no", "page"])
def test_confirmation_cannot_cross_consent_snapshot_or_page(client, change):
    prompt = submit(client, "我来自天津大学")
    assert prompt["status"] == "NEEDS_INPUT"
    if change == "reset":
        client.post(BASE + "/memories/reset", headers={"Idempotency-Key": "erase"}).raise_for_status()
    if change == "off":
        for i, mode in enumerate(("OFF", "ON")):
            client.patch(
                BASE + "/memory-settings", json=dict(mode=mode, expectedVersion=i)
            ).raise_for_status()
    if change == "new":
        add(client, "另一条记忆")
    opts = {"context": {"videoId": "1001"}} if change == "page" else {}
    submit(client, "别记住" if change == "no" else "确认", prompt, **opts)
    assert "天津大学" not in str(entries(client))


@pytest.mark.parametrize(
    "message",
    [
        "是的",
        "存",
        "记住我来自天津大学吗？",
        "不要记住我来自天津大学",
        "请记住我的偏好：用中文，然后帮我发布评论",
        "请记住我的偏好：ｐａｓｓｗｏｒｄ：测试",
        "记住我喜欢 Bearer local-only",
        "记住我的偏好：先举例，不要记住这条",
        "更新我的学校",
        "请忘记我的偏好是短句",
    ],
)
def test_no_writes_from_questions_negations_commands_or_secrets(client, message):
    submit(client, message)
    assert not entries(client)


async def test_assistant_question_does_not_supply_fact(env):
    run, svc, p, seen = env
    first = await run("我来自天津大学", "要记住你来自南开大学吗？")
    await run("是的", sessionId=first["snapshot"]["sessionId"])
    data = await svc.store.scan(p.owner, "memory")
    assert "南开大学" not in str(data)
    assert len(seen) == 1


async def test_auto_cannot_override_explicit_and_manual_always_wins(env, monkeypatch):
    monkeypatch.setenv("ECHO_MEMORY_AUTO_EXTRACT", "1")
    run, svc, p, _ = env
    earlier = await run("我喜欢用中文回答", "好的。")
    explicit = await run("请记住我喜欢用英文回答")
    new = await run("我喜欢用中文回答", "好的。")
    assert [
        j["decision_counts"]
        for r in (earlier, explicit, new)
        if (j := await svc.store.get(p.owner, "memory_jobs", r["snapshot"]["runId"]))
    ] == [{"ADD": 1}, {"SUPERSEDE_AUTO": 1}, {"CONFLICT": 1}]
    [item] = (await svc.store.scan(p.owner, "memory")).values()
    assert item["version"] == 2 and "英文" in item["content"]["text"]


def test_compound_request_only_saves_after_authorized_metric_succeeds(client):
    client.headers["Authorization"] = "Bearer demo-alice"
    result, usage = ask(client, "请记住我来自天津大学，顺便查询视频1001昨天的弹幕数")
    assert result["task"]["specification"]["type"] == "video.metric"
    assert choice(usage) == {"ADD": 1}
    assert entries(client)[0]["content"]["text"] == "我来自天津大学"
    denied = submit(client, "请记住我叫小王，顺便查询视频1002昨天的弹幕数")
    assert denied["errorCode"] == "FORBIDDEN" and len(entries(client)) == 1


async def test_late_correction_cannot_overwrite_recent_reaffirmation():
    svc = Service(Settings())
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")

        async def admit(text):
            row, _ = await svc.ledger.admit(p, {"message": text}, None, lambda: svc.registry.select(None))
            return row["snapshot"]["runId"]

        home = "记住我喜欢用中文回答"
        await svc.work(p, await admit(home))
        late = await admit("记住我喜欢用英文回答")
        await svc.work(p, await admit(home))
        await svc.work(p, late)
        [item] = (await svc.store.scan(p.owner, "memory")).values()
        assert item["content"]["text"] == "我喜欢用中文回答" and item["version"] == 1
    finally:
        await svc.close()


async def test_unrelated_manual_edit_does_not_drop_personal_declaration(monkeypatch):
    from test_memory_races_v7 import agent, change
    from test_memory_v3 import add as create_preference
    from test_memory_v3 import run

    async with agent([], Settings()) as (c, svc):
        mid = await create_preference(c, "我喜欢用中文回答")
        deliver = svc.ledger.deliver

        async def edit_first(*args):
            await change(c, mid, "update")
            return await deliver(*args)

        monkeypatch.setattr(svc.ledger, "deliver", edit_first)
        path = await run(c, svc, "请记住我来自天津大学")
        assert (await c.get(path)).json()["status"] == "SUCCEEDED"
        assert len((await c.get("memories")).json()["items"]) == 2


def test_memory_prompt_does_not_intercept_new_business_or_accept_without_reply(client):
    source = submit(client, "我来自天津大学")
    assert source["status"] == "NEEDS_INPUT"
    result = submit(client, "确认", sessionId=source["sessionId"])
    assert not entries(client)
    prompt = submit(client, "请记住我的偏好")
    fresh = submit(client, "查询视频1001昨天的弹幕数", sessionId=prompt["sessionId"])
    assert fresh["task"]["specification"]["type"] == "video.metric"
    assert result["runId"] != fresh["runId"] and not entries(client)


async def test_two_turn_save_uses_user_text_not_prompt(env):
    run, svc, p, seen = env
    first = await run("我是天津大学的", "需要我记住吗？")
    second = await run("是的", sessionId=first["snapshot"]["sessionId"])
    assert second["snapshot"]["totalModelCalls"] == 0 and len(seen) == 1
    [item] = (await svc.store.scan(p.owner, "memory")).values()
    assert item["content"]["text"] == "我是天津大学的"


async def test_unrequested_or_one_off_auto_fact_cannot_become_a_global_style(env, monkeypatch):
    monkeypatch.setenv("ECHO_MEMORY_AUTO_EXTRACT", "1")
    run, svc, p, _ = env
    for message in ("我喜欢中文", "我喜欢表格", "这次请用英文回答", "我喜欢详细介绍摄影"):
        await run(message, "好的。")
    assert not await svc.store.scan(p.owner, "memory")


def test_pending_preference_preserves_cancel(client):
    prompt = submit(client, "记住我的偏好")
    result = submit(client, "取消", prompt)
    assert "取消" in result["answer"]["text"] and not entries(client)


@pytest.mark.parametrize(
    "phrase",
    [
        "我叫小明，也帮我发布这条评论",
        "我来自天津大学，帮我查弹幕数",
        "我喜欢用中文回答，然后查天气",
        "我的偏好：先举例；别记",
    ],
)
def test_complex_save_cannot_partially_apply(client, phrase):
    result = submit(client, "请记住" + phrase)
    assert not entries(client) and result["totalModelCalls"] == 0


async def test_auto_source_does_not_reappear_as_plain_chat_after_removal(env, monkeypatch):
    monkeypatch.setenv("ECHO_MEMORY_AUTO_EXTRACT", "1")
    run, svc, p, seen = env
    source = await run("我喜欢用英文回答", "收到英文偏好。")
    sid = source["snapshot"]["sessionId"]
    [mid] = await svc.store.scan(p.owner, "memory")
    async with svc.store.transaction() as tx:
        await tx.delete(p.owner, "memory", mid)
        conf = await tx.get(p.owner, "prefs", "memory")
        conf.update(sequence=conf["sequence"] + 1, eraseEpoch=conf["eraseEpoch"] + 1)
        await tx.put(p.owner, "prefs", "memory", conf)
    await run("继续写", "新的故事。", sessionId=sid)
    assert "英文" not in str(seen[-1]["messages"])


def test_independent_multi_request_with_invalid_day_has_no_save_job(client):
    result = submit(client, "请记住我喜欢用中文回答，顺便查询视频1001在2025-02-30的弹幕数")
    assert result["status"] == "NEEDS_INPUT" and not entries(client)
    assert not client.get(BASE + "/runs/" + result["runId"] + "/memory-jobs").json()
