"""A rewrite or exact quote can depend on a digest even when it reads only one answer."""

import json

import httpx
import pytest

from echoagent import memory
from echoagent.app import build_app
from echoagent.config import Settings

REWRITE = "改写上段"
REPEAT = "请逐字复述上一轮的回答"


async def revoke(client):
    conf = (await client.get("memory-settings")).raise_for_status().json()
    body = {"mode": "OFF", "expectedVersion": conf["version"]}
    (await client.patch("memory-settings", json=body)).raise_for_status()


@pytest.fixture
async def digest_session():
    calls = []

    async def provider(request):
        calls.append(json.loads(request.content)["messages"])
        text = f"故事片段{len(calls)}，落叶随风飘。" * 25
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": text}}]})

    settings = Settings(
        model_url="https://local.invalid", model_token="fake", model_name="offline", chat_summaries=True
    )
    app = build_app(settings, httpx.MockTransport(provider))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            base_url="http://local/api/agent/",
            headers={"authorization": "Bearer demo"},
            transport=httpx.ASGITransport(app=app),
        ) as client,
    ):
        svc = app.state.service
        owner = (await svc.bridge.principal("demo")).owner
        sid = None

        async def ask(message):
            nonlocal sid
            body = {"message": message}
            if sid:
                body["sessionId"] = sid
            snap = (await client.post("runs", json=body)).raise_for_status().json()
            sid, rid = snap["sessionId"], snap["runId"]
            if task := svc.inflight.get(rid):
                await task
            return await svc.store.get(owner, "runs", rid)

        for message in ["写个故事"] + ["继续写"] * 8:
            row = await ask(message)
            assert row["snapshot"]["status"] == "SUCCEEDED"
        assert row["meta"]["chatDigest"]["id"] and len(calls) == 9
        yield ask, client, svc, calls


async def test_reset_after_rewrite_selection_prevents_model_call(digest_session, monkeypatch):
    ask, client, _, calls = digest_session
    original = memory.for_chat

    async def reset_after_projection(*args):
        (await client.post("memories/reset", headers={"Idempotency-Key": "forget"})).raise_for_status()
        return await original(*args)

    monkeypatch.setattr(memory, "for_chat", reset_after_projection)
    snap = (await ask(REWRITE))["snapshot"]
    assert snap["errorCode"] == "MEMORY_CONTEXT_CHANGED"
    assert snap["answer"] is None and len(calls) == 9


def revoke_at_commit(monkeypatch, client, svc):
    original = svc.ledger.deliver

    async def revoke_then_deliver(*args):
        await revoke(client)
        return await original(*args)

    monkeypatch.setattr(svc.ledger, "deliver", revoke_then_deliver)


@pytest.mark.parametrize("message", [REWRITE, REPEAT])
async def test_revocation_before_commit_blocks_derived_answer(digest_session, monkeypatch, message):
    ask, client, svc, calls = digest_session
    revoke_at_commit(monkeypatch, client, svc)
    snap = (await ask(message))["snapshot"]
    assert snap["errorCode"] == "MEMORY_CONTEXT_CHANGED" and snap["answer"] is None
    if message == REWRITE:
        assert len(calls) == 10 and "故事片段9" in str(calls[-1])
    else:
        assert len(calls) == 9


@pytest.mark.parametrize("first, second", [(REWRITE, REPEAT), (REPEAT, REWRITE)])
async def test_revocation_stops_next_turn_after_derived_answer(digest_session, first, second):
    ask, client, _, calls = digest_session
    snap = (await ask(first))["snapshot"]
    assert snap["status"] == "SUCCEEDED"
    assert snap["answer"]["text"].startswith("故事片段10" if first == REWRITE else "故事片段9")
    count = len(calls)
    await revoke(client)
    denied = (await ask(second))["snapshot"]
    assert denied["status"] == "NEEDS_INPUT" and denied["answer"] is None
    assert "故事片段" not in denied["clarification"] and len(calls) == count


async def test_older_digest_in_fallback_window_after_numbered_quote(digest_session, monkeypatch):
    ask, client, svc, calls = digest_session
    first = (await ask("请逐字复述第1轮的回答"))["snapshot"]
    assert first["answer"]["text"].startswith("故事片段1，") and len(calls) == 9
    revoke_at_commit(monkeypatch, client, svc)
    # This request inhibits a fresh persistent digest, but the window still contains turn 9.
    snap = (await ask("继续写一个围绕验证码的故事"))["snapshot"]
    assert len(calls) == 10 and "故事片段9" in str(calls[-1])
    assert "omittedTurns" in calls[8][0]["content"] and "omittedTurns" not in calls[-1][0]["content"]
    assert snap["errorCode"] == "MEMORY_CONTEXT_CHANGED" and snap["answer"] is None
