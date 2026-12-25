"""Trace delivery never admits request bodies and never controls the run's terminal state."""

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from echoagent import telemetry
from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.service import Service
from echoagent.storage_relational import runs

ENDPOINT = "https://collector.invalid/v1/traces"
DUE = "2000-01-01T00:00:00Z"
SECRET = "private-provider-text-do-not-copy"
AUTH = {"Authorization": "Bearer demo"}


@asynccontextmanager
async def opened(respond, **overrides):
    cfg = Settings(otlp_url=ENDPOINT, **overrides)
    svc = Service(cfg, httpx.MockTransport(respond))
    await svc.start()
    # Explicit flushes own the schedule. No wall-clock retry sleeps.
    svc.exporter.cancel()
    await asyncio.gather(svc.exporter, return_exceptions=True)
    svc.exporter = None
    try:
        yield svc, await svc.bridge.principal("demo")
    finally:
        await svc.close()


async def create(svc, user, message="你能做什么"):
    rid = (await svc.create(user, {"message": message}, None))["runId"]
    if worker := svc.inflight.get(rid):
        await worker
    snap = await svc.owned(user, rid)
    assert snap["status"] == "SUCCEEDED"
    return snap


async def due(svc, rid, **changes):
    row = await svc.store.get(*telemetry.OUTBOX, rid)
    await svc.store.put(*telemetry.OUTBOX, rid, {**row, "next": DUE, **changes})


async def dead(svc, rid, reason, count):
    assert await svc.store.get(*telemetry.OUTBOX, rid) is None
    row = await svc.store.get(*telemetry.DEAD, rid)
    assert row == {"attempts": count, "reason": reason, "failedAt": row["failedAt"]}
    assert datetime.fromisoformat(row["failedAt"]).tzinfo == UTC
    assert SECRET not in json.dumps(row)


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        ("reject", "OTLP_REJECTED"),
        ("bad_reply", "INVALID_DATA"),
        ("status", "HTTP_STATUS"),
        ("timeout", "TIMEOUT"),
        ("transport", "TRANSPORT"),
        ("disk", "FILE_IO"),
        ("error", "EXPORT_FAILED"),
        ("private_code", "EXPORT_FAILED"),
    ],
)
async def test_five_attempts_then_isolation_and_erasure(failure, reason, caplog):
    deliveries = []

    def fail(request):
        deliveries.append(request.content)
        if failure == "status":
            return httpx.Response(503, text=SECRET)
        if failure == "timeout":
            raise httpx.ReadTimeout(SECRET)
        if failure == "transport":
            raise httpx.ConnectError(SECRET)
        if failure == "disk":
            raise OSError(SECRET)
        if failure == "error":
            raise RuntimeError(SECRET)
        if failure == "private_code":
            raise AgentError(SECRET)
        rejected = "2" if failure == "reject" else True
        return httpx.Response(
            200, json={"partialSuccess": {"rejectedSpans": rejected, "errorMessage": SECRET}}
        )

    async with opened(fail) as (svc, user):
        snap = await create(svc, user)
        rid = snap["runId"]
        for n in range(1, 6):
            await due(svc, rid)
            before = datetime.now(UTC)
            await telemetry.flush(svc)
            if n < 5:
                pending = await svc.store.get(*telemetry.OUTBOX, rid)
                assert pending["attempts"] == n and SECRET not in json.dumps(pending)
                assert (datetime.fromisoformat(pending["next"]) - before).total_seconds() >= 2**n
                assert await svc.store.get(*telemetry.DEAD, rid) is None
            await telemetry.flush(svc)
            assert len(deliveries) == n
        assert len(set(deliveries)) == 1
        await dead(svc, rid, reason, 5)
        assert await svc.owned(user, rid) == snap
        await svc.ledger.delete_session(user.owner, snap["sessionId"])
        assert not await svc.store.scan(*telemetry.DEAD)
        assert SECRET not in caplog.text


@pytest.mark.parametrize("normalized", [False, True])
async def test_recovery_after_restart_and_otlp_string_zero(tmp_path, normalized):
    replies = [httpx.Response(429), httpx.Response(200, json={"partialSuccess": {"rejectedSpans": "0"}})]
    database = "sqlite+aiosqlite:///" + (tmp_path / "retry.db").as_posix()
    async with opened(lambda _: replies.pop(0), database=database, storage_normalized=normalized) as (
        svc,
        user,
    ):
        rid = (await create(svc, user))["runId"]
        await telemetry.flush(svc)
    async with opened(lambda _: replies.pop(0), database=database, storage_normalized=normalized) as (
        svc,
        user,
    ):
        assert (await svc.store.get(*telemetry.OUTBOX, rid))["attempts"] == 1
        await due(svc, rid)
        await telemetry.flush(svc)
        assert not replies and not await svc.store.scan(*telemetry.OUTBOX)
        assert not await svc.store.scan(*telemetry.DEAD)


