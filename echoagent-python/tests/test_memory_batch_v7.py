"""Exercise bounded, explicit multi-turn saves through real run and memory APIs."""

import pytest
from test_learning_v7 import edit, entries, forget_session, submit
from test_memory_v5 import BASE, add
from test_memory_v5 import client as client
from test_native_tools import env as env

from echoagent.config import Settings
from echoagent.service import Service

SAVE_TWO = "请记住刚才这两条"
HOBBIES = ("我喜欢唱歌", "我喜欢露营")


def statements(client, *texts):
    last = None
    for text in texts:
        last = submit(client, text, last)
        assert last["status"] == "NEEDS_INPUT" and "记忆" in last["clarification"]
    return last


def decisions(client, result):
    path = BASE + "/runs/" + result["runId"] + "/memory-jobs"
    [job] = client.get(path).raise_for_status().json()
    assert job["state"] == "SUCCEEDED" and job["run_id"] == result["runId"]
    return job["decision_counts"]


@pytest.mark.parametrize(
    "texts,request_text,expected,counts",
    [
        (HOBBIES, SAVE_TWO, HOBBIES, {"ADD": 2}),
        (
            ("我叫小夏", "我的目标是学会滑雪", "我喜欢唱歌"),
            "保存前3条信息",
            ("我叫小夏", "我的目标是学会滑雪", "我喜欢唱歌"),
            {"ADD": 3},
        ),
        (
            ("我叫小夏", "我叫小雨", "我喜欢唱歌", "我喜欢唱歌"),
            "请记住前四句。",
            ("我叫小雨", "我喜欢唱歌"),
            {"ADD": 2, "STALE": 1, "NOOP_DUPLICATE": 1},
        ),
        (
            ("我叫小雨", *HOBBIES),
            "帮我保存上面我说的两条偏好",
            HOBBIES,
            {"ADD": 2},
        ),
    ],
)
def test_confirm_only_the_requested_adjacent_statements(client, texts, request_text, expected, counts):
    prompt = statements(client, *texts)
    assert not entries(client)
    result = submit(client, request_text, prompt)
    assert result["route"] == "DIRECT" and result["totalModelCalls"] == 0
    assert decisions(client, result) == counts
    assert [e["content"]["text"] for e in reversed(entries(client))] == list(expected)
    assert client.get(BASE + "/memory-settings").json()["sequence"] == len(expected)
    stale = client.post(
        BASE + "/runs",
        json=dict(message=request_text, sessionId=prompt["sessionId"], replyToRunId=prompt["runId"]),
    )
    assert stale.status_code == 409


def test_later_manual_conflict_prevents_every_write_and_every_new_origin(client):
    add(client, "我喜欢用中文回答", "PREFERENCE")
    before = entries(client)
    prompt = statements(client, "我喜欢唱歌", "我喜欢用英文回答")
    result = submit(client, SAVE_TWO, prompt)
    assert decisions(client, result) == {"CONFLICT": 1}
    assert entries(client) == before and client.get(BASE + "/memory-settings").json()["sequence"] == 1
    forget_session(client, result)
    assert entries(client) == before


def test_deleting_batch_source_preserves_an_entry_edited_in_the_manager(client):
    prompt = statements(client, *HOBBIES)
    saved = submit(client, SAVE_TWO, prompt)
    latest, _ = entries(client)
    edit(client, latest, "手工修改后的爱好")
    forget_session(client, saved)
    [item] = entries(client)
    assert item["id"] == latest["id"] and item["content"]["text"] == "手工修改后的爱好"
    assert client.get(BASE + "/runs/" + saved["runId"] + "/memory-jobs").status_code == 404


@pytest.mark.parametrize(
    "command",
    ["别记住刚才这两条", "取消", "请记住刚才这两条？", "记住前五条", "请记住上面三条", "记住刚才两条偏好"],
)
def test_never_save_a_subset_on_negation_insufficient_sources_or_wrong_kind(client, command):
    prompt = statements(client, "我叫小雨", "我喜欢唱歌")
    submit(client, command, prompt)
    assert not entries(client)


