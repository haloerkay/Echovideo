"""Transactional secondary index for v2 work markers.

The existing marker is the sole payload and CAS authority. The queue stores
only routing and scheduling fields, never a transcript grant or an object body.
Discovery is lock-free. Claiming code rechecks the job inside its owner fence.
"""

from datetime import UTC, datetime, timedelta

from sqlalchemy import (
    BigInteger,
    Column,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    delete,
    insert,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.schema import CreateTable

from .contracts import AgentError
from .store import Tx, docs

SCOPES = {
    "active": "_",
    "trace_outbox": "_",
    "memory_pending": "_",
    "memory_review_pending": "_",
    "object_gc": "_",
    "video_index_pending": "_",
    "notes_active": "video-workers",
    "transcription_active": "video-workers",
}
READY = "run_ready"
_SCHEMA = "_version"
MAX_US = 2**63 - 1
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
queue = Table(
    "echo_due_queue_v2",
    MetaData(),
    Column("queue", String(64), primary_key=True),
    Column("item_id", String(300), primary_key=True),
    Column("owner", String(200), nullable=False),
    Column("due_at_us", BigInteger, nullable=False),
    # Inline DDL also works during concurrent MySQL CREATE TABLE IF NOT EXISTS.
    UniqueConstraint("queue", "due_at_us", "item_id", name="ix_echo_queue_due"),
    mysql_charset="utf8mb4",
    mysql_collate="utf8mb4_bin",
    mysql_engine="InnoDB",
)


def micros(value):
    """Normalize arbitrary UTC offsets without float loss. Invalid entries need inspection now."""
    try:
        dt = value if isinstance(value, datetime) else datetime.fromisoformat(value)
        return (dt - _EPOCH) // timedelta(microseconds=1)
    except (TypeError, ValueError, OverflowError):
        return 0


def _scheduled(ns, payload):
    if ns == "trace_outbox":
        from .telemetry import _due

        return micros(_due(payload))
    if ns == "notes_active" and payload.get("status") == "QUEUED" and payload.get("nextAttemptAt"):
        return min(micros(payload["nextAttemptAt"]), micros(payload.get("deadline")))
    field = {
        "active": "deadline",
        "object_gc": "after",
        "memory_pending": "created",
        "memory_review_pending": "after",
        "transcription_active": "leaseUntil",
    }.get(ns)
    return micros(payload.get(field))


async def project(tx, partition, ns, key, value):
    if SCOPES.get(ns) != partition:
        return []
    marker = value if isinstance(value, dict) else {}
    owner = marker.get("owner")
    if not isinstance(owner, str) or not 0 < len(owner) <= 200:
        owner = partition
    schedule = marker
    if ns in ("notes_active", "transcription_active"):
        # Rebuild from the actual job during upgrade and migration as well.
        table = "notes_job" if ns == "notes_active" else "transcription"
        schedule = await Tx.get(tx, owner, table, key) or {}
    row = dict(queue=ns, item_id=key, owner=owner, due_at_us=_scheduled(ns, schedule))
    if ns == "active" and not marker.get("paused"):
        # A paused run must still expire, but must not take a worker slot.
        return [row, {**row, "queue": READY, "due_at_us": 0}]
    return [row]


async def discard(tx, partition, ns, key):
    if SCOPES.get(ns) == partition:
        names = [ns, READY] if ns == "active" else [ns]
        await tx.execute(delete(queue).where(queue.c.queue.in_(names), queue.c.item_id == key))


async def sync(tx, partition, ns, key, value):
    if SCOPES.get(ns) == partition:
        await discard(tx, partition, ns, key)
        await tx.execute(insert(queue), await project(tx, partition, ns, key, value))
    elif ns == "notes_job" or (partition, ns) == ("video-workers", "transcription"):
        # A delayed preparation retry or a transcription lease changes when
        # an existing marker should be polled. Never create an orphan marker.
        name = "notes_active" if ns == "notes_job" else "transcription_active"
        await tx.execute(
            update(queue)
            .where(queue.c.queue == name, queue.c.item_id == key, queue.c.owner == partition)
            .values(due_at_us=_scheduled(name, value))
        )


async def page(tx, partition, ns, until, limit, *, after=None, ready=False):
    if SCOPES.get(ns) != partition or ready and ns != "active" or not 1 <= limit <= 256:
        raise ValueError("Invalid due queue query")
    due, key = queue.c.due_at_us, queue.c.item_id
    query = select(due, key).where(queue.c.queue == (READY if ready else ns), due <= until)
    if ready:
        query = query.where(due == 0)
    if after is not None:
        if ready:
            query = query.where(key > after[1])
        else:
            query = query.where(due >= after[0], or_(due > after[0], key > after[1]))
    # Apply the ordered limit before fetching payloads. Avoid reading the
    # pending backlog, including large future-dated retry queues.
    batch = query.order_by(due, key).limit(limit).subquery()
    statement = (
        select(batch.c.item_id, batch.c.due_at_us, docs.c.body)
        .select_from(batch.join(docs, Tx.scope(partition, ns, batch.c.item_id)))
        .order_by(batch.c.due_at_us, batch.c.item_id)
    )
    rows = (await tx.execute(statement)).all()
    cursor = (rows[-1].due_at_us, rows[-1].item_id) if len(rows) == limit else None
    return {r.item_id: r.body for r in rows}, cursor


_VERSION = select(queue.c.owner, queue.c.due_at_us).where(queue.c.queue == _SCHEMA, queue.c.item_id == "1")


async def published(tx):
    return (await tx.execute(_VERSION)).first() == ("complete", 0)


async def install(conn, tables, *, existing):
    """Index an older normalized database once. Verification never repairs a target."""
    # Reuse the inventory taken before DDL. MySQL DESCRIBE can raise 1684
    # when another process is concurrently creating this table.
    present = queue.name in tables
    state = (await conn.execute(_VERSION)).first() if present else None
    if state == ("complete", 0):
        return
    if existing or state is not None:
        raise AgentError("STORAGE_PROFILE_MISMATCH", 409)
    if not present:
        await conn.execute(CreateTable(queue, if_not_exists=True))
    # The marker and every backfilled index entry commit together. Concurrent
    # pooled cold starts wait here until the first process publishes the marker.
    marker = dict(queue=_SCHEMA, item_id="1", owner="building", due_at_us=0)
    if conn.dialect.name == "mysql":
        stmt = mysql_insert(queue).values(**marker)
        await conn.execute(stmt.on_duplicate_key_update(item_id="1"))
        state = (await conn.execute(_VERSION.with_for_update())).one()
        if state == ("complete", 0):
            return
        if state != ("building", 0):
            raise AgentError("STORAGE_PROFILE_MISMATCH", 409)
    else:
        await conn.execute(insert(queue).values(**marker))
    # A crashed first build can leave an empty table (MySQL DDL commits).
    # Nonempty data without its publication marker means corruption.
    other = select(queue.c.queue).where(or_(queue.c.queue != _SCHEMA, queue.c.item_id != "1"))
    if await conn.scalar(other.limit(1)) is not None:
        raise AgentError("STORAGE_PROFILE_MISMATCH", 409)
    tx = Tx(conn)
    for ns, partition in SCOPES.items():
        after = None
        while True:
            query = select(docs.c.name, docs.c.body).where(docs.c.owner == partition, docs.c.namespace == ns)
            if after is not None:
                query = query.where(docs.c.name > after)
            entries = (await tx.execute(query.order_by(docs.c.name).limit(128))).all()
            if not entries:
                break
            rows = []
            for entry in entries:
                rows.extend(await project(tx, partition, ns, entry.name, entry.body))
            await tx.execute(insert(queue), rows)
            after = entries[-1].name
    await tx.execute(update(queue).where(queue.c.queue == _SCHEMA).values(owner="complete"))
