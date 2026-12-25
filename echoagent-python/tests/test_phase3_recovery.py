"""A7. Exercise feedback handoff and late delivery via the local ASGI interface."""

import asyncio
import json

import pytest
from test_feedback_workflow import LIVE, Bridge, client, run

from echoagent.contracts import AgentError
from echoagent.ledger import fingerprint


def events(response):
    lines = response.raise_for_status().text.splitlines()
    return [json.loads(line[5:]) for line in lines if line.startswith("data:")]


async def staged(http, svc, monkeypatch):
    # Expire only at delivery, after generation and the durable handoff.
    original = svc.check_meta

    async def expired(p, meta):
        if meta.get("feedbackRunId"):
            raise AgentError("UNAUTHORIZED", 401)
        await original(p, meta)

    monkeypatch.setattr(svc, "check_meta", expired)
    rid = (await run(http, svc))["runId"]
    principal = await svc.bridge.principal("demo")
    pending = await svc.store.get(principal.owner, "pending_delivery", rid)
    assert (pending["calls"], pending["tokens"]) == (1, 45)
    return rid, principal, pending, original


async def resume(http, svc, rid):
    response = await http.post(f"/api/agent/runs/{rid}/analysis/resume")
    assert response.raise_for_status().json() == {"status": "RESUMED", "job_id": rid}
    if worker := svc.inflight.get(rid):
        await worker


async def test_twice_paused_report_is_replayed_without_new_generation(monkeypatch):
    bridge = Bridge()
    async with client(LIVE, bridge) as (http, svc):
        rid, p, pending, check = await staged(http, svc, monkeypatch)
        url = f"/api/agent/runs/{rid}"
        for generation in (1, 2):
            row = await svc.record(p, rid)
            assert row["phase"] == "waiting_auth" and row["authGeneration"] == generation
            assert row["deliveryHash"] == fingerprint([p.owner, rid, pending])
            assert await svc.store.get(p.owner, "pending_delivery", rid) == pending
            assert not row["snapshot"]["answer"] and not row["evidence"]
            assert (await http.get(url + "/artifacts")).json() == []
            assert bridge.calls == bridge.exports == 1
            if generation == 1:
                await resume(http, svc, rid)

        # Both subscriptions reach the paused operation before a successful renewal.
        stream = url + "/events"
        reconnect = svc.reconnect
        subscribed = asyncio.Event()
        generations = []

        def observe(actor, row):
            generations.append(row["authGeneration"])
            if len(generations) == 2:
                subscribed.set()
            return reconnect(actor, row)

        with monkeypatch.context() as watch:
            watch.setattr(svc, "reconnect", observe)
            async with asyncio.timeout(10), asyncio.TaskGroup() as group:
                copies = [group.create_task(http.get(stream)) for _ in range(2)]
                await subscribed.wait()
                assert generations == [2, 2] and rid not in svc.inflight
                monkeypatch.setattr(svc, "check_meta", check)
                await resume(http, svc, rid)
        result = await svc.record(p, rid)
        assert result["snapshot"]["status"] == "SUCCEEDED"
        assert result["snapshot"]["answer"]["text"] == pending["outcome"]["text"]
        assert result["usage"] == 45 and result["snapshot"]["totalModelCalls"] == 1
        assert len(result["observations"]) == 1
        assert not await svc.store.get(p.owner, "pending_delivery", rid)
        assert events(copies[0].result()) == events(copies[1].result()) == result["events"]
        kinds = [event["type"] for event in result["events"]]
        assert kinds.count("ARTIFACT_READY") == kinds.count("ANSWER") == kinds.count("DONE") == 1
        assert kinds[-1] == "DONE"
        cursor = result["events"][-2]["sequence"]
        tail = await http.get(stream, headers={"Last-Event-ID": str(cursor)})
        assert events(tail) == result["events"][-1:]
        assert (await http.post(url + "/analysis/resume")).status_code == 400
        assert bridge.calls == bridge.exports == 1


@pytest.mark.parametrize(
    ("mutation", "error"),
    [("body", "INVALID_OPERATION_STATE"), ("usage", "OPERATION_RESULT_UNKNOWN")],
)
async def test_pending_delivery_requires_original_body_and_audited_usage(monkeypatch, mutation, error):
    bridge = Bridge()
    async with client(LIVE, bridge) as (http, svc):
        rid, p, pending, check = await staged(http, svc, monkeypatch)
        monkeypatch.setattr(svc, "check_meta", check)
        if mutation == "body":
            pending["outcome"]["text"] = "替换结果"
            await svc.store.put(p.owner, "pending_delivery", rid, pending)
        else:
            row = await svc.store.get(p.owner, "runs", rid)
            row["usage"] += 1
            await svc.store.put(p.owner, "runs", rid, row)
        await resume(http, svc, rid)
        row = await svc.record(p, rid)
        snap = row["snapshot"]
        assert (snap["status"], snap["errorCode"]) == ("FAILED", error)
        assert not snap["answer"] and not row["evidence"]
        assert not await svc.store.get(p.owner, "artifacts", rid)
        assert not await svc.store.get(p.owner, "pending_delivery", rid)
        assert bridge.calls == bridge.exports == 1
        assert [event["type"] for event in row["events"]].count("DONE") == 1


@pytest.mark.parametrize("message", ["生成观众反馈报告", "为视频1001第2～6秒生成一条弹幕草稿"])
async def test_delivery_arriving_after_cancellation_stays_invisible(monkeypatch, message):
    entered, release = asyncio.Event(), asyncio.Event()
    async with client() as (http, svc):
        commit = svc.ledger.deliver

        async def delayed(*args, **kwargs):
            entered.set()
            await release.wait()
            return await commit(*args, **kwargs)

        monkeypatch.setattr(svc.ledger, "deliver", delayed)
        body = {"message": message, "context": {"videoId": "1001"}}
        started = (await http.post("/api/agent/runs", json=body)).raise_for_status()
        rid = started.json()["runId"]
        url = started.headers["location"]
        worker = svc.inflight[rid]
        p = await svc.bridge.principal("demo")
        try:
            await asyncio.wait_for(entered.wait(), timeout=10)
            namespace = "creator_drafts" if "草稿" in message else "pending_delivery"
            assert await svc.store.get(p.owner, namespace, rid)
            cancelled = (await http.post(url + "/cancel")).raise_for_status().json()
            assert cancelled["status"] == "CANCELLED"
        finally:
            release.set()
            await worker
        row = await svc.record(p, rid)
        assert row["snapshot"] == cancelled
        assert not cancelled["answer"] and not row["evidence"]
        assert not await svc.store.get(p.owner, "pending_delivery", rid)
        assert (await http.get(url + "/artifacts")).json() == []
        assert (await http.get(url + "/creator-draft")).json()["code"] == "DRAFT_NOT_READY"
        kinds = [e["type"] for e in events(await http.get(url + "/events"))]
        assert kinds.count("DONE") == 1 and kinds[-1] == "DONE"
        assert not {"ANSWER", "ARTIFACT_READY", "TEXT_DELTA"}.intersection(kinds)
