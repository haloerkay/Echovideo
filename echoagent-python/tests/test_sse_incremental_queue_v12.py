"""Incremental SSE and active index transitions through the registered ASGI route."""

import asyncio
from pathlib import Path

import httpx
import pytest
from sqlalchemy import delete, update
from test_sse_events_v6 import unpack

from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.ledger import event
from echoagent.storage_relational import STREAM_BATCH, RelationalTx, events
from echoagent.store import Tx


@pytest.fixture
async def live(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import sse_replay_check as replay

    app = build_app(Settings(storage_normalized=True))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            base_url="http://test",
            transport=httpx.ASGITransport(app=app),
            headers={"Authorization": "Bearer demo"},
        ) as client,
    ):
        svc = app.state.service
        user = await svc.bridge.principal("demo")
        yield client, svc, user, replay
        assert svc.streams._value == 64 and not svc.sse._listeners


def url(rid):
    return f"/api/agent/runs/{rid}/events"


def cursor(after):
    return {"Last-Event-ID": str(after)}


@pytest.mark.parametrize("after", [0, 1, 2, 63, 64, 65, 127, 128, 129, 130, 131, 132, 133])
async def test_sse_bounded_ordered_and_authorized_without_full_row(live, after, monkeypatch):
    client, svc, p, replay = live
    total = 133
    rid = await replay.seed(svc, p, total)
    expected = (await svc.record(p, rid))["events"][after:]
    observed = []
    sql = []
    original = Tx.execute
    read = svc.stream_page
    checks = replay.LocalChecks(svc.bridge)

    async def load(*args):
        pytest.fail("SSE loaded the entire run")

    async def execute(tx, statement, parameters=None):
        if getattr(statement, "is_select", False):
            sql.append(str(statement))
        return await original(tx, statement, parameters)

    async def page(p, rid, offset):
        row = await read(p, rid, offset)
        assert not {"messages", "evidence", "request", "answer"} & row.keys()
        assert set(row["snapshot"]) == {"runId", "status", "turnSeq", "sessionId"}
        assert row["eventTail"] == total and len(row["events"]) <= STREAM_BATCH
        observed.append(offset)
        return row

    monkeypatch.setattr(RelationalTx, "_load", load)
    monkeypatch.setattr(Tx, "execute", execute)
    monkeypatch.setattr(svc, "stream_page", page)
    monkeypatch.setattr(svc, "bridge", checks)
    async with asyncio.timeout(4):
        response = await client.get(url(rid), headers=cursor(after))
    assert unpack(response) == expected
    assert observed == (list(range(after, total, STREAM_BATCH)) or [total])
    assert checks.counts == {"identity": max(1, total - after), "permission": max(1, total - after)}
    pages = [s for s in sql if "echo_events_v2.body" in s]
    assert len(pages) == (len(observed) if expected else 0)
    assert all("echo_events_v2.sequence >" in s and "LIMIT" in s for s in pages)
    assert not any("echo_messages_v2" in s for s in sql)


@pytest.mark.parametrize("when", [1, STREAM_BATCH, STREAM_BATCH + 1, 2 * STREAM_BATCH])
@pytest.mark.parametrize("reason", ["expired", "switched", "video"])
async def test_revalidate_before_releasing_next_frame_or_batch(live, when, reason, monkeypatch):
    client, svc, p, replay = live
    rid = await replay.seed(svc, p, 2 * STREAM_BATCH + 13)
    other = await svc.bridge.principal("other")
    checks = replay.LocalChecks(svc.bridge)

    async def principal(token):
        if checks.counts["identity"] == when:
            if reason == "expired":
                raise AgentError("UNAUTHORIZED", 401)
            if reason == "switched":
                return other
        return await replay.LocalChecks.principal(checks, token)

    async def require(user, vid, *, readable):
        if reason == "video" and checks.counts["permission"] == when:
            raise AgentError("FORBIDDEN", 403)
        await replay.LocalChecks.require(checks, user, vid, readable=readable)

    monkeypatch.setattr(svc, "bridge", checks)
    monkeypatch.setattr(checks, "principal", principal)
    monkeypatch.setattr(checks, "require", require)
    result = unpack(await client.get(url(rid)))
    assert len(result) == when and not any(e["type"] == "DONE" for e in result)


