"""Commit-driven SSE against the actual ledger and public ASGI route."""

import asyncio
import json
from dataclasses import replace

import httpx
import pytest

from echoagent import sse_hub
from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.ledger import event


@pytest.fixture
async def queued():
    app = build_app(Settings())
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            base_url="http://test",
            transport=httpx.ASGITransport(app=app),
            headers={"Authorization": "Bearer demo"},
        ) as http,
    ):
        svc = app.state.service
        p = await svc.bridge.principal("demo")
        row, _ = await svc.ledger.admit(p, {"message": "你好"}, None)
        rid = row["snapshot"]["runId"]
        yield http, svc, p, rid, f"/api/agent/runs/{rid}/events"
        assert not svc.sse._listeners
        assert svc.streams._value == 64


def unpack(response):
    lines = response.raise_for_status().text.splitlines()
    items = [json.loads(line[5:]) for line in lines if line.startswith("data:")]
    assert [int(line[3:]) for line in lines if line.startswith("id:")] == [e["sequence"] for e in items]
    assert [line[6:] for line in lines if line.startswith("event:")] == [e["type"] for e in items]
    return items


async def test_commit_only_wakes_matching_subscribers_and_rollback_is_silent(queued):
    _, svc, p, rid, _ = queued
    key = p.owner, rid
    with (
        svc.sse.subscribe(*key) as first,
        svc.sse.subscribe(*key) as second,
        svc.sse.subscribe("other", rid) as other_owner,
        svc.sse.subscribe(p.owner, "other") as other_run,
    ):
        with pytest.raises(RuntimeError):
            async with svc.store.transaction() as tx:
                row = await tx.get(p.owner, "runs", rid)
                event(row, "PROGRESS", {"stage": "rolled_back"})
                await tx.put(p.owner, "runs", rid, row)
                assert not first.is_set()
                raise RuntimeError("roll back")
        assert not first.is_set() and not second.is_set()
        async with svc.store.transaction() as tx:
            row = await tx.get(p.owner, "runs", rid)
            assert len(row["events"]) == 1
            row["phase"] = "queued"
            await tx.put(p.owner, "runs", rid, row)
        assert not first.is_set()
        async with svc.store.transaction() as tx:
            event(row, "PROGRESS", {"stage": "updated"})
            await tx.put(p.owner, "runs", rid, row)
            assert not first.is_set() and not second.is_set()
        assert first.is_set() and second.is_set()
        first.clear()
        assert second.is_set()
        await svc.ledger.delete_session(p.owner, row["snapshot"]["sessionId"])
        assert first.is_set() and not other_owner.is_set() and not other_run.is_set()


async def test_commits_during_both_reads_are_not_lost_and_replay_uses_the_ledger(queued, monkeypatch):
    http, svc, p, rid, path = queued
    read = svc.record
    seen = []

    async def racing(principal, run_id):
        assert (p.owner, rid) in svc.sse._listeners
        row = await read(principal, run_id)
        seen.append(row["snapshot"]["status"])
        if len(seen) == 1:
            await svc.ledger.transition(p.owner, rid, "QUEUED", "RUNNING")
        elif len(seen) == 2:
            await svc.ledger.stop(p.owner, rid, cancel=True)
            svc.sse.notify(p.owner, rid)
        return row

    with monkeypatch.context() as patch:
        patch.setattr(svc, "record", racing)
        patch.setattr(sse_hub, "RECHECK_SECONDS", 60)
        response = await asyncio.wait_for(http.get(path), 3)
    assert seen == ["QUEUED", "RUNNING", "CANCELLED"]
    assert response.headers["x-accel-buffering"] == "no"
    assert response.headers["content-type"].startswith("text/event-stream")
    items = (await read(p, rid))["events"]
    assert unpack(response) == items
    assert [e["type"] for e in items] == ["PROGRESS", "PROGRESS", "ABORT", "DONE"]
    for n in range(len(items) + 1):
        assert unpack(await http.get(path, headers={"Last-Event-ID": str(n)})) == items[n:]
    for n in (-1, len(items) + 1):
        invalid = await http.get(path, headers={"Last-Event-ID": str(n)})
        assert invalid.status_code == 400 and invalid.json()["code"] == "INVALID_CURSOR"
    assert (await http.get(path, headers={"Authorization": "Bearer other"})).status_code == 404


async def test_idle_stream_does_not_poll_and_commit_wakes_all_readers(queued, monkeypatch):
    http, svc, p, rid, path = queued
    ready = asyncio.Event()
    reads = []
    read = svc.record

    async def observed(*args):
        row = await read(*args)
        reads.append(len(row["events"]))
        if len(reads) == 2:
            ready.set()
        return row

    monkeypatch.setattr(svc, "record", observed)
    async with asyncio.timeout(4), asyncio.TaskGroup() as group:
        full = group.create_task(http.get(path))
        tail = group.create_task(http.get(path, headers={"Last-Event-ID": "1"}))
        await ready.wait()
        await asyncio.sleep(0.25)
        assert reads == [1, 1]
        await svc.ledger.stop(p.owner, rid, cancel=True)
    assert reads == [1, 1, 3, 3]
    assert unpack(full.result())[1:] == unpack(tail.result())
    assert full.result().text.count("event:DONE") == tail.result().text.count("event:DONE") == 1


