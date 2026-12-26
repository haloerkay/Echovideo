"""Opt-in job leases with a transaction-local write fence.

Complete remote work outside the transaction. In a short store.transaction(),
await leases.assert_fence(tx, lease) immediately before writing via that same
tx. A later claim cannot interleave between the check and commit.
"""

import asyncio
import time
from contextlib import asynccontextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, replace
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError

from .contracts import AgentError
from .ledger import fingerprint
from .store import Store, Tx

LEASES = "worker_leases"
MICROS = 1_000_000
MAX_TIME = 2**63 - 1


@dataclass(frozen=True)
class Lease:
    owner: str
    kind: str
    job_id: str
    holder_id: str
    fence_token: int
    claim_id: str
    expires_at: float


def _key(owner, kind, job_id, holder_id):
    if (
        not all(isinstance(s, str) and s.strip() for s in (owner, kind, job_id, holder_id))
        or len(owner) > 200
    ):
        raise AgentError("INVALID_WORKER_LEASE")
    return fingerprint([owner, kind, job_id])


def _micros(value):
    # Use integers in JSON so a MySQL round trip cannot move the expiry boundary.
    if type(value) not in (int, float) or not 0 <= value < MAX_TIME // MICROS:
        raise AgentError("INVALID_WORKER_LEASE")
    return round(value * MICROS)


def _deadline(now, ttl_s):
    expiry = now + _micros(ttl_s)
    if not now < expiry <= MAX_TIME:
        raise AgentError("INVALID_WORKER_LEASE")
    return expiry


class WorkerLeases:
    def __init__(self, store: Store, enabled=False, *, clock=time.time):
        self.store = store
        self.enabled = enabled
        self.clock = clock
        self._last_time = 0
        self.holder = uuid4().hex
        self.held = ContextVar("worker_claims", default=())

    def _require_enabled(self):
        if not self.enabled:
            raise AgentError("WORKER_LEASES_DISABLED", 409)

    async def _now(self, tx):
        if self.store.pooled:
            return await tx.now_us()
        # Persist Unix seconds across restarts. A local backwards adjustment
        # must not revive a lease already observed to have expired.
        self._last_time = max(self._last_time, _micros(self.clock()))
        return self._last_time

    async def claim(self, owner, kind, job_id, holder_id, ttl_s) -> Lease | None:
        """Return None on contention, including a duplicate from the same holder."""
        self._require_enabled()
        key = _key(owner, kind, job_id, holder_id)
        async with self.store.transaction() as tx:
            row = await tx.get(owner, LEASES, key)
            now = await self._now(tx)
            expiry = _deadline(now, ttl_s)
            token = 1
            if row is not None:
                if (
                    not isinstance(row, dict)
                    or type(row.get("fence_token")) is not int
                    or row["fence_token"] < 1
                ):
                    raise AgentError("STALE_WORKER_LEASE", 409)
                if row.keys() != {"fence_token"}:
                    if type(row.get("expires_us")) is not int:
                        raise AgentError("STALE_WORKER_LEASE", 409)
                    if row["expires_us"] > now:
                        return None
                token = row["fence_token"] + 1
            # Equal holder names and token numbers can occur on independent jobs.
            claim_id = uuid4().hex
            await tx.put(
                owner,
                LEASES,
                key,
                dict(holder_id=holder_id, fence_token=token, claim_id=claim_id, expires_us=expiry),
            )
            return Lease(owner, kind, job_id, holder_id, token, claim_id, expiry / MICROS)

    async def _current(self, tx, lease):
        self._require_enabled()
        if (
            not isinstance(tx, Tx)
            or not self.store.owns(tx)
            or not isinstance(lease, Lease)
            or type(lease.fence_token) is not int
        ):
            raise AgentError("STALE_WORKER_LEASE", 409)
        key = _key(lease.owner, lease.kind, lease.job_id, lease.holder_id)
        row = await tx.get(lease.owner, LEASES, key)
        now = await self._now(tx)
        if (
            not isinstance(row, dict)
            or type(row.get("fence_token")) is not int
            or row["fence_token"] != lease.fence_token
            or row.get("claim_id") != lease.claim_id
            or row.get("holder_id") != lease.holder_id
            or type(row.get("expires_us")) is not int
            or row["expires_us"] <= now
        ):
            raise AgentError("STALE_WORKER_LEASE", 409)
        return key, row, now

    async def assert_fence(self, tx: Tx, lease: Lease) -> None:
        """Check the stored deadline, including any renewal of this exact claim."""
        await self._current(tx, lease)

    async def renew(self, lease: Lease, ttl_s) -> Lease:
        self._require_enabled()
        async with self.store.transaction() as tx:
            key, row, now = await self._current(tx, lease)
            row["expires_us"] = _deadline(now, ttl_s)
            await tx.put(lease.owner, LEASES, key, row)
            return replace(lease, expires_at=row["expires_us"] / MICROS)

    async def release(self, lease: Lease) -> None:
        self._require_enabled()
        async with self.store.transaction() as tx:
            key, _, _ = await self._current(tx, lease)
            # Keep the high-water mark across release, restart and holder reuse.
            await tx.put(lease.owner, LEASES, key, {"fence_token": lease.fence_token})

    async def lock_owner(self, tx):
        for owner in sorted({lease.owner for lease in self.held.get()}):
            await tx.guard_owner(owner)

    async def fence_writes(self, tx):
        # Child tasks inherit every enclosing claim. In particular a waiting
        # feedback stage must still own both the job and its parent run.
        for lease in self.held.get():
            await self.assert_fence(tx, lease)

    async def _pulse(self, lease, ttl, worker):
        try:
            while True:
                await asyncio.sleep(ttl / 3)
                await self.renew(lease, ttl)
        except Exception:
            # A transport failure also leaves ownership uncertain. Stop issuing
            # work. The commit hook independently rejects a stale result.
            worker.cancel()

    @asynccontextmanager
    async def hold(self, owner, kind, job_id, *, ttl=6, heartbeat=True):
        if not self.enabled:
            yield True
            return
        lease = await self.claim(owner, kind, job_id, self.holder, ttl)
        if lease is None:
            yield False
            return
        pulse = asyncio.create_task(self._pulse(lease, ttl, asyncio.current_task())) if heartbeat else None
        token = self.held.set((*self.held.get(), lease))
        try:
            yield lease
        finally:
            self.held.reset(token)
            if pulse:
                pulse.cancel()
                await asyncio.gather(pulse, return_exceptions=True)
            # Release is best effort. An expired or replaced lease is never deleted.
            with suppress(AgentError, SQLAlchemyError, OSError):
                await self.release(lease)
