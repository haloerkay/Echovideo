"""The default profile is single-writer. Live tests use only a transient isolated server."""

import asyncio
import os
import secrets
from contextlib import ExitStack, asynccontextmanager
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import event as sql_event
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from echoagent import storage_pooled
from echoagent.config import Settings
from echoagent.contracts import AgentError, Principal
from echoagent.ledger import Ledger, event
from echoagent.store import Store
from echoagent.worker_lease import WorkerLeases

MYSQL = "mysql+asyncmy://localhost/echo"
ASK = {"message": "视频1001昨天有多少条弹幕？"}
P = Principal("test", "owner", "demo")


@pytest.mark.parametrize(
    "url, normalized, pooled",
    [
        ("sqlite+aiosqlite://", True, True),
        ("mysql+asyncmy://localhost", True, True),
        (MYSQL, False, True),
        ("mysql+aiomysql://localhost/example", True, True),
        (MYSQL, 1, True),
        (MYSQL, True, 1),
    ],
)
def test_reject_incompatible_profiles_before_opening_socket(url, normalized, pooled):
    with pytest.raises(ValueError, match="Pooled storage"):
        Store(url, normalized=normalized, pooled=pooled)


def conflict(code):
    return OperationalError(None, None, Exception(code, "isolated conflict"))


@pytest.mark.parametrize(
    "code,pooled,commit,retries,ok",
    [
        (1213, True, False, 3, True),
        (1205, True, False, 3, True),
        (1213, True, False, 3, False),
        (1205, True, False, 3, False),
        (1213, False, False, 1, False),
        (1205, False, False, 1, False),
        (1213, True, True, 1, False),
        (1205, True, True, 1, False),
        (2006, True, False, 1, False),
        (2013, True, False, 1, False),
    ],
)
async def test_retry_only_short_local_transactions_before_commit(
    code, pooled, commit, retries, ok, monkeypatch
):
    store = Store(MYSQL, normalized=True, pooled=pooled)
    calls = []

    @asynccontextmanager
    async def transaction():
        yield object()
        if commit:
            raise conflict(code)

    async def work(tx):
        calls.append(tx)
        if not commit and (not ok or len(calls) < 3):
            raise conflict(code)
        return 123

    monkeypatch.setattr(store, "transaction", transaction)
    try:
        if ok:
            assert await store.run_local(work) == 123
        else:
            with pytest.raises(OperationalError):
                await store.run_local(work)
        assert len(set(calls)) == retries
    finally:
        await store.close()


@pytest.mark.parametrize("normalized", [True, False])
async def test_owner_and_fence_callbacks_share_original_task(normalized):
    store = Store(Settings.database, normalized=normalized)
    await store.start()
    hooks = []

    async def lock(tx):
        assert store.owns(tx)
        await tx.guard_owner(P.owner)
        hooks.append(tx)

    async def prevent(tx):
        assert tx is hooks[-1] and store.owns(tx)
        assert await tx.get(P.owner, "jobs", "id") == {"x": 1}
        raise AgentError("STALE_WORKER_LEASE", 409)

    store.before_begin = lock
    store.before_commit = prevent
    try:
        assert await store.get(P.owner, "jobs", "id") is None
        with pytest.raises(AgentError, match="STALE_WORKER_LEASE"):
            await store.put(P.owner, "jobs", "id", {"x": 1})
        assert await store.get(P.owner, "jobs", "id") is None
        assert store.current_tx is None
        assert len(hooks) == 3 and all(not store.owns(t) for t in hooks)
    finally:
        await store.close()


async def test_rollback_hooks_bound_to_the_failed_admission():
    store = Store(Settings.database, normalized=True)
    await store.start()
    undone = []
    try:
        async with store.transaction() as tx:
            tx.on_rollback(lambda: undone.append(0))
        with pytest.raises(AgentError, match="INVALID_TRANSACTION"):
            tx.on_rollback(lambda: undone.append(3))
        with pytest.raises(asyncio.CancelledError):
            async with store.transaction() as tx:
                tx.on_rollback(lambda: undone.append(1))
                tx.on_rollback(lambda: undone.append(2))
                await tx.put(P.owner, "worker_routes", "job", {"owner": P.owner})
                raise asyncio.CancelledError
        assert undone == [2, 1]
        assert not await store.scan(P.owner, "worker_routes")
    finally:
        await store.close()


