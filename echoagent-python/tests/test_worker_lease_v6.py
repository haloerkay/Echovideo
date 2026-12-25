"""Exercise the real Store lock and transaction boundary with a deterministic clock."""

import asyncio
import os
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, replace

import pytest
import test_memory_vectors_v5

from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.service import Service
from echoagent.store import Store, Tx
from echoagent.worker_lease import LEASES, WorkerLeases

JOB = ("tenant:user", "feedback", "job-1")
# Reuse the local-only database launcher. ECHO_TEST_MEMORY_MYSQL_HOME selects
# a fresh, temporary MySQL for this restart case instead of a file-backed SQLite.
lease_database = test_memory_vectors_v5.persistent_database


@dataclass
class Clock:
    now: float = 1000

    def __call__(self):
        return self.now


@asynccontextmanager
async def opened(url="sqlite+aiosqlite:///:memory:"):
    store = Store(url)
    await store.start()
    try:
        yield store
    finally:
        await store.close()


@pytest.fixture
async def leases():
    async with opened() as store:
        yield WorkerLeases(store, True, clock=Clock())


@contextmanager
def stale():
    with pytest.raises(AgentError, match="^STALE_WORKER_LEASE$") as exc:
        yield
    assert exc.value.status == 409


async def publish(leases, lease, result):
    async with leases.store.transaction() as tx:
        await leases.assert_fence(tx, lease)
        await tx.put(lease.owner, lease.kind, lease.job_id, {"result": result})


async def test_service_binds_opt_in_leases_to_its_own_store(monkeypatch):
    for name in list(os.environ):
        if name.startswith("ECHO_"):
            monkeypatch.delenv(name)
    assert not Settings.env().worker_leases
    monkeypatch.setenv("ECHO_WORKER_LEASES", "1")
    svc = Service(Settings.env())
    try:
        await svc.start()
        assert svc.leases.store is svc.store and svc.leases.enabled
        assert not await svc.store.scan(JOB[0], LEASES)
        lease = await svc.leases.claim(*JOB, "service", 10)
        await publish(svc.leases, lease, "ok")
    finally:
        await svc.close()


async def test_disabled_never_claims_or_permits_a_write(leases):
    off = WorkerLeases(leases.store)
    with pytest.raises(AgentError, match="WORKER_LEASES_DISABLED"):
        await off.claim(*JOB, "a", 2)
    assert not await off.store.scan(JOB[0], LEASES)
    lease = await leases.claim(*JOB, "a", 2)
    with pytest.raises(AgentError, match="WORKER_LEASES_DISABLED"):
        await publish(off, lease, "unauthorized")
    assert await off.store.get(*JOB) is None


async def test_one_claim_wins_even_across_wrappers_and_repeated_holder_names(leases):
    second = WorkerLeases(leases.store, True, clock=leases.clock)
    claims = await asyncio.gather(
        *(manager.claim(*JOB, holder, 3) for holder in ("a", "b", "a", "c") for manager in (leases, second))
    )
    [winner] = [lease for lease in claims if lease is not None]
    assert winner.fence_token == 1
    assert await second.claim(*JOB, winner.holder_id, 3) is None
    leases.clock.now = winner.expires_at
    claims = await asyncio.gather(leases.claim(*JOB, "x", 5), second.claim(*JOB, "y", 5))
    [next_winner] = [lease for lease in claims if lease is not None]
    assert next_winner.fence_token == 2
    await publish(second, next_winner, "winner")
    with stale():
        await publish(leases, winner, "late")
    assert await leases.store.get(*JOB) == {"result": "winner"}


async def test_renewal_preserves_inflight_claim_then_rejects_all_expired_operations(leases):
    first = await leases.claim(*JOB, "worker", 2)
    leases.clock.now += 1
    renewed = await leases.renew(first, 4)
    assert renewed == replace(first, expires_at=1005)
    leases.clock.now = first.expires_at
    assert await leases.claim(*JOB, "other", 5) is None
    await publish(leases, first, "renewed")
    leases.clock.now = renewed.expires_at
    with stale():
        await publish(leases, replace(renewed, expires_at=9999), "forged")
    with stale():
        await leases.renew(renewed, 10)
    with stale():
        await leases.release(first)
    leases.clock.now -= 1
    with stale():
        await publish(leases, renewed, "clock moved backwards")
    assert await leases.store.get(*JOB) == {"result": "renewed"}


async def test_microsecond_expiry_boundary_is_integer_in_the_store(leases):
    leases.clock.now = 1_800_000_000.123456
    first = await leases.claim(*JOB, "a", 0.000002)
    [row] = (await leases.store.scan(JOB[0], LEASES)).values()
    assert type(row["expires_us"]) is int and row["expires_us"] == 1_800_000_000_123_458
    leases.clock.now = 1_800_000_000.123457
    await publish(leases, first, "valid")
    leases.clock.now = first.expires_at
    with stale():
        await publish(leases, first, "expired")
    assert (await leases.claim(*JOB, "b", 1)).fence_token == 2


