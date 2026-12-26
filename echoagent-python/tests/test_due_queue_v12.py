"""R12 due-index scheduling, crash atomicity, migration and bounded discovery."""

import asyncio
import statistics
import time
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest
import test_storage_pooled_v9
from sqlalchemy import delete, insert, inspect, text, update

from echoagent import memory_queue, storage_migration, telemetry, worker_runtime
from echoagent import storage_due as due
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.service import Service
from echoagent.storage_relational import RelationalTx
from echoagent.store import Store, Tx, docs
from echoagent.video import index, notes, production
from echoagent.video.bridge import video

PAST = "2000-01-01T08:00:00+08:00"
FUTURE = "2099-12-01T00:00:00.123456Z"
private_database = test_storage_pooled_v9.private_database


@asynccontextmanager
async def opened(url=Settings.database, **options):
    store = Store(url, normalized=True, **options)
    await store.start()
    try:
        yield store
    finally:
        await store.close()


def sqlite(path):
    return "sqlite+aiosqlite:///" + path.as_posix()


@pytest.mark.parametrize("value", [None, "not a date", "2020-01-01", 1.5, {}, []])
def test_invalid_schedule_is_visible_for_quarantine(value):
    assert due.micros(value) == 0


def test_microsecond_boundaries_use_absolute_time():
    assert due.micros(PAST) == 946684800000000
    assert due.micros(FUTURE) % 1_000_000 == 123456
    assert due.micros("1969-12-31T23:59:59.999999Z") == -1


@pytest.mark.parametrize("limit", [0, -1, 257, 10**6])
async def test_consumer_cannot_request_unbounded_page(limit):
    async with opened() as store:
        with pytest.raises(ValueError):
            await store.due("_", "active", limit=limit)


@pytest.mark.parametrize("queue", sorted(due.SCOPES))
async def test_marker_and_projection_rollback_together(queue):
    async with opened() as store:
        partition = due.SCOPES[queue]
        key = (partition, queue, "k")
        body = {
            "owner": "tenant:one",
            "created": PAST,
            "next": PAST,
            "deadline": PAST,
            "after": PAST,
            "attempts": 0,
        }
        with pytest.raises(RuntimeError):
            async with store.transaction() as tx:
                await tx.put(*key, body)
                assert (await due.page(tx, partition, queue, due.MAX_US, 1))[0] == {"k": body}
                raise RuntimeError
        assert not await store.due(partition, queue)
        assert not await store.get(*key)
        await store.put("not-the-queue", queue, "k", {"owner": "other"})
        await store.put(*key, body)
        with pytest.raises(RuntimeError):
            async with store.transaction() as tx:
                await tx.delete(*key)
                raise RuntimeError
        assert await store.due(partition, queue) == {"k": body}
        await store.delete(*key)
        assert not await store.due(partition, queue)
        assert await store.get("not-the-queue", queue, "k") == {"owner": "other"}


async def test_dispatch_is_separate_from_deadlines_and_recovery_pages_are_complete():
    async with opened() as store:
        async with store.transaction() as tx:
            for n in range(131):
                await tx.put("_", "active", f"r{n:03d}", dict(owner="one", deadline=FUTURE, paused=n == 0))
            await tx.put("_", "active", "expired", dict(owner="two", deadline=PAST, paused=True))
            assert len(await tx.queue_owners("_", "active", 3)) == 3
        assert list(await store.due("_", "active")) == ["expired"]
        assert [k async for k, _ in store.pending_runs()] == ["expired", *(f"r{n:03d}" for n in range(131))]
        pages = [list(await store.due("_", "active", ready=True, limit=64, rotate=True)) for _ in range(4)]
        assert [len(items) for items in pages] == [64, 64, 2, 64]
        assert len(set(sum(pages[:3], []))) == 130
        assert pages[3] == pages[0]
        await store.put("_", "active", "r000", dict(owner="one", deadline=FUTURE))
        assert list(await store.due("_", "active", ready=True, limit=1)) == ["r000"]
        await store.delete("_", "active", "r000")
        assert list(await store.due("_", "active", ready=True, limit=1)) == ["r001"]


@pytest.mark.parametrize("count", [3, 4, 5])
async def test_claim_contention_cannot_permanently_hide_later_jobs(count):
    async with opened() as store:
        for n in range(count):
            await store.put("_", "memory_pending", str(n), dict(owner="u", created=PAST))
        pages = [await store.due("_", "memory_pending", limit=2, rotate=True) for _ in range(4)]
        assert all(1 <= len(page) <= 2 for page in pages)
        assert set().union(*pages) == {str(i) for i in range(count)}


