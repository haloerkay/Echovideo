"""Offline tests for the foreground video meter and durable run ledger."""

import asyncio
import json

import httpx
import pytest

from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.model import Usage, usage
from echoagent.service import Service
from echoagent.telemetry import record, render
from echoagent.video.analysis import IndexUsage, provider
from echoagent.video.bridge import video


@pytest.fixture
async def run():
    svc = Service(Settings())
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        row, _ = await svc.ledger.admit(p, {"message": "private-sample"}, None)
        rid = row["snapshot"]["runId"]
        await svc.ledger.transition(p.owner, rid, "QUEUED", "RUNNING")
        v = video(svc)
        v.endpoint = "https://private.invalid/private-sample"
        v.key = "private-key"
        v.model = "private-model"
        meter = Usage(audit=lambda m: svc.ledger.audit(p.owner, rid, m))
        yield v, meter, p.owner, rid
    finally:
        await svc.close()


async def test_parallel_reservations_and_settlement_survive_context_loss(run, monkeypatch):
    v, meter, owner, rid = run
    store = v.svc.store
    both = asyncio.Event()
    entered = []

    async def reply(request):
        persisted = (await store.get(owner, "runs", rid))["liveMeter"]
        label = "video.audio" if request.url.path.endswith("transcriptions") else "video.vision"
        match = next(obs for obs in persisted["observations"] if obs["model"] == label)
        assert match["state"] == "UNKNOWN" and "end" not in match
        entered.append(label)
        if len(entered) == 2:
            assert persisted["calls"] == 2 and persisted["tokens"] == 16384
            both.set()
        await both.wait()
        return httpx.Response(
            200,
            json={
                "usage": {"total_tokens": 17, "prompt_tokens": 12, "completion_tokens": 5},
                "data": "private-response",
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client, asyncio.timeout(5):
        monkeypatch.setattr(v.svc, "client", client)
        token = usage.set(meter)
        try:
            await asyncio.gather(
                provider(v, "/audio/transcriptions"),
                provider(v, "/chat/completions", json={"text": "private-payload"}),
            )
        finally:
            usage.reset(token)
    await v.svc.ledger.stop(owner, rid, code="RUNNER_LOST")
    row = await store.get(owner, "runs", rid)
    assert row["usage"] == 34 and row["snapshot"]["modelCalls"] == 2
    spans, _ = render(row)
    assert len(spans) == 3 and "private-" not in json.dumps(spans)
    assert {s["attributes"]["model.name"] for s in spans[1:]} == {"video.audio", "video.vision"}
    for span in spans[1:]:
        assert span["status"] == "OK"
        assert record(span)["token_usage"] == dict(input=12, output=5, total=17, state="REPORTED")


@pytest.mark.parametrize("cancel_run", [False, True])
async def test_interrupted_request_does_not_replace_terminal_snapshot(run, monkeypatch, cancel_run):
    v, meter, owner, rid = run
    entered = asyncio.Event()

    async def block(request):
        entered.set()
        await asyncio.Event().wait()

    async with httpx.AsyncClient(transport=httpx.MockTransport(block)) as client, asyncio.timeout(5):
        monkeypatch.setattr(v.svc, "client", client)
        token = usage.set(meter)
        task = asyncio.create_task(provider(v, "/chat/completions"))
        usage.reset(token)
        await entered.wait()
        if cancel_run:
            await v.svc.ledger.stop(owner, rid, cancel=True)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        if not cancel_run:
            await v.svc.ledger.stop(owner, rid, cancel=True)
    row = await v.svc.store.get(owner, "runs", rid)
    assert "liveMeter" not in row and row["usage"] == 8192 and len(row["observations"]) == 1
    span = render(row)[0][-1]
    assert span["status"] == "ERROR" and record(span)["token_usage"]["state"] == "UNKNOWN"


async def test_refused_audit_prevents_dispatch_and_background_keeps_independent_meter(run, monkeypatch):
    v, meter, owner, rid = run
    await v.svc.ledger.stop(owner, rid, cancel=True)
    dispatched = []

    def reply(request):
        dispatched.append(True)
        return httpx.Response(200, json={"usage": {"total_tokens": 7}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        monkeypatch.setattr(v.svc, "client", client)
        token = usage.set(meter)
        try:
            with pytest.raises(AgentError, match="RUN_INACTIVE"):
                await provider(v, "/chat/completions")
            assert not dispatched
            for counter in (None, Usage(), IndexUsage(audit=meter.audit)):
                usage.set(counter)
                await provider(v, "/chat/completions")
                if counter:
                    assert (counter.calls, counter.tokens, counter.observations) == (1, 7, [])
        finally:
            usage.reset(token)
    assert len(dispatched) == 3