@pytest.mark.parametrize(
    "invalid",
    [
        b'{"partialSuccess":{},"partialSuccess":{}}',
        b'{"error":"unexpected"}',
        b'{"partialSuccess":{"errorMessage":"' + b"x" * 65536 + b'"}}',
    ],
    ids=["duplicate", "unknown", "oversized"],
)
async def test_invalid_acknowledgement_is_not_delivery(invalid):
    async with opened(lambda _: httpx.Response(200, content=invalid)) as (svc, user):
        rid = (await create(svc, user))["runId"]
        await due(svc, rid, attempts=4)
        await telemetry.flush(svc)
        await dead(svc, rid, "INVALID_DATA", 5)


async def test_disk_write_error_leaves_no_partial_archive(tmp_path, monkeypatch):
    def fail(*args):
        raise OSError(SECRET)

    async with opened(lambda _: pytest.fail("archive failure should skip OTLP"), trace_dir=str(tmp_path)) as (
        svc,
        user,
    ):
        rid = (await create(svc, user))["runId"]
        await due(svc, rid, attempts=4)
        with monkeypatch.context() as patch:
            patch.setattr(telemetry.os, "fsync", fail)
            await telemetry.flush(svc)
        assert not list(tmp_path.iterdir())
        await dead(svc, rid, "FILE_IO", 5)