@pytest.mark.parametrize("timeout,delay", [(0, 0.25), (6, 2.0), (28800, 30)])
async def test_lost_control_is_never_reacquired(monkeypatch, timeout, delay):
    member = storage_pooled.Member("test", 5, timeout)
    wait = AsyncMock()
    probe = AsyncMock(side_effect=[True, conflict(2013)])
    monkeypatch.setattr(storage_pooled, "_probe", probe)
    monkeypatch.setattr(asyncio, "sleep", wait)
    await storage_pooled.keepalive(None, member)
    assert probe.await_count == 2
    assert [c.args[0] for c in wait.await_args_list] == [delay, delay]


async def test_unavailable_control_cleanup_does_not_hide_work_failure():
    conn = AsyncMock(closed=False, invalidated=False)
    conn.execute.side_effect = conflict(2013)
    try:
        raise AgentError("OPERATION_RESULT_UNKNOWN", 409)
    except AgentError as error:
        await storage_pooled.shutdown(conn, storage_pooled.Member("test", 5, 28800), None)
        assert error.code == "OPERATION_RESULT_UNKNOWN"
    conn.close.assert_awaited_once()


@pytest.fixture
def private_database(monkeypatch):
    home = os.environ.get("ECHO_TEST_STORAGE_MYSQL_HOME")
    if not home:
        yield Settings.database
        return
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from sessioncheck import check

    with TemporaryDirectory(prefix="echo-pool-v9-") as tmp, ExitStack() as stack:
        password = secrets.token_hex(24)
        with patch.object(check, "secrets") as source:
            source.token_hex.side_effect = (password, secrets.token_hex(24), secrets.token_hex(24))
            port, _, sql = stack.enter_context(check.mysql(Path(home).resolve(), Path(tmp).resolve()))
        assert not sql("SHOW TABLES")
        yield f"mysql+asyncmy://fixture:{password}@127.0.0.1:{port}/bridgecheck"
        if "echo_row_locks_v2" in sql("SHOW TABLES"):
            assert sql("SELECT COUNT(*) FROM echo_row_locks_v2 WHERE name LIKE 'echo.pool.%'") == "0"
            assert not sql(
                "SELECT run_id FROM echo_events_v2 WHERE is_done=1 GROUP BY run_id HAVING COUNT(*)>1"
            )
    assert not Path(tmp).exists()


async def exercise_parallel_connections(a, b):
    # Even while A holds the owner, two other owners can progress on their own connections.
    async with a.transaction() as tx:
        await tx.guard_owner(P.owner)
        active = (await tx.execute(text("SELECT CONNECTION_ID()"))).scalar_one()
        assert active != a.member.connection_id and a.owns(tx) and not b.owns(tx)
        with pytest.raises(AgentError, match="INVALID_TRANSACTION"):
            await a.get(P.owner, "runs", "nested")
        now = await tx.now_us()
        await tx.execute(text("SET SESSION time_zone='+08:00'"))
        assert 0 <= await tx.now_us() - now < 5_000_000
        await tx.execute(text("SET SESSION time_zone='+00:00'"))

        async def other():
            assert a.current_tx is None
            async with a.transaction() as t:
                assert t is not tx and t.conn is not tx.conn and a.owns(t)
                await t.put("other", "queue", "k", {"ok": True})

        async with asyncio.timeout(5):
            await asyncio.gather(other(), b.put("third", "queue", "k", {"ok": True}))
        waiter = asyncio.create_task(b.put(P.owner, "queue", "k", {"ok": True}))
        await asyncio.sleep(0.05)
        assert not waiter.done()
        with pytest.raises(AgentError, match="STORAGE_LOCK_ORDER"):
            await tx.guard_owner("someone-else")
    await asyncio.wait_for(waiter, 5)
    assert not a.owns(tx)
    assert await b.get("other", "queue", "k") == {"ok": True}