@pytest.mark.parametrize("mode", ["OFF", "READ_ONLY", "reopened", "reset", "page", "unlinked"])
def test_batch_cannot_cross_permission_or_page_changes(client, mode):
    prompt = statements(client, *HOBBIES)
    if mode in {"OFF", "READ_ONLY", "reopened"}:
        modes = ["OFF", "ON"] if mode == "reopened" else [mode]
        for i, value in enumerate(modes):
            client.patch(
                BASE + "/memory-settings", json=dict(mode=value, expectedVersion=i)
            ).raise_for_status()
    if mode == "reset":
        client.post(BASE + "/memories/reset", headers={"Idempotency-Key": "reset"}).raise_for_status()
    if mode == "unlinked":
        submit(client, SAVE_TWO, sessionId=prompt["sessionId"])
    else:
        submit(client, SAVE_TWO, prompt, **({"context": {"videoId": "1001"}} if mode == "page" else {}))
    assert not entries(client)


def test_batch_cannot_borrow_from_a_different_session_or_owner(client):
    first = statements(client, HOBBIES[0])
    second = statements(client, HOBBIES[1])
    assert first["sessionId"] != second["sessionId"]
    body = dict(message=SAVE_TWO, sessionId=second["sessionId"], replyToRunId=second["runId"])
    assert (
        client.post(BASE + "/runs", json=body, headers={"Authorization": "Bearer other"}).status_code == 404
    )
    submit(client, SAVE_TWO, second)
    assert not entries(client)


async def test_assistant_text_never_supplies_batch_facts(env):
    run, svc, p, calls = env
    first = await run(HOBBIES[0], "你喜欢画画。")
    sid = first["snapshot"]["sessionId"]
    await run(HOBBIES[1], "你喜欢滑雪。", sessionId=sid)
    result = await run(SAVE_TWO, sessionId=sid)
    assert len(calls) == 2 and result["snapshot"]["totalModelCalls"] == 0
    rows = (await svc.store.scan(p.owner, "memory")).values()
    assert {row["content"]["text"] for row in rows} == set(HOBBIES)


@pytest.mark.parametrize(
    "invalid",
    [
        "我喜欢读书，这件事不想保存",
        "我喜欢读书，切勿记录",
        "我喜欢读书，不要记住这条",
        "我喜欢“小说里的人物”",
        "你觉得我喜欢什么？",
        "我喜欢密码：演示样例",
        "我喜欢 ｐａｓｓｗｏｒｄ：演示样例",
    ],
)
async def test_invalid_source_blocks_entire_batch_even_when_ordinary_chat_succeeded(env, invalid):
    run, svc, p, _ = env
    first = await run(HOBBIES[0], "收到。")
    sid = first["snapshot"]["sessionId"]
    second = await run(invalid, "我知道了。", sessionId=sid)
    assert second["snapshot"]["status"] == "SUCCEEDED"
    result = await run(SAVE_TWO, sessionId=sid)
    assert not await svc.store.scan(p.owner, "memory")
    assert not await svc.store.scan(p.owner, "memory_origins")
    assert invalid not in str(result["events"])


@pytest.mark.parametrize("change", ["source", "reset"])
async def test_batch_rechecks_earliest_message_and_consent_inside_delivery(monkeypatch, change):
    svc = Service(Settings())
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")

        async def turn(message, parent=None):
            body = {"message": message}
            if parent:
                body.update(sessionId=parent["sessionId"], replyToRunId=parent["runId"])
            rid = (await svc.create(p, body, None))["runId"]
            await svc.inflight[rid]
            return await svc.record(p, rid)

        first = (await turn(HOBBIES[0]))["snapshot"]
        second = (await turn(HOBBIES[1], first))["snapshot"]
        original = svc.ledger.deliver

        async def intervene(*args):
            if change == "source":
                row = await svc.record(p, first["runId"])
                row["request"]["message"] = "我喜欢弹琴"
                await svc.store.put(p.owner, "runs", first["runId"], row)
            else:
                from echoagent.memory import settings

                conf = await settings(svc.store, p.owner)
                conf["eraseEpoch"] += 1
                await svc.store.put(p.owner, "prefs", "memory", conf)
            return await original(*args)

        monkeypatch.setattr(svc.ledger, "deliver", intervene)
        result = await turn(SAVE_TWO, second)
        assert result["snapshot"]["errorCode"] == "MEMORY_CONTEXT_CHANGED"
        assert not result["snapshot"]["answer"]
        assert [e["type"] for e in result["events"]].count("DONE") == 1
        for namespace in ("memory", "memory_jobs", "memory_origins"):
            assert not await svc.store.scan(p.owner, namespace)
    finally:
        await svc.close()
