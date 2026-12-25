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