@pytest.mark.parametrize("after", [-1, 11, 2**63 - 1])
async def test_owner_and_grants_before_cursor_error(live, after, monkeypatch):
    client, svc, p, replay = live
    rid = await replay.seed(svc, p, 10)
    headers = cursor(after)
    response = await client.get(url(rid), headers=headers)
    assert response.status_code == 400 and response.json()["code"] == "INVALID_CURSOR"
    assert (
        await client.get(url(rid), headers={**headers, "Authorization": "Bearer other"})
    ).status_code == 404

    async def deny(*args):
        raise AgentError("FORBIDDEN", 403)

    monkeypatch.setattr(svc, "check_meta", deny)
    assert (await client.get(url(rid), headers=headers)).status_code == 403


@pytest.mark.parametrize("fault", ["gap", "wrong_seq", "wrong_type", "wrong_done"])
async def test_corrupt_page_never_escapes(live, fault):
    client, svc, p, replay = live
    rid = await replay.seed(svc, p, 15)
    seq = 15 if fault == "wrong_done" else 9
    entry = (await svc.record(p, rid))["events"][seq - 1]
    async with svc.store.transaction() as tx:
        where = (events.c.owner == p.owner) & (events.c.run_id == rid) & (events.c.sequence == seq)
        if fault == "gap":
            await tx.execute(delete(events).where(where))
        else:
            if fault == "wrong_seq":
                entry["sequence"] = 99
            elif fault == "wrong_type":
                entry["type"] = "ERROR"
            else:
                entry["data"]["run_id"] = "wrong"
            await tx.execute(update(events).where(where).values(body=entry))
    response = await client.get(url(rid), headers=cursor(8))
    assert response.status_code == 409 and response.json()["code"] == "STORAGE_CORRUPT"


@pytest.mark.parametrize("lost", [False, True])
async def test_commits_between_pages_and_lost_last_wakeup(live, lost, monkeypatch):
    from echoagent import sse_hub

    client, svc, p, _ = live
    row, _ = await svc.ledger.admit(p, {"message": "待完成"}, None)
    rid = row["snapshot"]["runId"]
    async with svc.store.transaction() as tx:
        current = await tx.get(p.owner, "runs", rid)
        for i in range(STREAM_BATCH):
            event(current, "PROGRESS", {"tick": i})
        await tx.put(p.owner, "runs", rid, current)
    initial = svc.stream_page
    seen = []

    async def racing(user, run, after):
        assert (p.owner, rid) in svc.sse._listeners
        row = await initial(user, run, after)
        seen.append(after)
        if len(seen) == 1:
            async with svc.store.transaction() as tx:
                current = await tx.get(user.owner, "runs", rid)
                event(current, "PROGRESS", {"tick": STREAM_BATCH})
                await tx.put(user.owner, "runs", rid, current)
        elif len(seen) == 2:
            if lost:
                monkeypatch.setattr(svc.store, "on_run_commit", None)
            await svc.ledger.stop(user.owner, rid, cancel=True)
        return row

    monkeypatch.setattr(svc, "stream_page", racing)
    monkeypatch.setattr(sse_hub, "RECHECK_SECONDS", 0.06)
    async with asyncio.timeout(3):
        result = unpack(await client.get(url(rid)))
    assert result == (await svc.record(p, rid))["events"]
    assert seen == [0, STREAM_BATCH, STREAM_BATCH + 2]
    assert [e["type"] for e in result[-2:]] == ["ABORT", "DONE"]
    assert not await svc.store.get("_", "active", rid)
