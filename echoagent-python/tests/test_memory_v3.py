"""Scoped recall is independent of activation of the memory management API."""

import asyncio
import json
from contextlib import asynccontextmanager
from uuid import uuid4

import httpx
import pytest

from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError


@asynccontextmanager
async def fixture(scoped=True):
    started, release = asyncio.Event(), asyncio.Event()
    requests = []

    async def provider(request):
        requests.append(json.loads(request.content)["messages"])
        started.set()
        await release.wait()
        return httpx.Response(
            200, json={"choices": [{"message": {"role": "assistant", "content": "好的。"}}]}
        )

    app = build_app(
        Settings(
            model_url="https://local.invalid",
            model_token="fake",
            model_name="offline",
            share_preferences=True,
            scoped_preferences=scoped,
        ),
        httpx.MockTransport(provider),
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            base_url="http://local/api/agent/",
            headers={"authorization": "Bearer demo"},
            transport=httpx.ASGITransport(app=app),
        ) as c,
    ):
        try:
            yield c, app.state.service, requests, started, release
        finally:
            release.set()


async def add(c, text, kind="USER", key="self"):
    body = {
        "expectedVersion": 0,
        "content": dict(text=text, scope=dict(type=kind, key=key), kind="PREFERENCE"),
    }
    r = await c.post("memories", json=body, headers={"Idempotency-Key": str(uuid4())})
    return r.raise_for_status().json()["id"]


async def run(c, svc, msg, vid=None):
    body = {"message": msg}
    if vid:
        body["context"] = {"videoId": vid}
    r = await c.post("runs", json=body)
    rid = r.raise_for_status().json()["runId"]
    if task := svc.inflight.get(rid):
        await task
    return "runs/" + rid


@pytest.mark.parametrize("enabled", [True, False])
async def test_topic_requires_exact_marker_and_video_rechecks(enabled, monkeypatch):
    async with fixture(enabled) as (c, svc, requests, _, release):
        release.set()
        topic = (await c.post("memory-topics", json={"name": "Python"})).json()["id"]
        await add(c, "普通短句")
        await add(c, "只讨论脚本", "TOPIC", topic)
        await add(c, "多给例子", "VIDEO", "1001")
        await add(c, "不可发出", "VIDEO", "1002")
        for question, vid, topic_ok, video_ok in [
            ("给我些灵感 #Python3#", None, False, False),
            ("给我些灵感 #python#", None, True, False),
            ("给我些灵感", "1001", False, True),
        ]:
            url = await run(c, svc, question, vid)
            assert (await c.get(url)).json()["status"] == "SUCCEEDED"
            sent = json.dumps(requests[-1], ensure_ascii=False)
            assert "普通短句" in sent and "不可发出" not in sent
            assert ("只讨论脚本" in sent) == (enabled and topic_ok)
            assert ("多给例子" in sent) == (enabled and video_ok)

        async def revoke(*a, **kw):
            raise AgentError("FORBIDDEN", 403)

        monkeypatch.setattr(svc.bridge, "require", revoke)
        assert (await c.get(url + "/memory")).status_code == (403 if enabled else 200)


async def test_update_after_admission_excluded():
    async with fixture() as (c, svc, requests, _, release):
        release.set()
        await add(c, "已有偏好")
        p = await svc.bridge.principal("demo")
        row, _ = await svc.ledger.admit(p, {"message": "给我些灵感"}, None, lambda: svc.registry.select(None))
        await add(c, "后来新增")
        rid = row["snapshot"]["runId"]
        await svc.work(p, rid)
        sent = json.dumps(requests[-1], ensure_ascii=False)
        assert "已有偏好" in sent and "后来新增" not in sent
        assert (await c.get("runs/" + rid + "/memory")).json()["snapshotSequence"] == 1


async def test_erasure_during_provider_response_blocks_delivery():
    async with fixture() as (c, svc, requests, started, release):
        await add(c, "需遗忘")
        t = asyncio.create_task(run(c, svc, "给我些灵感"))
        await asyncio.wait_for(started.wait(), 5)
        (await c.post("memories/reset", headers={"Idempotency-Key": "forget"})).raise_for_status()
        release.set()
        url = await t
        result = (await c.get(url)).json()
        assert result["errorCode"] == "MEMORY_CONTEXT_CHANGED"
        assert result["answer"] is None and len(requests) == 1
