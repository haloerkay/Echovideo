"""Worker lifecycle and failure windows, using the production commit hook and journal."""

import asyncio
from contextvars import Context
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
import test_storage_pooled_v9
from test_checkpoints_v6 import READ, interrupt, settled
from test_worker_lease_v6 import Clock, stale

from echoagent import memory_queue, worker_runner, worker_runtime, workflow
from echoagent.config import Settings
from echoagent.ledger import policy
from echoagent.service import Service
from echoagent.video import index, notes
from echoagent.video.bridge import now, video
from echoagent.video.notes import NotesWorker
from echoagent.worker_lease import LEASES

POOL = dict(database="mysql+asyncmy://localhost/test", storage_pooled=True, storage_normalized=True)
FEEDBACK = {"message": "给视频1001出昨天的评论反馈报告"}


@pytest.fixture
async def live():
    svc = Service(Settings(worker_leases=True, storage_normalized=True))
    await svc.start()
    try:
        yield svc, await svc.bridge.principal("demo")
    finally:
        await svc.close()


@pytest.mark.parametrize("role", ["worker", "api"])
def test_split_requires_shared_database_and_fenced_workers(role):
    for flags in (
        {},
        {"worker_leases": True},
        POOL,
        dict(POOL, worker_leases=True, bridge_url="https://site.invalid"),
    ):
        with pytest.raises(ValueError):
            Settings(process_role=role, **flags)
    conf = Settings(process_role=role, worker_leases=True, **POOL)
    assert policy(conf, None, None, None) == policy(Settings(), None, None, None)
    assert not conf.allow_publish
    assert Settings().process_role == "all"
    assert not Settings().storage_pooled and not Settings().worker_leases


@pytest.mark.parametrize("role", ["API", "consumer", "", None, False])
def test_bad_role_rejected(role):
    with pytest.raises(ValueError):
        Settings(process_role=role)


async def test_runner_rejects_http_or_combined_settings():
    with pytest.raises(ValueError):
        await worker_runner.serve(Settings(), asyncio.Event())