async def exercise_idle_timeout(url):
    store = Store(url, normalized=True, pooled=True)

    def set_idle_timeout(conn, record):
        cursor = conn.cursor()
        try:
            cursor.execute("SET SESSION wait_timeout=1")
        finally:
            cursor.close()

    sql_event.listen(store.engine.sync_engine, "connect", set_idle_timeout)
    real_probe = storage_pooled._probe
    probes = []

    async def simulate_loss(conn, member):
        if conn is store.conn:
            probes.append(member.connection_id)
            if len(probes) == 5:
                await conn.scalar(text("SELECT RELEASE_LOCK(:name)"), {"name": member.name})
        return await real_probe(conn, member)

    with patch.object(storage_pooled, "_probe", simulate_loss):
        await store.start()
        try:
            assert store.member.idle_timeout == 1
            await asyncio.wait_for(asyncio.shield(store._keepalive), 5)
            assert probes == [store.member.connection_id] * 5
            with pytest.raises(AgentError, match="STORAGE_FENCED"):
                await store.put(P.owner, "queue", "late", {})
        finally:
            await store.close()


async def test_legacy_preflight_preserves_source(private_database):
    legacy = Store(private_database)
    await legacy.start()
    try:
        await legacy.put(P.owner, "runs", "r1", {"legacy": True})
        if legacy.mysql:
            await legacy.close()
            with pytest.raises(AgentError, match="STORAGE_MIGRATION_REQUIRED"):
                await Store(private_database, normalized=True, pooled=True).start()
            legacy = Store(private_database)
            await legacy.start()
            async with legacy.transaction() as tx:
                assert list((await tx.execute(text("SHOW TABLES"))).scalars()) == ["echo_documents_v1"]
        else:
            legacy.normalized = True
            with pytest.raises(AgentError, match="STORAGE_MIGRATION_REQUIRED"):
                await legacy._schema(existing=False, preflight=True)
        assert await legacy.get(P.owner, "runs", "r1") == {"legacy": True}
    finally:
        await legacy.close()


async def exercise_work_indexes(a, b):
    for owner, ns in [
        ("_", "memory_pending"),
        ("_", "video_index_pending"),
        ("_", "trace_outbox"),
        ("video-workers", "notes_active"),
    ]:
        async with a.transaction() as tx:
            await tx.put(P.owner, "worker_routes", "job", {"owner": P.owner})
            await tx.put(owner, ns, "job", {"owner": P.owner})
        async with b.transaction() as tx:
            assert await tx.get_many(owner, ns, ["job"]) == {"job": {"owner": P.owner}}
            await tx.delete(P.owner, "worker_routes", "job")
            await tx.delete(owner, ns, "job")
    async with a.transaction() as tx:
        await tx.guard_owner(P.owner)
        await tx.put("video-workers", "transcription", "u", {"status": "READY"})
        await tx.put("video:" + "a" * 64, "transcript", "u", {"value": 1})
        await tx.put(P.owner, "video_cache", "u", {"value": 1})
        assert await tx.get(P.owner, "worker_leases", "u") is None
    async with a.transaction() as tx:
        await tx.scan("_", "active")
        with pytest.raises(AgentError, match="STORAGE_LOCK_ORDER"):
            await tx.get(P.owner, "worker_routes", "u")


async def exercise_lock_timeout(a, b):
    rolled_back = asyncio.Event()
    calls = []

    async def local(tx):
        calls.append(tx)
        await tx.execute(text("SET SESSION innodb_lock_wait_timeout=1"))
        tx.on_rollback(rolled_back.set)
        await tx.guard_owner(P.owner)
        await tx.execute(text("SET SESSION innodb_lock_wait_timeout=DEFAULT"))
        return 42

    async with a.transaction() as tx:
        await tx.guard_owner(P.owner)
        waiter = asyncio.create_task(b.run_local(local))
        await asyncio.wait_for(rolled_back.wait(), timeout=5)
    assert await asyncio.wait_for(waiter, timeout=5) == 42
    assert len(set(calls)) == 2


async def exercise_fence(a, b):
    def no_local_clock():
        raise AssertionError("pooled leases require DB time")

    one = WorkerLeases(a, True, clock=no_local_clock)
    two = WorkerLeases(b, True, clock=no_local_clock)
    args = P.owner, "notes", "task"
    leases = await asyncio.gather(
        *(worker.claim(*args, str(i), 3) for i, worker in enumerate([one, two] * 4))
    )
    (winner,) = [v for v in leases if v]
    await one.release(winner)
    newer = await two.claim(*args, "replacement", 3)
    assert newer.fence_token == winner.fence_token + 1

    async def fence(tx):
        await one.assert_fence(tx, winner)

    a.before_commit = fence
    try:
        with pytest.raises(AgentError, match="STALE_WORKER_LEASE") as exc:
            await a.put(P.owner, "jobs", "task", {"phase": "LATE"})
        assert exc.value.status == 409
        assert await b.get(P.owner, "jobs", "task") is None
    finally:
        a.before_commit = None
    await two.release(newer)