async def test_due_boundaries_and_invalid_trace_is_drained():
    svc = Service(Settings(storage_normalized=True))
    await svc.store.start()
    try:
        async with svc.store.transaction() as tx:
            for n in [3, 1, 2]:
                await tx.put(*telemetry.OUTBOX, str(n), dict(owner="u", next=FUTURE, attempts=0))
            cut = due.micros(FUTURE)
            assert await due.page(tx, *telemetry.OUTBOX, cut - 1, 2) == ({}, None)
            batch, cursor = await due.page(tx, *telemetry.OUTBOX, cut, 2)
            assert list(batch) == ["1", "2"]
            assert list((await due.page(tx, *telemetry.OUTBOX, cut, 2, after=cursor))[0]) == ["3"]
            await tx.put(*telemetry.OUTBOX, "bad", {"next": FUTURE})
            await tx.put(*telemetry.OUTBOX, "null", None)
        await telemetry.flush(svc)
        assert set(await svc.store.scan(*telemetry.DEAD)) == {"bad", "null"}
        assert set(await svc.store.scan(*telemetry.OUTBOX)) == {"1", "2", "3"}
        assert await svc.store.due(*telemetry.OUTBOX) == {}
    finally:
        await svc.close()


@pytest.mark.parametrize("marker_first", [True, False])
@pytest.mark.parametrize("kind", ["transcript", "notes"])
async def test_video_due_recomputed_from_authoritative_job(marker_first, kind):
    async with opened() as store:
        if kind == "transcript":
            marker, job = production.ACTIVE, production.WORK
            schedule = "leaseUntil"
        else:
            marker, job = notes.ACTIVE, ("u", "notes_job")
            schedule = "nextAttemptAt"
        updates = [
            (*marker, "j", {"owner": job[0]}),
            (*job, "j", {"status": "QUEUED", "deadline": FUTURE, schedule: FUTURE}),
        ]
        for row in updates if marker_first else reversed(updates):
            await store.put(*row)
        assert not await store.due(*marker)
        await store.put(*job, "j", {"status": "QUEUED", "deadline": FUTURE, schedule: PAST})
        assert "j" in await store.due(*marker)
        await store.delete(*marker, "j")
        await store.put(*job, "j", {"status": "READY"})
        assert not await store.due(*marker)


async def test_no_full_scans_in_live_consumers_and_admission(monkeypatch):
    svc = Service(Settings(storage_normalized=True, worker_leases=True))

    async def forbidden(*args):
        pytest.fail("normalized poller fell back to namespace scan")

    monkeypatch.setattr(RelationalTx, "scan", forbidden)
    monkeypatch.setattr(svc.store, "scan", forbidden)
    await svc.store.start()
    try:
        user = await svc.bridge.principal("demo")
        row, _ = await svc.ledger.admit(user, {"message": "你好"}, None)
        rid = row["snapshot"]["runId"]
        claim = AsyncMock()
        monkeypatch.setattr(worker_runtime, "run_claimed", claim)
        await worker_runtime.tick(svc, 0)
        await asyncio.gather(*list(svc.inflight.values()))
        claim.assert_awaited_once_with(svc, user.owner, rid)
        v = video(svc)
        await index.poll_indexes(svc)
        await notes.poll_notes(v)
        await production.poll_transcripts(v)
        await telemetry.flush(svc)
        assert not await memory_queue.drain(svc.store)
        await svc.store.put("_", "active", rid, dict(owner=user.owner, deadline=PAST, paused=True))
        watch = asyncio.create_task(svc.expire())
        try:
            async with asyncio.timeout(5):
                while await svc.store.get("_", "active", rid):
                    await asyncio.sleep(0.05)
            assert (await svc.store.get(user.owner, "runs", rid))["snapshot"][
                "errorCode"
            ] == "DEADLINE_EXCEEDED"
        finally:
            watch.cancel()
            await asyncio.gather(watch, return_exceptions=True)
    finally:
        await svc.close()


@pytest.mark.parametrize("damage", ["missing", "extra", "owner", "deadline", "lane"])
async def test_migration_detects_orphan_or_mutated_schedule(tmp_path, damage):
    src = sqlite(tmp_path / "source.db")
    dst = sqlite(tmp_path / "target.db")
    svc = Service(Settings(database=src))
    await svc.start()
    try:
        p = await svc.bridge.principal("demo")
        row, _ = await svc.ledger.admit(p, {"message": "hello"}, None)
        await svc.store.put(*telemetry.OUTBOX, "t", dict(owner=p.owner, next=FUTURE, attempts=1))
        await svc.store.put("_", "memory_pending", "m", dict(owner=p.owner, created=PAST))
        await svc.store.put(*notes.ACTIVE, "n", dict(owner=p.owner))
        await svc.store.put(
            p.owner, "notes_job", "n", dict(status="QUEUED", deadline=FUTURE, nextAttemptAt=FUTURE)
        )
        assert row["snapshot"]["status"] == "QUEUED"
    finally:
        await svc.close()
    report = await storage_migration.run("migrate", src, dst)
    assert report["due_entries"] == 5
    assert await storage_migration.run("verify", src, dst) == report
    assert (await storage_migration.run("rollback-check", src, dst))["rollback_safe"]
    q = due.queue
    async with opened(dst) as store:
        async with store.transaction() as tx:
            changes = {
                "missing": delete(q).where(q.c.queue == "run_ready"),
                "extra": insert(q).values(queue="active", item_id="fake", owner="x", due_at_us=0),
                "owner": update(q).where(q.c.queue == "notes_active").values(owner="other"),
                "deadline": update(q).where(q.c.queue == "active").values(due_at_us=0),
                "lane": update(q).where(q.c.queue == "trace_outbox").values(queue="object_gc"),
            }
            await tx.execute(changes[damage])
    for action in ("verify", "rollback-check", "migrate"):
        with pytest.raises(AgentError, match="STORAGE_RECONCILIATION_FAILED"):
            await storage_migration.run(action, src, dst)


