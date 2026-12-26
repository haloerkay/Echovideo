"""Immutable, owner-scoped witnesses for imported ALL_REQUIRED_V2 memories."""

from datetime import UTC, datetime

from sqlalchemy import select

from . import java_history as history
from .business import java_length
from .ledger import fingerprint
from .memory_sources import ORIGINS
from .storage_relational import messages, runs

POLICY = "ALL_REQUIRED_V2"
UNSUPPORTED = "JAVA_MIGRATION_UNSUPPORTED_MEMORY_SCOPE"
_PROOF = "_supportHash"


def public(item):
    """Never include private origin metadata in a memory DTO."""
    return {k: v for k, v in item.items() if k != _PROOF}


def _seal(owner, item, origin):
    return fingerprint([owner, public(item), origin])


async def _messages(tx, owner, ids):
    """Use the unique USER row per archived run. No events, answers or other owners."""
    if not ids or not tx.normalized:
        return {}
    await tx.guard_owner(owner)
    query = (
        select(
            messages.c.run_id,
            messages.c.session_id,
            messages.c.sequence,
            messages.c.body,
            runs.c.body["meta"].label("access_meta"),
        )
        .join(runs)
        .where(
            messages.c.owner == owner,
            messages.c.role == "USER",
            messages.c.run_id.in_(ids),
            runs.c.session_id == messages.c.session_id,
            runs.c.turn_seq * 2 - 1 == messages.c.sequence,
            runs.c.version == 1,
            runs.c.body["phase"].as_string() == "archived",
        )
    )
    return {row.run_id: row for row in await tx.execute(query)}


def _witness(row):
    return fingerprint([row.session_id, row.run_id, row.sequence, row.body, row.access_meta])


async def bind(tx, owner, rev, sources, topic):
    """Mirror MemoryConsolidation.bindSupport without retaining any extra quotes."""
    require = history.require
    kind = sources[0]["source_kind"]
    require(
        1 <= len(sources) <= 6
        and rev["scope_type"] in {"USER", "TOPIC"}
        and (rev["scope_type"] != "TOPIC" or isinstance(topic, str) and topic.strip())
        and rev["kind"] in {"PREFERENCE", "GOAL", "PROFILE"}
        and kind in {"AUTO_EXTRACTED", "EXPLICIT_DECLARATION"},
        UNSUPPORTED,
    )
    sid = history.uid(sources[0]["origin_session_id"])
    ids = {history.uid(src["origin_run_id"]) for src in sources}
    require(len(ids) == len(sources))
    rows = await _messages(tx, owner, ids)
    require(rows.keys() == ids)
    witnesses, deadlines, message_ids = {}, [], set()
    topic_seen = topic is None
    for src in sources:
        rid = src["origin_run_id"]
        row = rows[rid]
        meta, msg = row.access_meta, row.body
        # A personal item must not become a new access path to a protected video.
        require(
            row.session_id == src["origin_session_id"] == sid
            and src["source_kind"] == kind
            and meta.get("historyAccess") == []
            and not meta.get("videoId"),
            UNSUPPORTED,
        )
        quote = src.get("declaration")
        message_id = history.uid(src.get("origin_message_id"))
        require(
            message_id not in message_ids
            and msg["id"] == message_id
            and msg["role"] == "USER"
            and msg["runId"] == rid
            and msg["sequence"] == row.sequence
            and history.digest(msg["text"]) == src.get("origin_message_hash")
            and isinstance(quote, str)
            and quote.strip()
            and java_length(quote) <= 1024
            and quote in msg["text"]
            and history.digest(quote) == src["content_hash"]
        )
        message_ids.add(message_id)
        topic_seen = topic_seen or topic in quote
        expires = history.timestamp(src["source_expires_at"])
        deadlines.extend((expires, meta["javaExpiresAt"]))
        source_id = history.uid(src["source_id"])
        require(source_id not in witnesses)
        witnesses[source_id] = dict(
            run=rid,
            message=message_id,
            witness=_witness(row),
            quoteHash=src["content_hash"],
            expiresAt=expires,
        )
    require(topic_seen)
    if rev["expires_at"]:
        deadlines.append(history.timestamp(rev["expires_at"]))
    expiry = min(map(datetime.fromisoformat, deadlines))
    require(expiry > datetime.now(UTC), "JAVA_MIGRATION_EXPIRED")
    origin = dict(
        session=sid,
        run=max(rows.values(), key=lambda r: r.sequence).run_id,
        version=rev["version"],
        observed=history.timestamp(rev["created_at"]),
        explicit=kind == "EXPLICIT_DECLARATION",
        policy=POLICY,
        supports=witnesses,
    )
    return origin, expiry


def seal(owner, item, origin):
    item[_PROOF] = _seal(owner, item, origin)


async def supported(tx, owner, items):
    """Revalidate all attached sources in batches, preserving order and ordinary memory costs."""
    bound = [item for item in items if _PROOF in item]
    if not bound:
        return items
    valid = set()
    for start in range(0, len(bound), 64):
        batch = bound[start : start + 64]
        origins = await tx.get_many(owner, ORIGINS, [item["id"] for item in batch])
        checks = {}
        for item in batch:
            mid = item["id"]
            origin = origins.get(mid)
            if origin and _seal(owner, item, origin) == item[_PROOF]:
                checks[mid] = list(origin["supports"].values())
        rows = await _messages(tx, owner, {ref["run"] for refs in checks.values() for ref in refs})
        live = {rid: _witness(row) for rid, row in rows.items()}
        for mid, refs in checks.items():
            if refs and all(live.get(ref["run"]) == ref["witness"] for ref in refs):
                valid.add(mid)
    now = datetime.now(UTC)
    return [
        item
        for item in items
        if _PROOF not in item
        or item["id"] in valid
        and datetime.fromisoformat(item["content"]["expiresAt"]) > now
    ]
