"""Check chat projections at the delivery, memory and resource boundaries."""

import json

import httpx
import pytest
from test_checkpoints_v6 import MODEL_TOKEN, interrupt, settings, settled
from test_memory_v3 import add
from test_memory_v3 import fixture as preferences
from test_native_tools import env as env
from test_native_tools import skill
from test_native_v3_dialog import daily

from echoagent.checkpoints import NAMESPACE
from echoagent.contracts import AgentError
from echoagent.service import Service

CONTINUE = "继续写"
REPEAT = "请逐字复述上一轮的回答"


def serialized(value):
    return json.dumps(value, ensure_ascii=False)


async def turn(svc, principal, message, session=None):
    body = {"message": message}
    if session:
        body["sessionId"] = session
    snap = await svc.create(principal, body, None)
    return await settled(svc, principal, snap["runId"])


async def test_long_chat_restart_only_delivers_the_completed_answer(tmp_path):
    conf = settings(
        tmp_path, model_url="https://model.invalid", model_name="synthetic", model_token=MODEL_TOKEN
    )
    calls = []
    first = "讲一段薄荷岛的故事"
    last = "天亮时，船终于靠岸了。"

    async def model(request):
        calls.append(json.loads(request.content)["messages"])
        answer = f"第{len(calls)}盏纸灯亮了。" + "海风吹动风铃。" * 56 if len(calls) < 10 else last
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": answer}}],
                "usage": {"total_tokens": 41},
            },
        )

    svc = Service(conf, httpx.MockTransport(model))
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        sid = None
        for i in range(9):
            row = await turn(svc, p, CONTINUE if i else first, sid)
            assert row["snapshot"]["status"] == "SUCCEEDED"
            sid = row["snapshot"]["sessionId"]
        rid = await interrupt(svc, p, {"message": CONTINUE, "sessionId": sid})
        assert len(calls) == 10 and "第9盏纸灯" in serialized(calls[-1])
        doc = await svc.store.get(p.owner, NAMESPACE, rid)
        assert set(doc["checkpoint"]["channel_values"]) == {"branch:to:decide", "outcome", "refs"}
        assert last in serialized(doc)
        for item in (doc, await svc.record(p, rid)):
            saved = serialized(item)
            assert all(marker not in saved for marker in ("薄荷岛", "纸灯", "风铃", MODEL_TOKEN))
    finally:
        await svc.close()

    svc = Service(conf, httpx.MockTransport(model))
    await svc.start()
    try:
        row = await settled(svc, p, rid)
        snap = row["snapshot"]
        assert snap["turnSeq"] == 10 and snap["status"] == "SUCCEEDED"
        assert snap["answer"]["text"] == last
        assert len(calls) == 10 and snap["totalModelCalls"] == 1 and row["usage"] == 41
        assert [event["type"] for event in row["events"]].count("ANSWER") == 1
    finally:
        await svc.close()


@pytest.mark.parametrize("followup", [CONTINUE, REPEAT])
async def test_reset_preference_cannot_return_through_its_chat_turn(followup):
    async with preferences() as (client, svc, requests, _, release):
        release.set()
        p = await svc.bridge.principal("demo")
        preference = "用船长的口吻讲故事"
        mid = await add(client, preference)
        question = "写一个松鼠故事"
        source = await turn(svc, p, question)
        snap = source["snapshot"]
        assert source["meta"]["plainChat"] and source["meta"]["memoryRefs"][0]["id"] == mid
        assert preference in serialized(requests[0])
        (await client.post("memories/reset", headers={"Idempotency-Key": "reset-story"})).raise_for_status()
        refs = (await client.get(f"runs/{snap['runId']}/memory")).raise_for_status().json()["items"]
        assert refs[0]["id"] == mid and not refs[0]["available"]

        row = await turn(svc, p, followup, snap["sessionId"])
        assert not row["meta"].get("chatParent")
        if followup == REPEAT:
            assert row["snapshot"]["status"] == "NEEDS_INPUT" and not row["snapshot"]["answer"]
            assert len(requests) == 1
        else:
            assert row["snapshot"]["status"] == "SUCCEEDED" and len(requests) == 2
            sent = serialized(requests[-1])
            assert all(text not in sent for text in (preference, question, snap["answer"]["text"]))


async def test_revoked_video_turn_blocks_projection_across_the_gap(env, monkeypatch):
    run, svc, p, seen = env
    start = await run("写一首关于珊瑚礁的小诗", "鲸鱼从海面掠过。")
    sid = start["snapshot"]["sessionId"]
    source = await run("视频1001昨天有多少条弹幕", skill("video-metrics"), daily, "完成", sessionId=sid)
    assert source["meta"]["videoId"] == "1001" and source["evidence"]

    denied = []

    async def revoke(principal, vid, **kwargs):
        denied.append(vid)
        raise AgentError("FORBIDDEN", 403)

    monkeypatch.setattr(svc.bridge, "require", revoke)
    with pytest.raises(AgentError, match="FORBIDDEN"):
        await svc.record(p, source["snapshot"]["runId"])
    row = await run(CONTINUE, "清晨的薄雾散了。", sessionId=sid)
    assert len(denied) >= 2 and set(denied) == {"1001"}
    assert row["snapshot"]["status"] == "SUCCEEDED" and not row["meta"].get("chatParent")
    await run(CONTINUE, "新的一天开始了。", sessionId=sid)
    assert "清晨的薄雾" in serialized(seen[-1]["messages"])
    for body in seen[-2:]:
        sent = serialized(body["messages"])
        assert all(
            text not in sent for text in ("珊瑚礁", "鲸鱼", "1001", source["snapshot"]["answer"]["text"])
        )
