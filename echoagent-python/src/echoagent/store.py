"""Legacy single writer or opt-in MySQL pool. No remote calls in transactions."""

import asyncio
import logging
from contextlib import asynccontextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import JSON, Column, MetaData, String, Table, delete, insert, inspect, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import create_async_engine

from .contracts import AgentError

metadata = MetaData()
docs = Table(
    "echo_documents_v1",
    metadata,
    Column("owner", String(200), primary_key=True),
    Column("namespace", String(64), primary_key=True),
    Column("name", String(300), primary_key=True),
    Column("body", JSON, nullable=False),
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_bin",
)


async def uninterrupted(operation):
    """Allow an in-flight driver call to drain before propagating cancellation.

    A cancelled driver may invalidate the sole connection (including a SQLite
    memory database or the MySQL writer lease). Do not let another transaction
    borrow the connection until the current statement is actually finished.
    """
    job = asyncio.ensure_future(operation)
    try:
        return await asyncio.shield(job)
    except asyncio.CancelledError:
        while not job.done():
            try:
                await asyncio.shield(job)
            except asyncio.CancelledError:
                continue
        if not job.cancelled():
            job.result()
        raise


class Tx:
    normalized = False
    pooled = False

    def __init__(self, conn):
        self.conn = conn
        self.task = asyncio.current_task()
        self.changed_runs = set()
        self.dirty = False
        self._on_rollback = []

    def on_rollback(self, callback):
        """Discard transaction-local reservations when an admission rolls back."""
        if self.task is None or self.task is not asyncio.current_task() or not callable(callback):
            raise AgentError("INVALID_TRANSACTION", 409)
        self._on_rollback.append(callback)

    async def guard_owner(self, owner):
        """The single-writer profile already holds an exclusive lock."""

    async def execute(self, statement, parameters=None):
        if self.task is None or self.task is not asyncio.current_task():
            raise AgentError("INVALID_TRANSACTION", 409)
        if getattr(statement, "is_dml", False):
            self.dirty = True
        return await uninterrupted(self.conn.execute(statement, parameters))

    def committed(self):
        """Allow a specialized transaction to publish its revision tokens after COMMIT."""

    @staticmethod
    def scope(owner, ns, key):
        return (docs.c.owner == owner) & (docs.c.namespace == ns) & (docs.c.name == key)

    async def get(self, owner, ns, key):
        return (
            await self.execute(select(docs.c.body).where(self.scope(owner, ns, key)))
        ).scalar_one_or_none()

    async def get_many(self, owner, ns, keys):
        """Recheck a bounded set of previously selected documents in one round trip."""
        rows = await self.execute(
            select(docs.c.name, docs.c.body).where(
                docs.c.owner == owner, docs.c.namespace == ns, docs.c.name.in_(keys)
            )
        )
        return dict(rows.all())

    async def put(self, owner, ns, key, value):
        old = await self.get(owner, ns, key)
        if old is None:
            await self.execute(insert(docs).values(owner=owner, namespace=ns, name=key, body=value))
        else:
            await self.execute(update(docs).where(self.scope(owner, ns, key)).values(body=value))
        if ns == "runs" and len((old or {}).get("events", [])) != len(value.get("events", [])):
            self.changed_runs.add((owner, key))

    async def delete(self, owner, ns, key):
        await self.execute(delete(docs).where(self.scope(owner, ns, key)))
        if ns == "runs":
            self.changed_runs.add((owner, key))

    async def scan(self, owner, ns):
        rows = await self.execute(
            select(docs.c.name, docs.c.body).where((docs.c.owner == owner) & (docs.c.namespace == ns))
        )
        return dict(rows.all())

    async def queue_owners(self, owner, ns, limit):
        entries = (await self.scan(owner, ns)).values()
        return [entry.get("owner") if isinstance(entry, dict) else None for entry in entries]


