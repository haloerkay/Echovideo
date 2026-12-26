"""Opt-in ledger storage. Keep the existing writer fence and the public run shape."""

from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    Column,
    Computed,
    ForeignKeyConstraint,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    delete,
    insert,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError

from . import storage_due
from .contracts import AgentError, model_text
from .ledger import ACTIVE, fingerprint, stamp
from .store import Tx

metadata = MetaData()
_OPTIONS = dict(mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin", mysql_engine="InnoDB")
CORE = ("runs", "keys", "sessions")
STREAM_BATCH = 128

runs = Table(
    "echo_runs_v2",
    metadata,
    Column("owner", String(200), primary_key=True),
    Column("run_id", String(36), primary_key=True),
    Column("session_id", String(36), nullable=False),
    Column("turn_seq", BigInteger, nullable=False),
    Column("status", String(32), nullable=False),
    Column("version", BigInteger, nullable=False),
    Column("idempotency_key", String(128)),
    Column("request_hash", String(64), nullable=False),
    Column("body", JSON, nullable=False),
    Column("updated_at", String(40), nullable=False),
    UniqueConstraint("owner", "session_id", "turn_seq"),
    UniqueConstraint("owner", "idempotency_key"),
    CheckConstraint("version > 0 AND turn_seq > 0"),
    CheckConstraint("idempotency_key IS NULL OR length(idempotency_key) > 0"),
    **_OPTIONS,
)
events = Table(
    "echo_events_v2",
    metadata,
    Column("owner", String(200), primary_key=True),
    Column("run_id", String(36), primary_key=True),
    Column("sequence", BigInteger, primary_key=True),
    Column("event_type", String(64), nullable=False),
    Column("is_done", Integer, nullable=False),
    # NULL entries do not compete in a unique index in either SQLite or MySQL.
    Column("done_slot", Integer, Computed("CASE WHEN is_done=1 THEN 1 ELSE NULL END", persisted=True)),
    Column("body", JSON, nullable=False),
    ForeignKeyConstraint(["owner", "run_id"], [runs.c.owner, runs.c.run_id], ondelete="CASCADE"),
    UniqueConstraint("owner", "run_id", "done_slot"),
    CheckConstraint("sequence > 0"),
    CheckConstraint("(event_type='DONE' AND is_done=1) OR (event_type<>'DONE' AND is_done=0)"),
    **_OPTIONS,
)
messages = Table(
    "echo_messages_v2",
    metadata,
    Column("owner", String(200), primary_key=True),
    Column("session_id", String(36), primary_key=True),
    Column("sequence", BigInteger, primary_key=True),
    Column("run_id", String(36), nullable=False),
    Column("role", String(16), nullable=False),
    Column("body", JSON, nullable=False),
    ForeignKeyConstraint(["owner", "run_id"], [runs.c.owner, runs.c.run_id], ondelete="CASCADE"),
    UniqueConstraint("owner", "run_id", "role"),
    CheckConstraint("sequence > 0"),
    **_OPTIONS,
)


def require(valid, code="STORAGE_CORRUPT"):
    if not valid:
        raise AgentError(code, 409)


def check_run(row, rid):
    snap = row["snapshot"]
    status = snap["status"]
    turn = snap["turnSeq"]
    require(snap["runId"] == rid and type(turn) is int and turn > 0 and snap["sessionId"])
    require(status in ACTIVE | {"SUCCEEDED", "NEEDS_INPUT", "CANCELLED", "FAILED"})
    log = row["events"]
    require(isinstance(log, list) and log)
    for n, event in enumerate(log, 1):
        require(type(event["sequence"]) is int and event["sequence"] == n, "EVENT_SEQUENCE_CONFLICT")
        require((event["type"] == "DONE") == (n == len(log) and status not in ACTIVE), "EVENT_DONE_CONFLICT")
        if event["type"] == "DONE":
            require(event["data"]["status"] == status and event["data"]["run_id"] == rid)
    items = row["messages"]
    require(len(items) == 1 + int(status in ("SUCCEEDED", "NEEDS_INPUT")))
    for i, m in enumerate(items):
        require(
            m["runId"] == rid
            and m["role"] == ("USER", "ASSISTANT")[i]
            and type(m["sequence"]) is int
            and m["sequence"] == turn * 2 - 1 + i
        )
    require(items[0]["text"] == row["request"]["message"])
    if len(items) == 2:
        expected = snap["clarification"] if status == "NEEDS_INPUT" else model_text(snap["answer"])
        require(items[1]["text"] == expected)
        if status == "SUCCEEDED" and snap["answer"].get("userOnlyText"):
            require([e["data"] for e in log if e["type"] == "ANSWER"] == [snap["answer"]])


def check_hash(row, digest):
    request = row["request"]
    if fingerprint(request) != digest:
        # Admission computes the key before inheriting the clarified page.
        require(
            request.get("replyToRunId")
            and "context" in request
            and fingerprint({k: v for k, v in request.items() if k != "context"}) == digest
        )


def _body(row):
    return {k: v for k, v in row.items() if k not in ("events", "messages")}


def _identity(row):
    snap = row["snapshot"]
    return fingerprint(
        [snap["runId"], snap["sessionId"], snap["turnSeq"], row["request"], row["key"], row["previous"]]
    )


class _Commit:
    """Copies of rows from the same transaction share its publication status."""

    published = False

    def __init__(self, conn):
        # Independent restores can have equal primary keys and equal versions.
        self.database = conn.info.setdefault("echoagent.writer", object())

    def __deepcopy__(self, memo):
        return self


class VersionedRun(dict):
    """CAS token and append-only prefix digests stay outside JSON and checkpoint hashes."""

    def remember(self, owner, version, origin):
        self.origin = origin
        self.owner = owner
        self.version = version
        self.identity = _identity(self)
        self.prefixes = {k: (len(self[k]), fingerprint(self[k])) for k in ("events", "messages")}


class RelationalTx(Tx):
    normalized = True

    def __init__(self, conn):
        super().__init__(conn)
        self.origin = _Commit(conn)

    def committed(self):
        self.origin.published = True

    async def _load(self, owner, ids=None):
        query = select(runs).where(runs.c.owner == owner)
        if ids is not None:
            query = query.where(runs.c.run_id.in_(ids))
        if self.pooled:
            query = query.order_by(runs.c.run_id).with_for_update()
        data = {r.run_id: r for r in await self.execute(query)}
        if not data:
            return {}
        result = {}
        for rid, r in data.items():
            require("events" not in r.body and "messages" not in r.body)
            row = VersionedRun(r.body, events=[], messages=[])
            snap = row["snapshot"]
            require(
                (snap["sessionId"], snap["turnSeq"], snap["status"], row["key"])
                == (r.session_id, r.turn_seq, r.status, r.idempotency_key)
            )
            check_hash(row, r.request_hash)
            result[rid] = row
        for table, name in ((events, "events"), (messages, "messages")):
            query = select(table).where(table.c.owner == owner)
            if ids is not None:
                query = query.where(table.c.run_id.in_(list(data)))
            for record in await self.execute(query.order_by(table.c.run_id, table.c.sequence)):
                require(record.run_id in result and record.sequence == record.body["sequence"])
                row = result[record.run_id]
                if table is events:
                    require(
                        record.event_type == record.body["type"]
                        and record.is_done == int(record.event_type == "DONE")
                    )
                else:
                    require(
                        record.session_id == row["snapshot"]["sessionId"]
                        and record.role == record.body["role"]
                    )
                row[name].append(record.body)
        for rid, row in result.items():
            check_run(row, rid)
            row.remember(owner, data[rid].version, self.origin)
        return result

    async def get(self, owner, ns, key):
        if ns == "runs":
            return (await self._load(owner, [key])).get(key)
        if ns == "keys":
            r = (
                await self.execute(
                    select(runs.c.run_id, runs.c.request_hash).where(
                        runs.c.owner == owner, runs.c.idempotency_key == key
                    )
                )
            ).first()
            return dict(id=r.run_id, hash=r.request_hash) if r else None
        if ns == "sessions":
            rows = await self.execute(
                select(runs.c.run_id, runs.c.turn_seq)
                .where(runs.c.owner == owner, runs.c.session_id == key)
                .order_by(runs.c.turn_seq)
            )
            ids = []
            for i, r in enumerate(rows, 1):
                require(r.turn_seq == i)
                ids.append(r.run_id)
            return {"runs": ids} if ids else None
        return await super().get(owner, ns, key)

    async def get_many(self, owner, ns, keys):
        if ns == "runs":
            return await self._load(owner, keys)
        if ns in CORE:
            return {k: v for k in keys if (v := await self.get(owner, ns, k)) is not None}
        return await super().get_many(owner, ns, keys)

    async def scan(self, owner, ns):
        if ns == "runs":
            return await self._load(owner)
        if ns in ("sessions", "keys"):
            column = runs.c.session_id if ns == "sessions" else runs.c.idempotency_key
            keys = (
                await self.execute(
                    select(column).where(runs.c.owner == owner, column.is_not(None)).distinct()
                )
            ).scalars()
            return await self.get_many(owner, ns, list(keys))
        return await super().scan(owner, ns)

    async def _append(self, owner, rid, row, ne=0, nm=0):
        log = [
            dict(
                owner=owner,
                run_id=rid,
                sequence=e["sequence"],
                event_type=e["type"],
                is_done=int(e["type"] == "DONE"),
                body=e,
            )
            for e in row["events"][ne:]
        ]
        if log:
            await self.execute(insert(events), log)
            self.changed_runs.add((owner, rid))
        texts = [
            dict(
                owner=owner,
                session_id=row["snapshot"]["sessionId"],
                run_id=rid,
                sequence=m["sequence"],
                role=m["role"],
                body=m,
            )
            for m in row["messages"][nm:]
        ]
        if texts:
            await self.execute(insert(messages), texts)

    async def add_run(self, owner, row, digest):
        require(type(row) is dict, "STORAGE_VERSION_CONFLICT")
        snap = row["snapshot"]
        sid, rid = snap["sessionId"], snap["runId"]
        check_run(row, rid)
        check_hash(row, digest)
        last = (
            await self.execute(
                select(runs.c.run_id, runs.c.turn_seq)
                .where(runs.c.owner == owner, runs.c.session_id == sid)
                .order_by(runs.c.turn_seq.desc())
                .limit(1)
            )
        ).first()
        require(
            snap["turnSeq"] == (last.turn_seq + 1 if last else 1)
            and row["previous"] == (last.run_id if last else None),
            "SESSION_VERSION_CONFLICT",
        )
        try:
            await self.execute(
                insert(runs).values(
                    owner=owner,
                    run_id=rid,
                    session_id=sid,
                    turn_seq=snap["turnSeq"],
                    status=snap["status"],
                    version=1,
                    idempotency_key=row["key"],
                    request_hash=digest,
                    body=_body(row),
                    updated_at=stamp(),
                )
            )
            await self._append(owner, rid, row)
        except IntegrityError:
            raise AgentError("STORAGE_VERSION_CONFLICT", 409) from None

    async def put(self, owner, ns, key, value):
        if ns not in CORE:
            await super().put(owner, ns, key, value)
            await storage_due.sync(self, owner, ns, key, value)
            return
        require(
            ns == "runs"
            and isinstance(value, VersionedRun)
            and value.origin.database is self.origin.database
            and (value.origin is self.origin or value.origin.published)
            and value.owner == owner
            and value.identity == _identity(value)
            and value["snapshot"]["runId"] == key,
            "STORAGE_VERSION_CONFLICT",
        )
        check_run(value, key)
        for name, (n, digest) in value.prefixes.items():
            require(fingerprint(value[name][:n]) == digest, "STORAGE_PREFIX_CONFLICT")
        # Reserve the next version before appending children. The entire unit rolls back on failure.
        result = await self.execute(
            update(runs)
            .where(runs.c.owner == owner, runs.c.run_id == key, runs.c.version == value.version)
            .values(
                status=value["snapshot"]["status"],
                body=_body(value),
                version=runs.c.version + 1,
                updated_at=stamp(),
            )
        )
        require(result.rowcount == 1, "STORAGE_VERSION_CONFLICT")
        await self._append(owner, key, value, value.prefixes["events"][0], value.prefixes["messages"][0])
        value.remember(owner, value.version + 1, self.origin)

    async def delete(self, owner, ns, key):
        if ns not in CORE:
            await storage_due.discard(self, owner, ns, key)
            return await super().delete(owner, ns, key)
        require(ns == "runs", "STORAGE_VERSION_CONFLICT")
        await self.execute(delete(runs).where(runs.c.owner == owner, runs.c.run_id == key))
        self.changed_runs.add((owner, key))

    async def history_source(self, owner, rid, *, tail=None):
        """Only fields needed to check resource and memory grants, without loading messages or events."""
        await self.guard_owner(owner)
        body = runs.c.body
        head = (
            await self.execute(
                select(
                    runs.c.status,
                    runs.c.session_id,
                    runs.c.turn_seq,
                    body["snapshot", "runId"].as_string().label("rid"),
                    body["snapshot", "status"].as_string().label("state"),
                    body["snapshot", "sessionId"].as_string().label("sid"),
                    body["snapshot", "turnSeq"].as_integer().label("turn"),
                    body["phase"].as_string().label("phase"),
                    body["meta"].label("access_meta"),
                    body["tools"].label("tools"),
                    body["previous"].label("previous"),
                    body["memoryEpochs"].label("epochs"),
                    *([tail.label("event_tail")] if tail is not None else []),
                ).where(runs.c.owner == owner, runs.c.run_id == rid)
            )
        ).first()
        if not head:
            return None
        require(
            (head.rid, head.state, head.sid, head.turn) == (rid, head.status, head.session_id, head.turn_seq)
            and head.status in ACTIVE | {"SUCCEEDED", "NEEDS_INPUT", "CANCELLED", "FAILED"}
            and isinstance(head.access_meta, dict)
            and isinstance(head.tools, list)
        )
        row = {
            "snapshot": dict(runId=rid, sessionId=head.session_id, turnSeq=head.turn_seq, status=head.status),
            "phase": head.phase,
            "meta": head.access_meta,
            "tools": head.tools,
            "previous": head.previous,
            "memoryEpochs": head.epochs,
        }
        if tail is not None:
            require(head.event_tail)
            row["eventTail"] = head.event_tail
        return row

    async def stream_page(self, owner, rid, after):
        """Read one authorized projection and a contiguous event suffix, never the full run."""
        # In READ COMMITTED a concurrent append/delete must not split these
        # two reads across different commits. Release before website calls.
        scope = (events.c.owner == owner) & (events.c.run_id == rid)
        tail = (
            select(events.c.sequence)
            .where(scope)
            .order_by(events.c.sequence.desc())
            .limit(1)
            .scalar_subquery()
        )
        row = await self.history_source(owner, rid, tail=tail)
        if not row:
            raise AgentError("RUN_NOT_FOUND", 404)
        page = []
        # Invalid cursors are reported only after the same resource checks as a valid read.
        if 0 <= after < row["eventTail"]:
            rows = await self.execute(
                select(events.c.sequence, events.c.event_type, events.c.is_done, events.c.body)
                .where(scope, events.c.sequence > after)
                .order_by(events.c.sequence)
                .limit(STREAM_BATCH)
            )
            for seq, kind, done, evt in rows:
                require(
                    seq == after + len(page) + 1
                    and isinstance(evt, dict)
                    and type(evt.get("sequence")) is int
                    and evt["sequence"] == seq
                    and evt.get("type") == kind
                    and bool(done)
                    == (kind == "DONE")
                    == (seq == row["eventTail"] and row["snapshot"]["status"] not in ACTIVE)
                )
                if done:
                    data = evt.get("data")
                    require(
                        isinstance(data, dict)
                        and data.get("run_id") == rid
                        and data.get("status") == row["snapshot"]["status"]
                    )
                page.append(evt)
            require(len(page) == min(STREAM_BATCH, row["eventTail"] - after))
        row["events"] = page
        return row

    async def queue_owners(self, owner, ns, limit):
        require(storage_due.SCOPES.get(ns) == owner and limit > 0)
        queue = storage_due.queue
        return list(
            (await self.execute(select(queue.c.owner).where(queue.c.queue == ns).limit(limit))).scalars()
        )

    async def page(self, owner, sid, before):
        # Avoid reading session membership or authorizing turns beyond this cursor.
        found = (
            await self.execute(
                select(runs.c.run_id).where(runs.c.owner == owner, runs.c.session_id == sid).limit(1)
            )
        ).first()
        if not found:
            raise AgentError("SESSION_NOT_FOUND", 404)
        upper = max(0, min(2**63 - 1, before))
        # Java imports store canonical UTC ISO instants. Filter before LIMIT
        # so an expired turn cannot hide older, still-readable messages.
        expiry = runs.c.body["meta", "javaExpiresAt"].as_string()
        page = await self.execute(
            select(messages)
            .outerjoin(runs)
            .where(
                messages.c.owner == owner,
                messages.c.session_id == sid,
                messages.c.sequence < upper,
                expiry.is_(None) | (expiry > datetime.now(UTC).isoformat()),
            )
            .order_by(messages.c.sequence.desc())
            .limit(50)
        )
        result = []
        for m in page:
            require((m.body["sequence"], m.body["runId"], m.body["role"]) == (m.sequence, m.run_id, m.role))
            result.append(m.body)
        return result[::-1]

    async def page_current(self, owner, sid, rows):
        """Permission checks run outside SQL. Verify the same run revisions still exist."""
        await self.guard_owner(owner)
        versions = await self.execute(
            select(runs.c.run_id, runs.c.version).where(
                runs.c.owner == owner, runs.c.session_id == sid, runs.c.run_id.in_(rows.keys())
            )
        )
        return dict(versions.all()) == {rid: row.version for rid, row in rows.items()}
