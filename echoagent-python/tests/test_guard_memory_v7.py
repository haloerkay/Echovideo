"""Counterexamples at memory opt-out, source confirmation, delivery and history reads."""

import pytest
from test_learning_v7 import entries, submit
from test_memory_batch_v7 import decisions
from test_memory_queue_v7 import pause
from test_memory_races_v7 import agent
from test_memory_v3 import add, fixture, run
from test_memory_v5 import BASE
from test_memory_v5 import client as client
from test_recall_v7 import item, submitted

from echoagent import memory_queue, memory_recall, memory_semantic
from echoagent.config import Settings
from echoagent.contracts import AgentError


@pytest.mark.parametrize(
    "prompt",
    [
        "本轮不使用我的记忆",
        "我拒绝使用记忆",
        "请在不参考个人偏好的前提下",
        "不要使用‘记忆’",
        "已有的偏好这轮不读取",
        "不 使用我的记 忆",
        "不要用以前的对话",
        "我不同意引用历史偏好",
    ],
)
async def test_refusal_stops_reference_and_semantic_input(monkeypatch, prompt):
    async def forbidden(*args):
        pytest.fail("refusal reached the embedding service")

    monkeypatch.setattr(memory_semantic, "match", forbidden)
    query = prompt + "，给我一些露营建议"
    settings = Settings(share_preferences=True, memory_embedding_port=8100, memory_embedding_model="local")
    candidates = [item("露营路线要有溪流"), item("我喜欢手冲咖啡", seq=2)]
    assert not await memory_recall.for_chat(query, None, [], candidates, settings)
    async with fixture(scoped=False) as (c, svc, requests, _, release):
        release.set()
        await add(c, "露营路线要有溪流")
        await add(c, "我喜欢用英文回答")
        path = await run(c, svc, query)
        assert len(requests) == 1 and not submitted(requests[0])
        assert not (await c.get(path + "/memory")).raise_for_status().json()["items"]


@pytest.mark.parametrize(
    "reply",
    [
        "取消",
        "取消保存",
        "不要了",
        "不用了，谢谢",
        "我不同意保存这条信息",
        "先别记了",
        "这次不保存",
        "暂时不要记住了",
        "请取消保存。",
        "算了吧，谢谢。",
        "请不再保存",
        "先不要了",
    ],
)
def test_pending_kind_never_saves_cancellation_as_content(client, reply):
    prompt = submit(client, "请记住我的偏好")
    result = submit(client, reply, prompt)
    assert result["status"] == "SUCCEEDED" and not entries(client)
    assert not client.get(BASE + "/runs/" + result["runId"] + "/memory-jobs").json()


@pytest.mark.parametrize(
    "text",
    [
        "我来自南开大学，暂时不保存",
        "我喜欢草莓，但我不同意保存",
        "我喜欢草莓，不过取消保存",
        "我叫小雨；我的目标是学会游泳；不要记住",
        "我叫小雨；我叫小林",
        "我喜欢用英文回答；我喜欢用中文回答",
        "我喜欢草莓；我的目标是学会游泳；帮我查弹幕数",
        "我喜欢苹果；我喜欢密码：合成测试",
        "我喜欢草莓；；我喜欢游泳",
        "；".join(f"我喜欢活动{i}" for i in range(9)),
    ],
)
def test_invalid_or_revoked_multi_declaration_has_no_partial_write(client, text):
    submit(client, "请记住" + text)
    assert not entries(client)


def test_one_message_can_save_several_complete_declarations(client):
    result = submit(client, "记一下，我来自天津大学；我的目标是学好后端；我的偏好：先举例")
    assert decisions(client, result) == {"ADD": 3}
    assert [(i["content"]["kind"], i["content"]["text"]) for i in reversed(entries(client))] == [
        ("PROFILE", "我来自天津大学"),
        ("GOAL", "我的目标是学好后端"),
        ("PREFERENCE", "先举例"),
    ]
    overview = submit(client, "关于我你知道什么？")
    assert "学好后端" in overview["answer"]["text"]