async def exercise_ledger(a, b):
    ledgers = [Ledger(store, Settings()) for store in [a, b]]
    results = await asyncio.gather(*(ledger.admit(P, dict(ASK), "single") for ledger in ledgers * 8))
    assert sum(fresh for _, fresh in results) == 1
    (rid,) = {row["snapshot"]["runId"] for row, _ in results}
    sid = results[0][0]["snapshot"]["sessionId"]
    with pytest.raises(AgentError, match="IDEMPOTENCY_CONFLICT"):
        await ledgers[0].admit(P, {"message": "different"}, "single")
    stale = await a.get(P.owner, "runs", rid)
    changed = deepcopy(stale)
    event(changed, "PROGRESS", {"stage": "ok"})
    if a.pooled:
        async with a.transaction() as tx:
            await tx.guard_owner("different")
            await asyncio.create_task(a.put(P.owner, "runs", rid, changed))
    else:
        await a.put(P.owner, "runs", rid, changed)
    assert changed.version == 2
    with pytest.raises(AgentError, match="STORAGE_VERSION_CONFLICT") as exc:
        await a.put(P.owner, "runs", rid, stale)
    assert exc.value.status == 409
    body = dict(ASK, sessionId=sid)
    await asyncio.gather(*(ledger.admit(P, dict(body), f"next-{i}") for i, ledger in enumerate(ledgers * 3)))
    order = (await a.get(P.owner, "sessions", sid))["runs"]
    assert len(order) == 7
    await asyncio.gather(*(ledger.stop(P.owner, order[-1], cancel=True) for ledger in ledgers * 3))
    rows = await b.scan(P.owner, "runs")
    for i, key in enumerate(order, 1):
        row = rows[key]
        assert row["snapshot"]["turnSeq"] == i and row["snapshot"]["status"] == "CANCELLED"
        assert [v["sequence"] for v in row["events"]] == list(range(1, len(row["events"]) + 1))
        assert sum(v["type"] == "DONE" for v in row["events"]) == 1


async def test_parallel_admission_fence_and_exclusive_rollback(private_database):
    pooled = private_database != Settings.database
    a = Store(private_database, normalized=True, pooled=pooled)
    b = Store(private_database, normalized=True, pooled=True) if pooled else a
    stores = {a, b}
    try:
        await asyncio.gather(*(x.start() for x in stores))
        await a.put("_", "schema", "site", {"site": "test"})
        if pooled:
            with pytest.raises(AgentError, match="STORAGE_FENCED"):
                await Store(private_database, normalized=True).start()
            with pytest.raises(AgentError, match="STORAGE_FENCED"):
                await Store(private_database, normalized=True, pooled=True, cohort="incompatible").start()
            await exercise_parallel_connections(a, b)
            await exercise_idle_timeout(private_database)
            await exercise_work_indexes(a, b)
            await exercise_lock_timeout(a, b)
            await exercise_fence(a, b)
        await exercise_ledger(a, b)
        if pooled:
            await a.conn.scalar(text("SELECT RELEASE_LOCK(:name)"), {"name": a.member.name})
            await a.conn.commit()
            with pytest.raises(AgentError, match="STORAGE_FENCED"):
                await a.get(P.owner, "queue", "k")
            assert await b.get(P.owner, "queue", "k") == {"ok": True}
    finally:
        await asyncio.gather(*(x.close() for x in stores))
    if pooled:
        single = Store(private_database, normalized=True)
        await single.start()
        try:
            assert len(await single.scan(P.owner, "runs")) == 7
            with pytest.raises(AgentError, match="STORAGE_FENCED"):
                await Store(private_database, normalized=True, pooled=True).start()
        finally:
            await single.close()
        stores = [Store(private_database, normalized=True, pooled=True, cohort=name) for name in ("x", "y")]
        try:
            outcomes = await asyncio.gather(*(x.start() for x in stores), return_exceptions=True)
            assert outcomes.count(None) == 1
            (rejected,) = [x for x in outcomes if x is not None]
            assert isinstance(rejected, AgentError) and rejected.code == "STORAGE_FENCED"
        finally:
            await asyncio.gather(*(x.close() for x in stores))
