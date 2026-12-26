"""MySQL 8.0 process membership, row guards and pooled ledger transactions.

All mutation paths take one tenant guard before a run or auxiliary document.
Global work indexes come last. No model or business operation may hold a guard.
"""

import asyncio
import logging
from dataclasses import dataclass
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import Column, MetaData, String, Table, delete, insert, select, text
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.schema import CreateTable

from .contracts import AgentError
from .storage_relational import RelationalTx
from .store import docs, uninterrupted

locks = Table(
    "echo_row_locks_v2",
    MetaData(),
    Column("name", String(96), primary_key=True),
    mysql_engine="InnoDB",
    mysql_charset="ascii",
    mysql_collate="ascii_bin",
)
_LEGACY = "IS_USED_LOCK(CONCAT('echo.', LEFT(SHA2(DATABASE(),256),56)))"
_MEMBER = "echo.pool."
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Member:
    name: str
    connection_id: int
    idle_timeout: int


async def _legacy_free(conn):
    if await conn.scalar(text("SELECT " + _LEGACY)) is not None:
        raise AgentError("STORAGE_FENCED", 409)


async def prune(conn, *, exclusive, cohort=None):
    """Legacy holds the old named lock. In-flight pool transactions pin their membership rows."""
    stmt = select(locks.c.name).where(locks.c.name.startswith(_MEMBER)).order_by(locks.c.name)
    for name in (await conn.execute(stmt)).scalars():
        live = await conn.scalar(text("SELECT IS_USED_LOCK(:name)"), {"name": name})
        if live is None:
            # A killed process cannot continue a partially committed transaction.
            # Wait for any borrowed connection still in its own transaction.
            await conn.execute(delete(locks).where(locks.c.name == name))
        elif exclusive or not name.startswith(cohort):
            raise AgentError("STORAGE_FENCED", 409)


async def register(conn, cohort):
    """Compare profiles at registration only. The named lock is unique, never database-wide."""
    await _legacy_free(conn)
    await conn.execute(CreateTable(locks, if_not_exists=True))
    # Serialize registrations only. A process without worker leases uses a
    # unique cohort so it cannot "recover" another process's running jobs.
    gate = mysql_insert(locks).values(name="membership")
    await conn.execute(gate.on_duplicate_key_update(name="membership"))
    group = b"" if cohort is None else b":" + cohort.encode("utf-8")
    # Older pooled writers don't maintain the due index. Never mix cohorts.
    prefix = _MEMBER + sha256(b"due-v2:" + group).hexdigest()[:24] + "."
    await prune(conn, exclusive=False, cohort=prefix)
    # MySQL user lock identifiers have a 64-character limit.
    name = prefix + uuid4().hex[:28]
    if await conn.scalar(text("SELECT GET_LOCK(:name,0)"), {"name": name}) != 1:
        raise AgentError("STORAGE_FENCED", 409)
    cid, timeout = (await conn.execute(text("SELECT CONNECTION_ID(), @@SESSION.wait_timeout"))).one()
    entry = Member(name, cid, timeout)
    await conn.execute(insert(locks).values(name=name))
    await conn.commit()
    # Close the race with an exclusive start that saw no member yet.
    await _legacy_free(conn)
    return entry


async def _probe(conn, member):
    if conn.closed or conn.invalidated:
        return False
    async with asyncio.timeout(5):
        ok = await conn.scalar(
            text(
                "SELECT CONNECTION_ID()=:cid AND IS_USED_LOCK(name)=:cid "
                "FROM echo_row_locks_v2 WHERE name=:name"
            ),
            {"cid": member.connection_id, "name": member.name},
        )
        await conn.commit()
        return ok == 1


async def keepalive(conn, member):
    """Keep only the original member alive. A failed probe fences the pool until restart."""
    interval = max(0.25, min(30, member.idle_timeout / 3))
    try:
        while True:
            await asyncio.sleep(interval)
            if not await uninterrupted(_probe(conn, member)):
                break
    except Exception:
        pass
    log.warning("Database membership lost, restart required")


async def shutdown(conn, member, heartbeat):
    if heartbeat:
        heartbeat.cancel()
        await asyncio.gather(heartbeat, return_exceptions=True)
    if not conn or conn.closed:
        return
    if member and not conn.invalidated:
        try:
            async with asyncio.timeout(5):
                # DELETE waits for shared references. If we lose the control
                # connection, a later startup safely prunes the stale row.
                await conn.execute(delete(locks).where(locks.c.name == member.name))
                await conn.commit()
                await conn.scalar(text("SELECT RELEASE_LOCK(:name)"), {"name": member.name})
        except Exception:
            log.warning("Database membership cleanup deferred")
    try:
        await conn.close()
    except Exception:
        log.warning("Database control connection close failed")


