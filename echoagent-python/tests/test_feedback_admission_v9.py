"""The direct feedback workflow must authorize before its first durable job."""

import json

import httpx
import pytest
from test_feedback_workflow import client, run

from echoagent.config import Settings
from echoagent.contracts import AgentError


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("expired", [False, True])
async def test_initial_scope_denial_creates_no_job_and_expiry_can_resume(monkeypatch, expired, native):
    calls = []

    def provider(req):
        calls.append(json.loads(req.content))
        topic = dict(title="字幕", observation="小", recommendation="放大", members=["C:1"])
        msg = dict(role="assistant", content=json.dumps({"topics": [topic]}))
        return httpx.Response(200, json={"choices": [{"message": msg}]})

    config = (
        Settings(model_first=True, model_url="https://model.invalid", model_name="test", model_token="test")
        if native
        else None
    )
    async with client(config, provider) as (http, svc):
        actor = await svc.bridge.principal("demo")
        original = svc.bridge.require

        async def deny(*args, **kwargs):
            raise AgentError("UNAUTHORIZED" if expired else "FORBIDDEN", 401 if expired else 403)

        monkeypatch.setattr(svc.bridge, "require", deny)
        snap = await run(http, svc, "生成昨天的观众反馈报告")
        rid = snap["runId"]
        job = await svc.store.get(actor.owner, "feedback_jobs", rid)
        assert not snap.get("answer") and not await svc.store.get(actor.owner, "artifacts", rid)
        assert snap["totalModelCalls"] == 0 and not calls
        if not expired:
            assert snap["errorCode"] == "FORBIDDEN"
            assert job is None
            return
        assert snap["status"] == "WAITING_OPERATION" and job["phase"] == "WAITING_AUTH"
        monkeypatch.setattr(svc.bridge, "require", original)
        await svc.resume(actor, rid)
        if worker := svc.inflight.get(rid):
            await worker
        done = await svc.owned(actor, rid)
        assert done["status"] == "SUCCEEDED" and done["answer"]["evidenceIds"]
        assert len(calls) == int(native) and all("tools" not in call for call in calls)


async def test_lost_renewal_ack_replays_only_for_the_authorized_live_operation():
    import asyncio

    from test_feedback_workflow import LIVE, Bridge

    bridge = Bridge()
    expired = True
    entered = asyncio.Event()
    release = asyncio.Event()

    async def provider(request):
        if request.url.path.endswith("/authorize") and expired:
            return httpx.Response(401)
        if request.url.path.endswith("/chat/completions"):
            entered.set()
            await release.wait()
        return bridge(request)

    async with client(LIVE, provider) as (http, svc):
        snap = await run(http, svc)
        assert snap["status"] == "WAITING_OPERATION"
        rid = snap["runId"]
        url = f"/api/agent/runs/{rid}"
        resume = url + "/analysis/resume"
        expired = False
        accepted = (await http.post(resume)).raise_for_status().json()
        assert accepted == {"status": "RESUMED", "job_id": rid}
        try:
            await asyncio.wait_for(entered.wait(), 10)
            retry = await http.post(resume)
            assert retry.status_code == 200 and retry.json() == accepted
            bridge.revoked = True
            assert (await http.post(resume)).status_code == 403
            bridge.revoked = False
        finally:
            release.set()
        assert (await http.get(url + "/events")).text.count("event:DONE") == 1
        assert (await http.get(url)).json()["status"] == "SUCCEEDED"
        assert bridge.calls == bridge.exports == 1
        assert (await http.post(resume)).status_code == 400


async def test_delayed_authorization_cannot_resume_a_subsequent_pause():
    import asyncio

    from test_feedback_workflow import LIVE, Bridge

    bridge = Bridge()
    initially_expired = True
    delay_once = False
    entered = asyncio.Event()
    release = asyncio.Event()

    async def provider(request):
        nonlocal delay_once
        if request.url.path.endswith("/authorize"):
            if delay_once:
                delay_once = False
                entered.set()
                await release.wait()
            elif initially_expired or bridge.calls:
                return httpx.Response(401)
        return bridge(request)

    async with client(LIVE, provider) as (http, svc):
        # Start paused before the first snapshot. The first renewal expires after one paid call.
        snap = await run(http, svc)
        initially_expired = False
        rid = snap["runId"]
        url = f"/api/agent/runs/{rid}/analysis/resume"
        assert snap["status"] == "WAITING_OPERATION"
        delay_once = True
        delayed = asyncio.create_task(http.post(url))
        try:
            await asyncio.wait_for(entered.wait(), 10)
            assert (await http.post(url)).status_code == 200
            if worker := svc.inflight.get(rid):
                await worker
            assert bridge.exports == bridge.calls == 1
        finally:
            release.set()
        response = await delayed
        assert response.status_code == 400 and response.json()["code"] == "INVALID_OPERATION_STATE"