async def test_restart_retains_holder_and_high_water_mark_without_bypassing_writer_lock(lease_database):
    url = lease_database
    clock = Clock(1_800_000_000.123456)
    async with opened(url) as store:
        leases = WorkerLeases(store, True, clock=clock)
        claims = await asyncio.gather(*(leases.claim(*JOB, holder, 0.000002) for holder in ("a", "x", "y")))
        [first] = [claim for claim in claims if claim is not None]
        assert first.fence_token == 1
        [row] = (await store.scan(JOB[0], LEASES)).values()
        assert type(row["expires_us"]) is int and row["expires_us"] == 1_800_000_000_123_458
        await publish(leases, first, "first")
        with pytest.raises(AgentError, match="STORAGE_FENCED"):
            await Store(url).start()
    async with opened(url) as store:
        leases = WorkerLeases(store, True, clock=clock)
        clock.now = 1_800_000_000.123457
        assert await leases.claim(*JOB, "b", 4) is None
        clock.now = first.expires_at
        second = await leases.claim(*JOB, "b", 4)
        assert second.fence_token == 2
        with stale():
            async with store.transaction() as tx:
                await tx.put(*JOB, {"result": "late"})
                await leases.assert_fence(tx, first)
        assert await store.get(*JOB) == {"result": "first"}
        with stale():
            await leases.release(first)
        with stale():
            await leases.renew(first, 8)
        second = await leases.renew(second, 8)
        await publish(leases, second, "second")
        await leases.release(second)
        with stale():
            await publish(leases, second, "released")
    async with opened(url) as store:
        leases = WorkerLeases(store, True, clock=clock)
        third = await leases.claim(*JOB, "b", 4)
        assert third.fence_token == 3
        with stale():
            await leases.release(second)
        with stale():
            await publish(leases, second, "reused holder")
        assert await store.get(*JOB) == {"result": "second"}
        await publish(leases, third, "third")


async def test_equal_token_and_holder_cannot_cross_owner_kind_job_or_claim(leases):
    first = await leases.claim(*JOB, "same", 1)
    for field, value in (("owner", "tenant:other"), ("kind", "memory"), ("job_id", "job-2")):
        wrong = replace(first, **{field: value})
        other = await leases.claim(wrong.owner, wrong.kind, wrong.job_id, "same", 1)
        assert first.fence_token == other.fence_token
        with stale():
            await publish(leases, wrong, "wrong")
        with stale():
            await leases.release(wrong)
        await publish(leases, other, "right")
    for forged in (
        replace(first, holder_id="another"),
        replace(first, fence_token=True),
        replace(first, fence_token=2),
        replace(first, claim_id="another"),
    ):
        with stale():
            await leases.renew(forged, 4)
    await publish(leases, first, "first")


async def test_check_and_commit_share_lock_then_stale_failure_rolls_back_prior_writes(leases):
    a = await leases.claim(*JOB, "a", 5)
    started = asyncio.Event()

    async def takeover():
        started.set()
        return await leases.claim(*JOB, "b", 5)

    async with leases.store.transaction() as tx:
        await leases.assert_fence(tx, a)
        await tx.put(*JOB, {"committed": True})
        leases.clock.now = a.expires_at
        competing = asyncio.create_task(takeover())
        await started.wait()
        assert not competing.done()
    b = await competing
    assert b.fence_token == 2
    with stale():
        async with leases.store.transaction() as tx:
            await tx.put(*JOB, {"committed": False})
            await leases.assert_fence(tx, a)
    assert await leases.store.get(*JOB) == {"committed": True}
    await publish(leases, b, "new")


async def test_fence_requires_the_callers_live_store_transaction(leases):
    lease = await leases.claim(*JOB, "a", 2)
    async with opened() as foreign:
        async with foreign.transaction() as tx:
            with stale():
                await leases.assert_fence(tx, lease)
    async with leases.store.transaction() as tx:
        await leases.assert_fence(tx, lease)
    with stale():
        await leases.assert_fence(tx, lease)


async def test_reused_connection_cannot_reactivate_an_earlier_transaction(leases):
    lease = await leases.claim(*JOB, "a", 2)
    async with leases.store.transaction() as old:
        await leases.assert_fence(old, lease)
    async with leases.store.transaction() as current:
        assert old.conn is current.conn
        with stale():
            await leases.assert_fence(old, lease)
        await leases.assert_fence(current, lease)
    assert leases.store.current_tx is None


async def test_another_task_cannot_borrow_the_callers_live_transaction(leases):
    lease = await leases.claim(*JOB, "a", 2)
    async with leases.store.transaction() as tx:
        with stale():
            await asyncio.create_task(leases.assert_fence(tx, lease))
        await leases.assert_fence(tx, lease)
        await tx.put(*JOB, {"result": "writer"})
    assert await leases.store.get(*JOB) == {"result": "writer"}


async def test_cancelled_lease_updates_are_atomic(leases, monkeypatch):
    original = Tx.put

    async def interrupt(tx, *args):
        await original(tx, *args)
        raise asyncio.CancelledError

    a = await leases.claim(*JOB, "a", 1)
    with monkeypatch.context() as patch:
        patch.setattr(Tx, "put", interrupt)
        with pytest.raises(asyncio.CancelledError):
            await leases.release(a)
        assert await leases.claim(*JOB, "b", 1) is None
        with pytest.raises(asyncio.CancelledError):
            await leases.renew(a, 120)
        leases.clock.now = a.expires_at
        with pytest.raises(asyncio.CancelledError):
            await leases.claim(*JOB, "b", 5)
    b = await leases.claim(*JOB, "b", 5)
    assert b.fence_token == 2
    await publish(leases, b, "recovered")


@pytest.mark.parametrize("bad", [0, -1, True, "5", float("nan"), float("inf"), 10**400])
async def test_invalid_durations_cannot_claim_or_renew(leases, bad):
    with pytest.raises(AgentError, match="INVALID_WORKER_LEASE"):
        await leases.claim(*JOB, "a", bad)
    assert not await leases.store.scan(JOB[0], LEASES)
    lease = await leases.claim(*JOB, "a", 1)
    with pytest.raises(AgentError, match="INVALID_WORKER_LEASE"):
        await leases.renew(lease, bad)
    await publish(leases, lease, "intact")