class Store:
    def __init__(self, url, *, normalized=False, pooled=False, cohort=None):
        if (
            type(pooled) is not bool
            or pooled
            and (
                normalized is not True
                or make_url(url).drivername != "mysql+asyncmy"
                or not make_url(url).database
            )
        ):
            raise ValueError("Pooled storage requires normalized mysql+asyncmy with a database")
        self.normalized = normalized
        self.pooled = pooled
        self.tx_type = Tx
        self._tx = ContextVar("echoagent.tx", default=None)
        self.before_begin = None
        self.before_commit = None
        self.member = None
        self._keepalive = None
        self.cohort = cohort
        self._database = object()
        opts = (
            dict(pool_size=8, max_overflow=8, pool_pre_ping=True, isolation_level="READ COMMITTED")
            if pooled
            else {}
        )
        self.engine = create_async_engine(url, hide_parameters=True, **opts)
        self.lock = asyncio.Lock()
        self.file = None
        self.conn = None
        self.mysql = self.engine.dialect.name == "mysql"
        self.lease = None
        self.on_run_commit = None
        self._queue_cursors = {}

    @property
    def current_tx(self):
        tx = self._tx.get()
        return tx if tx and tx.task is asyncio.current_task() else None

    def owns(self, tx):
        return (
            isinstance(tx, Tx)
            and self.current_tx is tx
            and (
                tx.conn.engine is self.engine if self.pooled else tx.conn is self.conn and self.lock.locked()
            )
        )

    async def run_local(self, operation):
        """Only for replayable local SQL closures. Never retry an ambiguous COMMIT."""
        for attempt in range(3):
            finished = False
            try:
                async with self.transaction() as tx:
                    result = await operation(tx)
                    finished = True
                return result
            except OperationalError as exc:
                if (
                    not self.pooled
                    or finished
                    or attempt == 2
                    or not exc.orig.args
                    or exc.orig.args[0] not in {1205, 1213}
                ):
                    raise
                await asyncio.sleep(0.01 * (2**attempt))

    async def start(self, *, existing=False):
        try:
            if not self.mysql and self.engine.url.database not in (None, "", ":memory:"):
                import os

                if existing and not Path(self.engine.url.database).is_file():
                    raise AgentError("STORAGE_SOURCE_NOT_FOUND", 404)
                self.file = Path(str(Path(self.engine.url.database).resolve()) + ".writer.lock").open("a+b")
                try:
                    if os.name == "nt":
                        import msvcrt

                        self.file.seek(0)
                        msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    raise AgentError("STORAGE_FENCED", 409) from None
            self.conn = await self.engine.connect()
            if self.pooled:
                from .storage_pooled import keepalive, register

                # A misconfigured target must not even gain an auxiliary
                # lock table. Repeat the check after acquiring membership.
                await self._schema(existing, preflight=True)
                self.member = await register(self.conn, self.cohort)
            elif self.mysql:
                ok = await self.conn.scalar(
                    text("SELECT GET_LOCK(CONCAT('echo.', LEFT(SHA2(DATABASE(),256),56)),0)")
                )
                if ok != 1:
                    raise AgentError("STORAGE_FENCED", 409)
                self.lease = await self.conn.scalar(text("SELECT CONNECTION_ID()"))
            tables = await self._schema(existing)
            if self.normalized:
                from .storage_due import install

                await install(self.conn, tables, existing=existing)
            await self.conn.commit()
            if self.pooled:
                self._keepalive = asyncio.create_task(keepalive(self.conn, self.member))
        except BaseException:
            await self.close()
            raise

    async def _schema(self, existing, *, preflight=False):
        from . import storage_relational as relational
        from .storage_due import queue

        tables = set(await self.conn.run_sync(lambda conn: inspect(conn).get_table_names()))
        if self.mysql and not self.pooled and "echo_row_locks_v2" in tables:
            from .storage_pooled import prune

            await prune(self.conn, exclusive=True)
        core = set(relational.metadata.tables)
        if existing and docs.name not in tables:
            raise AgentError("STORAGE_SOURCE_NOT_FOUND", 404)
        if not self.normalized and (core | {queue.name}) & tables:
            raise AgentError("STORAGE_PROFILE_MISMATCH", 409)
        if self.normalized:
            if existing and queue.name not in tables:
                raise AgentError("STORAGE_PROFILE_MISMATCH", 409)
            bootstrapping = self.pooled and not existing and docs.name not in tables
            if (existing or core & tables) and not bootstrapping and not (core | {docs.name}) <= tables:
                raise AgentError("STORAGE_PROFILE_MISMATCH", 409)
            if (
                bootstrapping
                and relational.runs.name in tables
                and await self.conn.scalar(select(relational.runs.c.run_id).limit(1))
            ):
                raise AgentError("STORAGE_PROFILE_MISMATCH", 409)
            if docs.name in tables:
                query = select(docs.c.name)
                if core <= tables:
                    query = query.where(docs.c.namespace.in_(relational.CORE))
                if (await self.conn.execute(query.limit(1))).first():
                    raise AgentError("STORAGE_MIGRATION_REQUIRED", 409)
                if core <= tables:
                    present = await self.conn.scalar(select(relational.runs.c.run_id).limit(1))
                    if present and not await self.conn.scalar(
                        select(docs.c.body).where(Tx.scope("_", "schema", "site"))
                    ):
                        raise AgentError("STORAGE_PROFILE_MISMATCH", 409)
            if preflight:
                return
            if not self.mysql:
                await self.conn.execute(text("PRAGMA foreign_keys=ON"))
            self.tx_type = relational.RelationalTx
            if self.pooled and not existing:
                from sqlalchemy.schema import CreateTable

                # Several API and worker processes can cold-start together.
                for table in [*relational.metadata.sorted_tables, docs]:
                    if table.name not in tables:
                        await self.conn.execute(CreateTable(table, if_not_exists=True))
                return tables
            if not existing:
                await self.conn.run_sync(relational.metadata.create_all)
        if not existing:
            await self.conn.run_sync(metadata.create_all)
        return tables

    async def close(self):
        if self.pooled:
            from .storage_pooled import shutdown

            member, self.member = self.member, None
            heartbeat, self._keepalive = self._keepalive, None
            try:
                await uninterrupted(shutdown(self.conn, member, heartbeat))
            finally:
                await self.engine.dispose()
            return
        if self.conn:
            await self.conn.close()
        await self.engine.dispose()
        if self.file:
            self.file.close()

    async def _commit(self, tx):
        # Shield the notification together with COMMIT, even when the caller disconnects.
        await tx.conn.commit()
        tx._on_rollback.clear()
        tx.committed()
        if self.on_run_commit:
            for owner, rid in tx.changed_runs:
                try:
                    self.on_run_commit(owner, rid)
                except Exception:
                    # A durable write is successful even if the optional hint failed.
                    logging.getLogger(__name__).warning("Run notification failed")

    @asynccontextmanager
    async def _unit(self, tx):
        try:
            token = self._tx.set(tx)
            try:
                if self.before_begin:
                    await self.before_begin(tx)
                yield tx
                if tx.dirty and self.before_commit:
                    await self.before_commit(tx)
            finally:
                self._tx.reset(token)
                tx.task = None
            await uninterrupted(self._commit(tx))
        except BaseException:
            try:
                await uninterrupted(tx.conn.rollback())
            finally:
                for callback in reversed(tx._on_rollback):
                    try:
                        callback()
                    except Exception:
                        logging.getLogger(__name__).warning("Transaction cleanup failed")
                tx._on_rollback.clear()
            raise

    @asynccontextmanager
    async def transaction(self):
        if self.pooled:
            from .storage_pooled import PooledTx

            if self.current_tx:
                raise AgentError("INVALID_TRANSACTION", 409)
            if self._keepalive is None or self._keepalive.done():
                raise AgentError("STORAGE_FENCED", 409)
            async with self.engine.connect() as conn:
                tx = PooledTx(conn, self._database)
                await tx.pin(self.member)
                async with self._unit(tx):
                    yield tx
            return
        async with self.lock:
            if self.conn.invalidated:
                raise AgentError("STORAGE_FENCED", 409)
            tx = self.tx_type(self.conn)
            try:
                if self.mysql:
                    active = (
                        await tx.execute(
                            text(
                                "SELECT CONNECTION_ID()=IS_USED_LOCK(CONCAT('echo.', LEFT(SHA2(DATABASE(),256),56))) AND CONNECTION_ID()=:id"
                            ),
                            {"id": self.lease},
                        )
                    ).scalar_one()
                    if active != 1:
                        raise AgentError("STORAGE_FENCED", 409)
            except BaseException:
                await uninterrupted(self.conn.rollback())
                raise
            async with self._unit(tx):
                yield tx

    async def get(self, owner, namespace, key):
        async with self.transaction() as tx:
            return await tx.get(owner, namespace, key)

    async def scan(self, owner, namespace):
        async with self.transaction() as tx:
            return await tx.scan(owner, namespace)

    async def due(self, owner, namespace, *, limit=64, ready=False, rotate=False):
        if not self.normalized:
            return await self.scan(owner, namespace)
        from .storage_due import micros, page

        key = owner, namespace, ready
        async with self.transaction() as tx:
            until = await tx.now_us() if self.pooled else micros(datetime.now(UTC))
            cursor = self._queue_cursors.get(key) if rotate else None
            rows, more = await page(tx, owner, namespace, until, limit, after=cursor, ready=ready)
            if cursor and not rows:
                rows, more = await page(tx, owner, namespace, until, limit, ready=ready)
        # Discovery cursors confer no ownership. A held job or incompatible
        # revision on the first page must not starve later work.
        if rotate:
            self._queue_cursors[key] = more
        return rows

    async def pending_runs(self):
        if not self.normalized:
            for item in (await self.scan("_", "active")).items():
                yield item
            return
        from .storage_due import MAX_US, page

        cursor = None
        while True:
            async with self.transaction() as tx:
                rows, cursor = await page(tx, "_", "active", MAX_US, 64, after=cursor)
            for item in rows.items():
                yield item
            if cursor is None:
                return

    async def put(self, owner, namespace, key, value):
        async with self.transaction() as tx:
            await tx.put(owner, namespace, key, value)

    async def delete(self, owner, namespace, key):
        async with self.transaction() as tx:
            await tx.delete(owner, namespace, key)

    async def replace(self, owner, namespace, key, old, new):
        async with self.transaction() as tx:
            if await tx.get(owner, namespace, key) != old:
                return False
            if new is None:
                await tx.delete(owner, namespace, key)
            else:
                await tx.put(owner, namespace, key, new)
            return True