@pytest.mark.parametrize("mode", ["reset", "off", "reopen", "auto"])
async def test_delivery_rechecks_queue_eligibility_in_the_same_transaction(monkeypatch, mode):
    monkeypatch.setenv("ECHO_MEMORY_ENABLED", "1")
    monkeypatch.setenv("ECHO_MEMORY_AUTO_EXTRACT", "1")
    config = Settings(
        model_url="https://local.invalid", model_token="fake", model_name="test", background_memory=True
    )
    async with agent([], config) as (c, svc):
        await pause(svc)
        original = svc.ledger.deliver

        async def intervene(*args, **kwargs):
            if mode == "reset":
                (await c.post("memories/reset", headers={"Idempotency-Key": "reset"})).raise_for_status()
            elif mode == "auto":
                (
                    await c.put("memory-settings/automatic", json={"expectedVersion": 0, "enabled": False})
                ).raise_for_status()
            else:
                for i, value in enumerate(["OFF", "ON"] if mode == "reopen" else ["OFF"]):
                    (
                        await c.patch("memory-settings", json=dict(mode=value, expectedVersion=i))
                    ).raise_for_status()
            await original(*args, **kwargs)

        monkeypatch.setattr(svc.ledger, "deliver", intervene)
        url = await run(c, svc, "我喜欢用中文回答")
        assert (await c.get(url)).raise_for_status().json()["status"] == "SUCCEEDED"
        assert not await svc.store.scan("_", memory_queue.PENDING)
        assert not (await c.get(url + "/memory-jobs")).json()


@pytest.mark.parametrize("legacy", [False, True])
async def test_video_scope_follows_history_copies_and_idempotent_replays(monkeypatch, legacy):
    async with fixture() as (c, svc, requests, _, release):
        release.set()
        p = await svc.bridge.principal("demo")
        marker = "采用日落前半小时的山顶近景。"
        await add(c, marker, "VIDEO", "1001")
        select = memory_recall.for_chat

        async def rerank(*args, **kwargs):
            # Relevance is unrelated to authorization.
            return [(7, entry) for _, entry in await select(*args, **kwargs)]

        if not legacy:
            monkeypatch.setattr(memory_recall, "for_chat", rerank)
        path = await run(c, svc, "给我一些拍摄创意", "1001")
        assert submitted(requests[-1]) == [marker]
        original = (await c.get(path)).raise_for_status().json()
        body = {"message": "查看聊天记录", "sessionId": original["sessionId"]}
        headers = {"Idempotency-Key": "history"}
        copies = []
        for index in range(2):
            rid = (
                (await c.post("runs", json=body, headers=headers if index == 0 else {}))
                .raise_for_status()
                .json()["runId"]
            )
            if task := svc.inflight.get(rid):
                await task
            copies.append("runs/" + rid)
            row = await svc.record(p, rid)
            assert "好的。" in row["snapshot"]["answer"]["text"]
            if legacy:
                row["meta"] = {"historyAccess": [], "nextBefore": 1}
                await svc.store.put(p.owner, "runs", rid, row)
            else:
                assert row["meta"]["historyAccess"] == [{"videoId": "1001", "readable": True}]

        async def revoke(principal, vid, *, readable=False):
            assert readable and vid == "1001"
            raise AgentError("FORBIDDEN", 403)

        monkeypatch.setattr(svc.bridge, "require", revoke)
        for endpoint in [path, *copies]:
            assert (await c.get(endpoint)).status_code == 403
            assert (await c.get(endpoint + "/events")).status_code == 403
        assert (await c.post("runs", json=body, headers=headers)).status_code == 403
        rid = (await c.post("runs", json=body)).raise_for_status().json()["runId"]
        if task := svc.inflight.get(rid):
            await task
        assert "好的。" not in (await c.get("runs/" + rid)).text


def test_business_clause_is_not_misinterpreted_as_an_inline_fact(client):
    result = submit(client, "请记住我来自天津大学；顺便查询视频1001昨天的弹幕数")
    assert result["status"] == "SUCCEEDED" and "128" in result["answer"]["text"]
    assert decisions(client, result) == {"ADD": 1}
    assert [entry["content"]["text"] for entry in entries(client)] == ["我来自天津大学"]


@pytest.mark.parametrize("reply", ["先不存", "先不保存了", "暂时不记了", "我暂时不打算存", "算了谢谢"])
def test_no_save_on_short_negative_reply(client, reply):
    prompt = submit(client, "记住我的偏好")
    submit(client, reply, prompt)
    assert not entries(client)
