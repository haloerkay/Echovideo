"""One fenced writer. No remote calls within a transaction."""

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from sqlalchemy import JSON, Column, MetaData, String, Table, delete, insert, inspect, select, text, update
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

    def __init__(self, conn):
        self.conn = conn
        self.task = asyncio.current_task()
        self.changed_runs = set()

    async def execute(self, statement, parameters=None):
        if self.task is None or self.task is not asyncio.current_task():
            raise AgentError("INVALID_TRANSACTION", 409)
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


class Store:
    def __init__(self, url, *, normalized=False):
        self.normalized = normalized
        self.tx_type = Tx
        self.current_tx = None
        self.engine = create_async_engine(url, hide_parameters=True)
        self.lock = asyncio.Lock()
        self.file = None
        self.conn = None
        self.mysql = self.engine.dialect.name == "mysql"
        self.lease = None
        self.on_run_commit = None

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
            if self.mysql:
                ok = await self.conn.scalar(
                    text("SELECT GET_LOCK(CONCAT('echo.', LEFT(SHA2(DATABASE(),256),56)),0)")
                )
                if ok != 1:
                    raise AgentError("STORAGE_FENCED", 409)
                self.lease = await self.conn.scalar(text("SELECT CONNECTION_ID()"))
            await self._schema(existing)
            await self.conn.commit()
        except BaseException:
            await self.close()
            raise

    async def _schema(self, existing):
        from . import storage_relational as relational

        tables = set(await self.conn.run_sync(lambda conn: inspect(conn).get_table_names()))
        core = set(relational.metadata.tables)
        if existing and docs.name not in tables:
            raise AgentError("STORAGE_SOURCE_NOT_FOUND", 404)
        if not self.normalized and core & tables:
            raise AgentError("STORAGE_PROFILE_MISMATCH", 409)
        if self.normalized:
            if (existing or core & tables) and not (core | {docs.name}) <= tables:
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
            if not self.mysql:
                await self.conn.execute(text("PRAGMA foreign_keys=ON"))
            self.tx_type = relational.RelationalTx
            if not existing:
                await self.conn.run_sync(relational.metadata.create_all)
        if not existing:
            await self.conn.run_sync(metadata.create_all)

    async def close(self):
        if self.conn:
            await self.conn.close()
        await self.engine.dispose()
        if self.file:
            self.file.close()

    async def _commit(self, tx):
        # Shield the notification together with COMMIT, even when the caller disconnects.
        await self.conn.commit()
        tx.committed()
        if self.on_run_commit:
            for owner, rid in tx.changed_runs:
                try:
                    self.on_run_commit(owner, rid)
                except Exception:
                    # A durable write is successful even if the optional hint failed.
                    logging.getLogger(__name__).warning("Run notification failed")

    @asynccontextmanager
    async def transaction(self):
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
                self.current_tx = tx
                try:
                    yield tx
                finally:
                    self.current_tx = None
                    tx.task = None
                await uninterrupted(self._commit(tx))
            except BaseException:
                await uninterrupted(self.conn.rollback())
                raise

    async def get(self, owner, namespace, key):
        async with self.transaction() as tx:
            return await tx.get(owner, namespace, key)

    async def scan(self, owner, namespace):
        async with self.transaction() as tx:
            return await tx.scan(owner, namespace)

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