async def test_slow_run_does_not_block_siblings_or_allow_duplicate_flush():
    entered = asyncio.Event()
    more = asyncio.Event()
    gate = asyncio.Event()
    traces = []
    active = peak = 0

    async def respond(request):
        nonlocal active, peak
        tid = json.loads(request.content)["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["traceId"]
        traces.append(tid)
        active += 1
        peak = max(active, peak)
        try:
            if len(traces) <= 4:
                if len(traces) == 4:
                    entered.set()
                await gate.wait()
            else:
                more.set()
            return httpx.Response(200)
        finally:
            active -= 1

    async with opened(respond) as (svc, user):
        runs = [await create(svc, user) for _ in range(7)]
        pending = asyncio.create_task(telemetry.flush(svc))
        try:
            await asyncio.wait_for(entered.wait(), 3)
            await asyncio.wait_for(telemetry.flush(svc), 1)
            assert not more.is_set() and len(traces) == peak == 4
        finally:
            gate.set()
            await pending
        assert peak == 4 and sorted(traces) == sorted(snap["traceId"] for snap in runs)
        assert not await svc.store.scan(*telemetry.OUTBOX)


async def test_hung_first_delivery_times_out_and_later_run_succeeds(monkeypatch):
    monkeypatch.setattr(telemetry, "EXPORT_TIMEOUT", 0.15)
    first_open = asyncio.Event()
    completed = asyncio.Event()
    cancelled = asyncio.Event()

    async def respond(req):
        if not first_open.is_set():
            first_open.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        assert not cancelled.is_set()
        completed.set()
        return httpx.Response(204)

    async with opened(respond) as (svc, user):
        first = await create(svc, user)
        second = await create(svc, user)
        await due(svc, first["runId"], attempts=4)
        await asyncio.wait_for(telemetry.flush(svc), 3)
        assert completed.is_set() and cancelled.is_set()
        await dead(svc, first["runId"], "TIMEOUT", 5)
        assert not await svc.store.get(*telemetry.OUTBOX, second["runId"])


@pytest.mark.parametrize("attempts", [0, 4])
@pytest.mark.parametrize("normalized", [False, True])
async def test_delete_while_export_pending_cannot_resurrect_retry_or_dead_letter(attempts, normalized):
    started, released = asyncio.Event(), asyncio.Event()

    async def respond(req):
        started.set()
        await released.wait()
        return httpx.Response(503)

    async with opened(respond, storage_normalized=normalized) as (svc, user):
        snap = await create(svc, user)
        await due(svc, snap["runId"], attempts=attempts)
        worker = asyncio.create_task(telemetry.flush(svc))
        try:
            await asyncio.wait_for(started.wait(), 3)
            await svc.ledger.delete_session(user.owner, snap["sessionId"])
        finally:
            released.set()
            await worker
        assert not await svc.store.scan(*telemetry.OUTBOX)
        assert not await svc.store.scan(*telemetry.DEAD)


async def test_cancelled_last_dispatch_stays_charged():
    sent = asyncio.Event()
    calls = []

    async def respond(req):
        calls.append(1)
        sent.set()
        await asyncio.Event().wait()

    async with opened(respond) as (svc, user):
        rid = (await create(svc, user))["runId"]
        await due(svc, rid, attempts=4)
        pending = asyncio.create_task(telemetry.flush(svc))
        await asyncio.wait_for(sent.wait(), 3)
        assert (await svc.store.get(*telemetry.OUTBOX, rid))["attempts"] == 5
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
        await due(svc, rid)
        await telemetry.flush(svc)
        await dead(svc, rid, "ATTEMPTS_EXHAUSTED", 5)
        assert calls == [1]


@pytest.mark.parametrize(
    "poison", [{"next": SECRET}, {"next": "2026-12-01"}, {"attempts": True}, {"owner": []}]
)
async def test_damaged_schedule_cannot_poison_healthy_run(poison):
    deliveries = []

    def accept(req):
        deliveries.append(req.content)
        return httpx.Response(200)

    async with opened(accept) as (svc, user):
        bad = (await create(svc, user))["runId"]
        await due(svc, bad, **poison)
        await create(svc, user)
        await telemetry.flush(svc)
        await dead(svc, bad, "INVALID_OUTBOX", 0)
        assert len(deliveries) == 1 and not await svc.store.scan(*telemetry.OUTBOX)


async def test_null_outbox_entry_does_not_starve_pending_runs(monkeypatch):
    monkeypatch.setattr(telemetry, "BATCH_LIMIT", 1)
    async with opened(lambda _: httpx.Response(204)) as (svc, user):
        first = (await create(svc, user))["runId"]
        await svc.store.put(*telemetry.OUTBOX, first, None)
        second = (await create(svc, user))["runId"]
        await telemetry.flush(svc)
        await dead(svc, first, "INVALID_OUTBOX", 0)
        assert await svc.store.get(*telemetry.OUTBOX, second)
        await telemetry.flush(svc)
        assert not await svc.store.scan(*telemetry.OUTBOX)


@pytest.mark.parametrize("patch", [{"request_hash": "0" * 64}, {"body": {"invalid": SECRET}}])
async def test_unreadable_relational_run_does_not_starve_next_batch(monkeypatch, patch):
    monkeypatch.setattr(telemetry, "BATCH_LIMIT", 1)
    sent = []

    def collector(req):
        sent.append(req.content)
        return httpx.Response(204)

    async with opened(collector, storage_normalized=True) as (svc, user):
        first = (await create(svc, user))["runId"]
        await due(svc, first)
        second = (await create(svc, user))["runId"]
        async with svc.store.transaction() as tx:
            await tx.execute(update(runs).where(runs.c.run_id == first).values(**patch))
        await telemetry.flush(svc)
        await dead(svc, first, "INVALID_DATA", 0)
        assert not sent
        await telemetry.flush(svc)
        assert len(sent) == 1 and second.encode() in sent[0]
        assert not await svc.store.scan(*telemetry.OUTBOX)


async def test_2000_includes_root_receipts_and_live_observations():
    async with opened(lambda _: pytest.fail("oversized trace must not leave the process")) as (svc, user):
        snap = await create(svc, user)
        rid = snap["runId"]
        row = await svc.record(user, rid)
        spans, _ = telemetry.render(row)
        assert len(spans) == 2 and spans[1]["attributes"]["faq.hit"]
        start = spans[0]["startTimeUnixNano"]
        obs = {"start": start, "model": "demo", "state": "UNKNOWN", "result": "ERROR"}
        row["observations"] = [obs] * 1997
        row["liveMeter"] = {"calls": 1, "observations": [obs]}
        limit, _ = telemetry.render(row)
        assert len(limit) == len({s["spanId"] for s in limit}) == 2000
        row["liveMeter"]["observations"].append(obs)
        with pytest.raises(AgentError, match="TRACE_TOO_LARGE") as e:
            telemetry.render(row)
        assert e.value.status == 413
        await svc.store.put(user.owner, "runs", rid, row)
        await telemetry.flush(svc)
        await dead(svc, rid, "TRACE_TOO_LARGE", 1)


async def test_archive_is_metadata_only_when_collector_fails(tmp_path):
    exported = []

    def respond(req):
        exported.append(req.content.decode())
        return httpx.Response(500, text=SECRET)

    async with opened(respond, trace_dir=str(tmp_path)) as (svc, user):
        snap = await create(svc, user)
        rid = snap["runId"]
        row = await svc.record(user, rid)
        row["observations"] = [
            dict(
                model="m",
                start=1,
                end=2,
                state="UNKNOWN",
                result="ERROR",
                prompt=SECRET,
                content=SECRET,
                exception=SECRET,
            )
        ]
        row["request"]["message"] = SECRET
        await svc.store.put(user.owner, "runs", rid, row)
        await telemetry.flush(svc)
        data = (tmp_path / (snap["traceId"] + ".jsonl")).read_text(encoding="utf-8")
        assert len(exported) == 1 and SECRET not in exported[0] + data
        for span in map(json.loads, data.splitlines()):
            assert span["attributes"]["detail.output_kind"] == "METADATA_ONLY"
            assert SECRET not in json.dumps(telemetry.record(span))


def test_default_access_rechecks_owner_and_current_video_permissions(monkeypatch):
    with TestClient(build_app(Settings()), headers=AUTH) as client:
        url = client.post("/api/agent/runs", json={"message": "视频1001昨天有多少条弹幕"}).headers["location"]
        assert "event:DONE" in client.get(url + "/events").text
        snap = client.get(url).json()
        trace = "/api/agent/traces/" + snap["traceId"]
        spans = client.get(trace).json()
        refs = [url + "/trace-payloads/" + s["attributes"]["detail.output_ref"] for s in spans]
        for ref in refs:
            doc = client.get(ref).json()
            assert doc["kind"] == "METADATA_ONLY" and "昨天" not in json.dumps(doc, ensure_ascii=False)
        svc = client.app.state.service
        assert not getattr(svc, "exporter", None)
        for path in (trace, trace + "/records", *refs):
            assert client.get(path, headers={"Authorization": "Bearer other"}).status_code == 404

        async def revoked(*a, **kw):
            raise AgentError("FORBIDDEN", 403)

        monkeypatch.setattr(svc.bridge, "require", revoked)
        for path in (trace, trace + "/records", *refs):
            assert client.get(path).status_code == 403


@pytest.mark.parametrize("normalized", [False, True])
@pytest.mark.parametrize("endpoint", ["spans", "records", "detail"])
def test_deleted_session_cannot_be_served_from_pre_authorization_copy(monkeypatch, endpoint, normalized):
    with TestClient(build_app(Settings(storage_normalized=normalized)), headers=AUTH) as client:
        url = client.post("/api/agent/runs", json={"message": "你能做什么"}).headers["location"]
        assert "event:DONE" in client.get(url + "/events").text
        snap = client.get(url).json()
        trace = "/api/agent/traces/" + snap["traceId"]
        ref = client.get(trace).json()[0]["attributes"]["detail.output_ref"]
        path = {"spans": trace, "records": trace + "/records", "detail": url + "/trace-payloads/" + ref}
        svc = client.app.state.service
        record = svc.record

        async def deleted_while_authorizing(principal, rid):
            row = await record(principal, rid)
            await svc.ledger.delete_session(principal.owner, snap["sessionId"])
            return row

        monkeypatch.setattr(svc, "record", deleted_while_authorizing)
        response = client.get(path[endpoint])
        assert response.status_code == 404 and response.json()["code"] == "TRACE_NOT_FOUND"


async def test_scan_failure_does_not_stop_dispatch_or_log_original(monkeypatch, caplog):
    calls = []

    async def no_wait(_):
        return None

    async def fail_once(_):
        calls.append(True)
        if len(calls) == 1:
            raise RuntimeError(SECRET)
        raise asyncio.CancelledError

    monkeypatch.setattr(telemetry, "asyncio", SimpleNamespace(sleep=no_wait))
    monkeypatch.setattr(telemetry, "flush", fail_once)
    with pytest.raises(asyncio.CancelledError):
        await telemetry.dispatch(None)
    assert len(calls) == 2 and SECRET not in caplog.text


async def test_close_still_releases_database_and_http_client(monkeypatch, caplog):
    svc = Service(
        Settings(otlp_url=ENDPOINT), httpx.MockTransport(lambda _: pytest.fail("unexpected request"))
    )
    await svc.start()

    async def broken(_):
        raise RuntimeError(SECRET)

    monkeypatch.setattr(telemetry, "flush", broken)
    await svc.close()
    assert svc.client.is_closed and svc.store.conn.closed
    assert SECRET not in caplog.text