@pytest.mark.parametrize("mode", ["missed", "deleted", "timeout", "unauthorized", "switched", "forbidden"])
async def test_recheck_fallback_and_stream_revocation(queued, mode, monkeypatch):
    http, svc, p, rid, path = queued
    ready = asyncio.Event()
    checks = []

    async def principal(token):
        if ready.is_set():
            checks.append("identity")
            if mode == "unauthorized":
                raise AgentError("UNAUTHORIZED", 401)
            if mode == "switched":
                return replace(p, user="other")
        return p

    async def authorize(actor, meta):
        if ready.is_set():
            checks.append("access")
            if mode == "forbidden":
                raise AgentError("FORBIDDEN", 403)

    monkeypatch.setattr(svc.bridge, "base_url", "https://example.invalid")
    monkeypatch.setattr(svc.bridge, "principal", principal)
    monkeypatch.setattr(svc, "check_meta", authorize)
    monkeypatch.setattr(svc, "reconnect", lambda actor, row: ready.set())
    if mode == "missed":
        monkeypatch.setattr(svc.store, "on_run_commit", None)
        monkeypatch.setattr(sse_hub, "RECHECK_SECONDS", 0.05)
    if mode == "timeout":
        monkeypatch.setattr(sse_hub, "STREAM_SECONDS", 0.05)
    async with asyncio.timeout(3), asyncio.TaskGroup() as group:
        watch = group.create_task(http.get(path))
        await ready.wait()
        if mode == "deleted":
            row = await svc.store.get(p.owner, "runs", rid)
            await svc.ledger.delete_session(p.owner, row["snapshot"]["sessionId"])
        elif mode != "timeout":
            await svc.ledger.stop(p.owner, rid, cancel=True)
    kinds = [e["type"] for e in unpack(watch.result())]
    if mode == "missed":
        assert kinds == ["PROGRESS", "ABORT", "DONE"]
    else:
        assert kinds == ["PROGRESS"]
    if mode in {"unauthorized", "switched", "deleted"}:
        assert checks == ["identity"]
    if mode == "forbidden":
        assert checks == ["identity", "access"]


async def test_full_capacity_rejects_65th_and_cancelled_requests_release_slots(queued, monkeypatch):
    http, svc, p, rid, path = queued
    ready = asyncio.Event()
    n = 0

    def count(actor, row):
        nonlocal n
        n += 1
        if n == 64:
            ready.set()

    monkeypatch.setattr(svc, "reconnect", count)
    async with asyncio.timeout(15), asyncio.TaskGroup() as group:
        watchers = [group.create_task(http.get(path)) for _ in range(64)]
        await ready.wait()
        rejected = await http.get(path)
        assert rejected.status_code == 429 and rejected.json()["code"] == "CAPACITY_EXCEEDED"
        for task in watchers:
            task.cancel()
    assert n == 64 and not svc.sse._listeners and svc.streams._value == 64
    assert (await svc.record(p, rid))["snapshot"]["status"] == "QUEUED"
    await svc.ledger.stop(p.owner, rid, cancel=True)
    assert (await http.get(path)).text.count("event:DONE") == 1


@pytest.mark.parametrize("stage", ["headers", "sending", "idle", "broken_pipe"])
async def test_asgi_disconnect_before_iteration_or_while_streaming(queued, stage):
    _, svc, p, rid, _ = queued
    disconnect = asyncio.Event()
    sent = []

    async def receive():
        await disconnect.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message["type"])
        if stage == "broken_pipe":
            raise BrokenPipeError
        if stage != "headers" and message["type"] == "http.response.start":
            return
        disconnect.set()
        if stage != "idle":
            await asyncio.Event().wait()

    response = sse_hub.RunEvents(None, svc, p, rid, 0)
    scope = {"type": "http", "asgi": {"spec_version": "2.4"}}
    await asyncio.wait_for(response(scope, receive, send), 3)
    assert sent == ["http.response.start"] + ["http.response.body"] * int(stage in {"sending", "idle"})
    assert (await svc.record(p, rid))["snapshot"]["status"] == "QUEUED"


@pytest.mark.parametrize("stage", ["headers", "body", "final"])
async def test_stalled_consumer_without_disconnect_is_evicted(queued, monkeypatch, stage):
    _, svc, p, rid, _ = queued
    monkeypatch.setattr(sse_hub, "STREAM_SECONDS", 0.05)
    blocked = []

    async def receive():
        await asyncio.Event().wait()

    async def send(message):
        kind = "headers" if message["type"] == "http.response.start" else "body"
        if kind == "body" and not message.get("more_body"):
            kind = "final"
        if stage == kind:
            blocked.append(kind)
            await asyncio.Event().wait()

    response = sse_hub.RunEvents(None, svc, p, rid, 0)
    await asyncio.wait_for(response({"type": "http"}, receive, send), 3)
    assert blocked == [stage]
    assert not svc.sse._listeners and svc.streams._value == 64