async def test_default_profile_never_creates_or_uses_derived_table(tmp_path):
    store = Store(sqlite(tmp_path / "legacy.db"))
    await store.start()
    try:
        assert await store.conn.run_sync(lambda conn: inspect(conn).get_table_names()) == [docs.name]
        await store.put("_", "active", "a", dict(owner="p", deadline=FUTURE))
        assert await store.due("_", "active") == await store.scan("_", "active")
    finally:
        await store.close()


@pytest.mark.parametrize("damage", ["erase", "change"])
async def test_unpublished_nonempty_index_is_not_a_cold_start(tmp_path, damage):
    url = sqlite(tmp_path / "missing-version.db")
    async with opened(url) as store:
        await store.put("_", "active", "a", dict(owner="user", deadline=PAST))
        async with store.transaction() as tx:
            q = due.queue
            stmt = delete(q) if damage == "erase" else update(q).values(due_at_us=12)
            await tx.execute(stmt.where(q.c.queue == "_version"))
            assert not await due.published(tx)
    for existing in (False, True):
        with pytest.raises(AgentError, match="STORAGE_PROFILE_MISMATCH"):
            await Store(url, normalized=True).start(existing=existing)


async def test_pre_r12_rebuild_index_and_reopen_idempotently(tmp_path):
    url = sqlite(tmp_path / "old.db")
    async with opened(url) as store:
        async with store.transaction() as tx:
            await tx.execute(text("DROP TABLE echo_due_queue_v2"))
            await tx.execute(
                insert(docs),
                [
                    dict(
                        owner="_", namespace="memory_pending", name=str(i), body=dict(owner="u", created=PAST)
                    )
                    for i in range(259)
                ],
            )
    with pytest.raises(AgentError, match="STORAGE_PROFILE_MISMATCH"):
        await Store(url, normalized=True).start(existing=True)
    for _ in range(2):
        async with opened(url) as store:
            seen = set()
            for _ in range(3):
                seen.update(await store.due("_", "memory_pending", limit=128, rotate=True))
            assert len(seen) == 259


async def test_due_range_plan_on_2048_entries(private_database, monkeypatch):
    # Enable ECHO_TEST_STORAGE_MYSQL_HOME to run the same real query in an isolated MySQL pool.
    mysql = private_database != Settings.database
    async with opened(private_database, pooled=mysql) as store:
        count = 2048
        entries = [
            dict(
                owner="_",
                namespace="trace_outbox",
                name=f"r{i:04d}",
                body=dict(owner="tenant", attempts=0, next=PAST if i < 16 else FUTURE),
            )
            for i in range(count)
        ]
        async with store.transaction() as tx:
            await tx.execute(insert(docs), entries)
            rows = []
            for entry in entries:
                rows.extend(await due.project(tx, "_", entry["namespace"], entry["name"], entry["body"]))
            await tx.execute(insert(due.queue), rows)
        captured = []
        real_execute = Tx.execute

        async def capture(tx, statement, parameters=None):
            if getattr(statement, "is_select", False) and "echo_due_queue_v2" in str(statement):
                captured.append(statement)
            return await real_execute(tx, statement, parameters)

        with monkeypatch.context() as mp:
            mp.setattr(Tx, "execute", capture)
            assert len(await store.due(*telemetry.OUTBOX, limit=16)) == 16
        assert len(captured) == 1
        statement = str(
            captured[0].compile(dialect=store.engine.dialect, compile_kwargs={"literal_binds": True})
        )
        async with store.transaction() as tx:
            plan = (
                await tx.execute(text(("EXPLAIN " if mysql else "EXPLAIN QUERY PLAN ") + statement))
            ).all()
        if mysql:
            assert any(r._mapping["key"] == "ix_echo_queue_due" for r in plan)
        else:
            assert any("COVERING INDEX" in r.detail and "due_at_us" in r.detail for r in plan)
        timings = []
        for read, n in ((store.scan, count), (store.due, 16)):
            times = []
            for _ in range(11):
                start = time.perf_counter()
                result = await read(*telemetry.OUTBOX)
                times.append(1000 * (time.perf_counter() - start))
                assert len(result) == n
            timings.append(round(statistics.median(times), 3))
        print(
            f"queue[{store.engine.dialect.name}] rows={count}->16 scan_ms={timings[0]} due_ms={timings[1]} samples=11"
        )
