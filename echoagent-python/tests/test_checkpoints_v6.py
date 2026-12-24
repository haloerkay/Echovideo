"""Recover real compiled graphs with new Service instances and no shared Python state."""

import asyncio
import json
from dataclasses import replace

import httpx
import pytest

from echoagent.app import build_app
from echoagent.checkpoints import NAMESPACE
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.service import Service

READ = {"message": "视频1001昨天有多少条弹幕？"}
KEY = "same-retry-key"
BRIDGE = "https://website.invalid"
SITE_TOKEN = "old-site-credential"
MODEL_TOKEN = "private-model-credential"


def settings(tmp_path, **kw):
    return Settings(database=f"sqlite+aiosqlite:///{tmp_path}/runs.db", **kw)


async def interrupt(svc, p, body):
    async def before_delivery(*args):
        raise asyncio.CancelledError

    svc.ledger.deliver = before_delivery
    snap = await svc.create(p, body, KEY)
    rid = snap["runId"]
    with pytest.raises(asyncio.CancelledError):
        await svc.inflight[rid]
    assert (await svc.record(p, rid))["snapshot"]["status"] == "RUNNING"
    return rid


async def settled(svc, p, rid):
    if task := svc.inflight.get(rid):
        await task
    row = await svc.record(p, rid)
    assert not await svc.store.get(p.owner, NAMESPACE, rid)
    assert "graphHash" not in row
    assert not await svc.store.get("_", "active", rid)
    assert [e["type"] for e in row["events"]].count("DONE") == 1
    return row


@pytest.mark.parametrize("live", [True, False])
async def test_paid_stream_restores_once_and_drops_prompts(tmp_path, live):
    conf = settings(
        tmp_path,
        model_url="https://model.invalid",
        model_name="synthetic",
        model_token=MODEL_TOKEN,
        model_stream=True,
        live_chat=live,
    )
    calls = []

    async def model(req):
        calls.append(req.url.path)
        data = (
            'data: {"choices":[{"delta":{"content":"Hi!","reasoning_content":"hidden-thought"},"finish_reason":"stop"}]}\n\n'
            'data: {"choices":[],"usage":{"total_tokens":47}}\n\ndata: [DONE]\n\n'
        )
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=data)

    svc = Service(conf, httpx.MockTransport(model))
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        rid = await interrupt(svc, p, {"message": "你好"})
        doc = await svc.store.get(p.owner, NAMESPACE, rid)
        assert set(doc["checkpoint"]["channel_values"]) == {"branch:to:decide", "outcome", "refs"}
        for private in (MODEL_TOKEN, "hidden-thought", "read_skill", "system", "你好", "tool_calls"):
            assert private not in json.dumps(doc, ensure_ascii=False)
    finally:
        await svc.close()

    svc = Service(conf, httpx.MockTransport(model))
    await svc.start()
    try:
        row = await settled(svc, p, rid)
        assert row["snapshot"]["answer"]["text"] == "Hi!"
        assert row["snapshot"]["totalModelCalls"] == len(row["observations"]) == len(calls) == 1
        assert row["usage"] == 47
        kinds = [e["type"] for e in row["events"]]
        assert kinds.count("TEXT_START") == kinds.count("TEXT_END") == kinds.count("ANSWER") == 1
        assert "".join(e["data"]["text"] for e in row["events"] if e["type"] == "TEXT_DELTA") == "Hi!"
    finally:
        await svc.close()


@pytest.mark.parametrize(
    "change,error",
    [
        ("corrupt", "INVALID_CHECKPOINT"),
        ("missing", "INVALID_CHECKPOINT"),
        ("cost", "INVALID_CHECKPOINT"),
        ("request", "INVALID_CHECKPOINT"),
        ("expired", "DEADLINE_EXCEEDED"),
        ("policy", "EXECUTION_POLICY_CHANGED"),
    ],
)
async def test_reject_changed_checkpoint(tmp_path, change, error):
    conf = settings(tmp_path)
    svc = Service(conf)
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        rid = await interrupt(svc, p, READ)
        async with svc.store.transaction() as tx:
            row = await tx.get(p.owner, "runs", rid)
            if change == "corrupt":
                doc = await tx.get(p.owner, NAMESPACE, rid)
                doc["checkpoint"]["channel_values"]["outcome"]["text"] = "replaced"
                await tx.put(p.owner, NAMESPACE, rid, doc)
            elif change == "missing":
                await tx.delete(p.owner, NAMESPACE, rid)
            elif change == "request":
                row["request"]["message"] = "different"
            elif change == "cost":
                row["liveMeter"] = {"observations": [], "calls": 2, "tokens": 20}
            elif change == "expired":
                row["deadline"] = "2000-01-01T00:00:00Z"
            elif change == "policy":
                conf = replace(conf, feedback_require_visual=True)
            await tx.put(p.owner, "runs", rid, row)
    finally:
        await svc.close()
    svc = Service(conf)
    await svc.start()
    try:
        snap = (await settled(svc, p, rid))["snapshot"]
        assert snap["errorCode"] == error
        assert snap["answer"] is None and snap["status"] == "FAILED"
    finally:
        await svc.close()