class PooledTx(RelationalTx):
    pooled = True

    def __init__(self, conn, database):
        super().__init__(conn)
        # A version belongs to this Store instance, not one physical connection.
        self.origin.database = database
        self._guards = set()
        self._owner = None

    async def pin(self, member):
        if member is None:
            raise AgentError("STORAGE_FENCED", 409)
        control = await self.execute(
            text(
                "SELECT IS_USED_LOCK(name) FROM echo_row_locks_v2 "
                f"WHERE name=:name AND {_LEGACY} IS NULL FOR SHARE"
            ),
            {"name": member.name},
        )
        if control.scalar_one_or_none() != member.connection_id:
            raise AgentError("STORAGE_FENCED", 409)

    async def now_us(self):
        """UTC microseconds from the server, independent of each client and its session TZ."""
        return int(
            (
                await self.execute(
                    text("SELECT TIMESTAMPDIFF(MICROSECOND, '1970-01-01 00:00:00', UTC_TIMESTAMP(6))")
                )
            ).scalar_one()
        )

    async def _guard(self, name):
        if name in self._guards:
            return
        stmt = select(locks.c.name).where(locks.c.name == name).with_for_update()
        if (await self.execute(stmt)).scalar_one_or_none() is None:
            # READ COMMITTED avoids missing-row gap locks. If two first users
            # race, the upsert waits for the winning transaction to finish.
            upsert = mysql_insert(locks).values(name=name)
            await uninterrupted(self.conn.execute(upsert.on_duplicate_key_update(name=name)))
        self._guards.add(name)

    async def guard_owner(self, owner):
        if self._owner is not None and owner != self._owner:
            raise AgentError("STORAGE_LOCK_ORDER", 409)
        if self._owner is None:
            if self._guards:
                raise AgentError("STORAGE_LOCK_ORDER", 409)
            await self._guard("owner." + sha256(owner.encode("utf-8")).hexdigest())
            self._owner = owner

    async def _scope(self, owner, ns, key=None):
        shared = owner in {"_", "video-workers"} or owner.startswith("video:") and ns == "transcript"
        if not shared:
            return await self.guard_owner(owner)
        # The memory and trace consumers inspect a global work index before
        # opening the owning run. Discover its owner, lock, then re-read the
        # index in the caller. Never use the initial value as authority.
        if (
            self._owner is None
            and key
            and ns in {"memory_pending", "trace_outbox", "video_index_pending", "notes_active"}
        ):
            hint = (
                await self.execute(select(docs.c.body).where(self.scope(owner, ns, key)))
            ).scalar_one_or_none()
            if isinstance(hint, dict) and isinstance(hint.get("owner"), str):
                await self.guard_owner(hint["owner"])
        # Session removal and final delivery visit active, memory_pending,
        # trace_outbox and object_gc in different orders. Use one terminal
        # guard for the shared work indexes, never for ordinary owner writes.
        await self._guard("indexes")

    async def get(self, owner, ns, key):
        await self._scope(owner, ns, key)
        return await super().get(owner, ns, key)

    async def get_many(self, owner, ns, keys):
        keys = tuple(keys)
        await self._scope(owner, ns, keys[0] if len(keys) == 1 else None)
        return await super().get_many(owner, ns, keys)

    async def scan(self, owner, ns):
        await self._scope(owner, ns)
        return await super().scan(owner, ns)

    async def put(self, owner, ns, key, value):
        await self._scope(owner, ns, key)
        if ns == "notes_job":
            await self._guard("indexes")
        return await super().put(owner, ns, key, value)

    async def queue_owners(self, owner, ns, limit):
        await self._scope(owner, ns)
        return await super().queue_owners(owner, ns, limit)

    async def delete(self, owner, ns, key):
        await self._scope(owner, ns, key)
        return await super().delete(owner, ns, key)

    async def add_run(self, owner, row, digest):
        await self.guard_owner(owner)
        return await super().add_run(owner, row, digest)

    async def page(self, owner, sid, before):
        await self.guard_owner(owner)
        return await super().page(owner, sid, before)