async def test_runner_closes_on_cancellation(monkeypatch):
    started = asyncio.Event()
    svc = AsyncMock()
    svc.start.side_effect = started.set
    monkeypatch.setattr(worker_runner, "Service", lambda _: svc)
    conf = Settings(**POOL, process_role="worker", worker_leases=True)
    task = asyncio.create_task(worker_runner.serve(conf, asyncio.Event()))
    await asyncio.wait_for(started.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    svc.close.assert_awaited_once()


@pytest.mark.parametrize("kind", ["run", "feedback", "notes", "index", "memory"])
async def test_late_child_writes_cannot_commit_even_after_parent_exit(live, kind):
    svc, p = live
    svc.leases.clock = clock = Clock()
    k = p.owner, kind, "task"
    ready = asyncio.Event()

    async def child():
        await ready.wait()
        await svc.store.put(*k, {"bad": 1})

    async with svc.leases.hold(*k) as first:
        task = asyncio.create_task(child())
        clock.now += 8
        # An independent worker has no inherited claim. A child of the old
        # worker does, including if it tries to claim the same job again.
        with stale():
            await svc.leases.claim(*k, "child", 6)
        successor = await asyncio.create_task(svc.leases.claim(*k, "successor", 6), context=Context())
        assert successor.fence_token > first.fence_token
        with stale():
            await svc.store.put(*k, {"bad": 2})
    ready.set()
    with stale():
        await task
    assert await svc.store.get(*k) is None
    await svc.leases.release(successor)


async def test_renewal_uses_same_claim_and_stops_on_release(live, monkeypatch):
    svc, p = live
    renewed = asyncio.Event()
    original = svc.leases.renew

    async def hook(lease, ttl):
        current = await original(lease, ttl)
        assert current.claim_id == lease.claim_id and current.expires_at > lease.expires_at
        renewed.set()
        return current

    monkeypatch.setattr(svc.leases, "renew", hook)
    async with svc.leases.hold(p.owner, "notes", "jid", ttl=1) as lease:
        await asyncio.wait_for(renewed.wait(), 1)
        assert not await svc.leases.claim(p.owner, "notes", "jid", "other", 5)
    successor = await svc.leases.claim(p.owner, "notes", "jid", "other", 5)
    assert successor.fence_token == lease.fence_token + 1


async def test_lost_heartbeat_interrupts_active_owner(live, monkeypatch):
    svc, p = live
    monkeypatch.setattr(svc.leases, "renew", AsyncMock(side_effect=ConnectionError))

    async def worker():
        async with svc.leases.hold(p.owner, "run", "old", ttl=0.3):
            await asyncio.sleep(10)

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(asyncio.create_task(worker()), 2)


@pytest.mark.parametrize("body", [READ, FEEDBACK])
async def test_real_dispatch_and_delivery_fenced_once(live, body, monkeypatch):
    svc, p = live
    row, _ = await svc.ledger.admit(p, body, "one")
    rid = row["snapshot"]["runId"]
    seen = []
    original = svc.ledger.deliver

    async def record(*args, **kwargs):
        seen.append(tuple(lease.kind for lease in svc.leases.held.get()))
        return await original(*args, **kwargs)

    monkeypatch.setattr(svc.ledger, "deliver", record)
    await asyncio.gather(*(worker_runtime.run_claimed(svc, p.owner, rid) for _ in range(4)))
    result = await settled(svc, p, rid)
    assert result["snapshot"]["status"] == "SUCCEEDED", result["snapshot"]
    assert seen == [("run", "feedback") if body == FEEDBACK else ("run",)]
    assert all(set(record) == {"fence_token"} for record in (await svc.store.scan(p.owner, LEASES)).values())


async def test_paid_foreground_restart_reuses_sealed_checkpoint(tmp_path, monkeypatch):
    conf = Settings(
        worker_leases=True, storage_normalized=True, database=f"sqlite+aiosqlite:///{tmp_path}/work.db"
    )
    svc = Service(conf)
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        rid = await interrupt(svc, p, READ)
    finally:
        await svc.close()
    svc = Service(conf)
    monkeypatch.setattr(svc.bridge, "demo_metric", AsyncMock(side_effect=AssertionError))
    await svc.start()
    try:
        row = await settled(svc, p, rid)
        assert row["snapshot"]["status"] == "SUCCEEDED"
        svc.bridge.demo_metric.assert_not_called()
    finally:
        await svc.close()


@pytest.mark.parametrize("field", ["pending_call", "pending_plan", "vector_reserved", "video_reserved"])
async def test_feedback_takeover_never_reissues_reserved_call(live, field, monkeypatch):
    svc, p = live
    row, _ = await svc.ledger.admit(p, FEEDBACK, None)
    rid = row["snapshot"]["runId"]
    await svc.ledger.transition(p.owner, rid, "QUEUED", "RUNNING")
    job = {"job_id": rid, "deadline": row["deadline"], "phase": "ANALYZING", field: True}
    await svc.ledger.transition(p.owner, rid, "RUNNING", "WAITING_OPERATION", initial_job=job)
    op = AsyncMock(side_effect=AssertionError)
    monkeypatch.setattr(workflow, "operation", op)
    await worker_runtime.run_claimed(svc, p.owner, rid)
    row = await settled(svc, p, rid)
    assert row["snapshot"]["errorCode"] == "OPERATION_RESULT_UNKNOWN"
    op.assert_not_awaited()


async def test_notes_unknown_result_only_marks_reviewable(live, monkeypatch):
    svc, p = live
    v = video(svc)
    job = dict(
        id="notes",
        status="RUNNING",
        deadline=(now() + timedelta(minutes=1)).isoformat(),
        leaseUntil=(now() + timedelta(minutes=3)).isoformat(),
        calls={"summary": {"state": "DISPATCHING"}},
    )
    worker = NotesWorker(v, p.owner, job)
    await svc.store.put(*worker.key, job)
    invoke = AsyncMock()
    monkeypatch.setattr(worker, "process", invoke)
    await worker.run()
    row = await svc.store.get(*worker.key)
    assert row["status"] == "PARTIAL" and row["error"] == "OPERATION_RESULT_UNKNOWN"
    assert row["calls"]["summary"]["state"] == "UNKNOWN"
    invoke.assert_not_awaited()


@pytest.mark.parametrize("reserved", [True, False])
async def test_index_claim_and_takeover(live, reserved, monkeypatch):
    svc, p = live
    v = video(svc)
    key = p.owner, "video_index", "1001"
    job = index.state(
        dict(
            await v.source(p, "1001"),
            jobId="jid",
            total=1,
            deadline=(now() + timedelta(minutes=1)).isoformat(),
        ),
        "RUNNING",
    )
    await svc.store.put(*key, job)
    await svc.store.put(*index.QUEUE, "jid", dict(owner=p.owner, video="1001", reserved=reserved))

    async def invoke(*args):
        assert (await svc.store.get(*index.QUEUE, "jid"))["reserved"]
        assert svc.leases.held.get()[-1].kind == "index"
        return dict(summary="sample", transcript="", coverage={}, sampledAtMs=[])

    call = AsyncMock(side_effect=invoke)
    monkeypatch.setattr(index, "analyze", call)
    await asyncio.gather(*(index.claim_index(v, key, "jid") for _ in range(3)))
    record = await svc.store.get(*key)
    assert not await svc.store.scan(*index.QUEUE)
    if reserved:
        call.assert_not_called()
        assert record["errorCode"] == "OPERATION_RESULT_UNKNOWN"
    else:
        call.assert_awaited_once()
        assert record["status"] == "READY"


async def test_memory_race_and_commit_guard(live, monkeypatch):
    svc, p = live
    item = dict(owner=p.owner, job="test", created="time")
    await svc.store.put("_", memory_queue.PENDING, "rid", item)
    svc.leases.clock = clock = Clock()

    async def lose(tx, *args):
        assert svc.leases.held.get()[-1].kind == "memory"
        await tx.put(p.owner, "memories", "id", {"content": "failed"})
        clock.now += 8

    monkeypatch.setattr(memory_queue, "_consume", lose)
    with stale():
        await memory_queue.drain(svc.store, leases=svc.leases)
    assert not await svc.store.scan(p.owner, "memories")
    assert (await svc.store.scan("_", memory_queue.PENDING)) == {"rid": item}
    ok = AsyncMock()
    monkeypatch.setattr(memory_queue, "_consume", ok)
    await asyncio.gather(*(memory_queue.drain(svc.store, leases=svc.leases) for _ in range(3)))
    assert not await svc.store.scan("_", memory_queue.PENDING)
    ok.assert_awaited_once()


private_database = test_storage_pooled_v9.private_database


async def test_takeover_between_auth_pause_and_event_needs_fresh_consent(live, monkeypatch):
    svc, p = live
    row, _ = await svc.ledger.admit(p, FEEDBACK, None)
    rid = row["snapshot"]["runId"]
    await svc.ledger.transition(p.owner, rid, "QUEUED", "RUNNING")
    job = dict(
        job_id=rid,
        deadline=row["deadline"],
        workflow="feedback-v2",
        request={"videoId": "1001"},
        phase="WAITING_AUTH",
        model_calls=0,
        charged_tokens=0,
    )
    await svc.ledger.transition(p.owner, rid, "RUNNING", "WAITING_OPERATION", initial_job=job)
    monkeypatch.setattr(svc, "work", AsyncMock())
    await worker_runtime.run_claimed(svc, p.owner, rid)
    paused = await svc.store.get(p.owner, "runs", rid)
    assert paused["phase"] == "waiting_auth" and paused["authGeneration"] == 1
    assert (await svc.store.get("_", "active", rid))["paused"]
    assert await worker_runtime.tick(svc, 0) == 0 and not svc.inflight
    svc.work.assert_not_called()
    await svc.resume(p, rid)
    await svc.inflight[rid]
    svc.work.assert_awaited_once_with(p, rid, True)


async def test_no_replay_after_foreground_audit_without_checkpoint(live, monkeypatch):
    svc, p = live
    row, _ = await svc.ledger.admit(p, READ, None)
    rid = row["snapshot"]["runId"]
    await svc.ledger.transition(p.owner, rid, "QUEUED", "RUNNING")
    await svc.ledger.update_active(
        p.owner, rid, lambda state: state.update(liveMeter={"calls": 1, "tokens": 0, "observations": []})
    )
    monkeypatch.setattr(svc, "work", AsyncMock())
    await worker_runtime.run_claimed(svc, p.owner, rid)
    svc.work.assert_not_called()
    row = await settled(svc, p, rid)
    assert row["snapshot"]["errorCode"] == "OPERATION_RESULT_UNKNOWN"


async def test_separate_role_media_queues(private_database):
    pooled = private_database != Settings.database
    opts = dict(database=private_database, storage_normalized=True, storage_pooled=pooled, worker_leases=True)
    api = Service(Settings(**opts, process_role="api" if pooled else "all"))
    worker = Service(Settings(**opts, process_role="worker")) if pooled else api
    try:
        await api.start()
        p = await api.bridge.principal("demo")
        v = video(api)
        source = await v.identity(p, "1001")
        job = await notes.handle(v, p, "1001", None, "create", "notes-one", source["asset"]["sourceVersion"])
        record = await index.index(api, p, "1001", "POST")
        if pooled:
            assert not api.background and not v.pollers and api.watch is None
            assert not v.pending_notes and not v.index_tasks
            assert job["status"] == record["status"] == "QUEUED"
            await worker.start()
        async with asyncio.timeout(15):
            while True:
                note = await api.store.get(p.owner, "notes_job", job["jobId"])
                current = await api.store.get(p.owner, "video_index", "1001")
                if not await api.store.scan(*index.QUEUE) and note["status"] not in index.ACTIVE:
                    break
                await asyncio.sleep(0.05)
        assert current["status"] == "READY" and current["completed"] == 1
        assert note["status"] == "READY" and note["calls"]
        assert all(call["state"] == "COMMITTED" for call in note["calls"].values())
        assert await api.store.get(p.owner, "notes_document", job["jobId"])
        assert len(await api.store.scan(p.owner, LEASES)) == 2
    finally:
        if pooled:
            await worker.close()
        await api.close()