@pytest.mark.parametrize("mode", ["events", "retry", "revoked", "queued"])
async def test_website_restart_reauthenticates_before_release(tmp_path, mode):
    conf = settings(tmp_path, bridge_url=BRIDGE)
    metrics, checks = [], []

    async def site(req):
        token = req.headers["authorization"].split()[1]
        if req.url.path == "/internal/agent/principal":
            return httpx.Response(
                200, json={"tenantId": "site", "userId": "11" if token == "other" else "10"}
            )
        if req.url.path == "/internal/agent/authorize":
            checks.append(token)
            allowed = mode != "revoked" or token == SITE_TOKEN
            return httpx.Response(200, json={"videoIds": [1001] if allowed else []})
        assert req.url.path == "/internal/agent/metrics"
        metrics.append(token)
        return httpx.Response(
            200,
            json={
                **dict(req.url.params),
                "value": 73,
                "timezone": "Asia/Shanghai",
                "demo": False,
                "complete": True,
                "dataAsOf": "2026-01-01T12:00:00Z",
                "metricVersion": "bullet-retained-created-v1",
                "source": "mysql:bullet:retained-persisted-v1",
            },
        )

    svc = Service(conf, httpx.MockTransport(site))
    await svc.start()
    try:
        p = await svc.bridge.principal(SITE_TOKEN)
        if mode == "queued":
            row, _ = await svc.ledger.admit(p, READ, KEY)
            rid = row["snapshot"]["runId"]
        else:
            rid = await interrupt(svc, p, READ)
            assert SITE_TOKEN not in json.dumps(await svc.store.get(p.owner, NAMESPACE, rid))
        checks.clear()
    finally:
        await svc.close()

    app = build_app(conf, httpx.MockTransport(site))
    headers = {"Authorization": "Bearer renewed", "Idempotency-Key": KEY}
    url = "/api/agent/runs"
    events = f"{url}/{rid}/events"
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", headers=headers
        ) as client,
    ):
        svc = app.state.service
        p = await svc.bridge.principal("renewed")
        assert not svc.inflight and not checks
        assert (await client.get(events, headers={"Authorization": "Bearer other"})).status_code == 404
        assert (await client.get(events, headers={"Last-Event-ID": "9999"})).status_code == 400
        assert (await client.post(url, json={"message": "different"})).status_code == 409
        assert not svc.inflight and not checks
        if mode in {"retry", "queued"}:
            responses = await asyncio.gather(*(client.post(url, json=READ) for _ in range(3)))
            assert {r.json()["runId"] for r in responses} == {rid}
        streams = await asyncio.gather(client.get(events), client.get(events))
        assert all(r.text.count("event:DONE") == 1 for r in streams)
        snap = (await settled(svc, p, rid))["snapshot"]
        assert checks and set(checks) == {"renewed"}
        assert metrics == (["renewed"] if mode == "queued" else [SITE_TOKEN])
        if mode == "revoked":
            assert snap["errorCode"] == "FORBIDDEN" and snap["answer"] is None
            assert all("event:ANSWER" not in r.text for r in streams)
        else:
            assert snap["status"] == "SUCCEEDED" and "73" in snap["answer"]["text"]


async def test_restored_clarification_accepts_exactly_one_followup(tmp_path):
    conf = settings(tmp_path)
    svc = Service(conf)
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        rid = await interrupt(svc, p, {"message": "昨天有多少条弹幕"})
    finally:
        await svc.close()

    svc = Service(conf)
    await svc.start()
    try:
        row = await settled(svc, p, rid)
        assert row["snapshot"]["status"] == "NEEDS_INPUT"
        assert [e["type"] for e in row["events"]].count("CLARIFICATION") == 1
        followup = {"sessionId": row["snapshot"]["sessionId"], "replyToRunId": rid, "message": "1001"}
        reply = await svc.create(p, followup, "reply")
        answer = await settled(svc, p, reply["runId"])
        assert answer["snapshot"]["status"] == "SUCCEEDED"
        assert answer["evidence"][0]["data"]["value"] == 128
        with pytest.raises(AgentError, match="CLARIFICATION_CONFLICT"):
            await svc.create(p, followup, "reply-again")
    finally:
        await svc.close()
