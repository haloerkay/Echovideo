"""Rebuild Java compaction dependencies from originals, never from generated prose."""

import json
import re
from datetime import UTC, datetime

from sqlalchemy import select

from . import java_history as h
from .contracts import AgentError
from .java_history import require
from .ledger import fingerprint
from .storage_relational import messages, runs

NAMESPACE = "java_projection"
MAX_DIRECT, MAX_PROJECTIONS, MAX_TURNS = 16, 128, 256
UNSUPPORTED = "JAVA_MIGRATION_UNSUPPORTED_MEMORY_SCOPE"


def _quoted(value):
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    def escape(m):
        if m[0].startswith("\\"):
            return m[0][:2] + m[0][2:].upper()
        cp = ord(m[0]) - 65536
        return f"\\u{0xD800 + (cp >> 10):04X}\\u{0xDC00 + (cp & 1023):04X}"

    # Escape actual controls only. Do not rewrite a literal backslash-u sequence.
    return re.sub(r"\\\\|\\u[0-9a-f]{4}|[\U00010000-\U0010ffff]", escape, raw)


def _instant(at, numeric):
    at = datetime.fromisoformat(at).astimezone(UTC)
    if numeric:
        return f"{int(at.timestamp())}.{at.microsecond:06d}000"
    precision = (
        "seconds" if not at.microsecond else "milliseconds" if at.microsecond % 1000 == 0 else "microseconds"
    )
    return _quoted(at.isoformat(timespec=precision).replace("+00:00", "Z"))


def _plan_bytes(items, numeric=False):
    # CompactionPlanner hashes the typed List<MemoryTypes.Message>. Spring
    # uses UTC strings, standalone Jackson with JavaTimeModule uses seconds.
    rows = []
    for item in items:
        value = dict(
            id=item["id"],
            runId=item["runId"],
            sequence=item["sequence"],
            role=item["role"].lower(),
            text=item["text"],
        )
        rows.append(_quoted(value)[:-1] + ',"at":' + _instant(item["at"], numeric) + "}")
    return ("[" + ",".join(rows) + "]").encode("utf-8")


async def _turns(tx, owner, session, ids):
    """Bounded normalized reads. No event logs, generated summary or tool arguments."""
    require(tx.normalized and 0 < len(ids) <= MAX_TURNS)
    await tx.guard_owner(owner)
    stmt = (
        select(
            messages.c.run_id,
            messages.c.sequence,
            messages.c.role,
            messages.c.body,
            runs.c.turn_seq,
            runs.c.body["meta"].label("meta"),
            runs.c.body["memoryEpochs"].label("epochs"),
        )
        .join(runs)
        .where(
            messages.c.owner == owner,
            messages.c.session_id == session,
            messages.c.run_id.in_(ids),
            runs.c.session_id == session,
            runs.c.version == 1,
            runs.c.status.in_(("SUCCEEDED", "NEEDS_INPUT")),
            runs.c.body["phase"].as_string() == "archived",
        )
        .order_by(messages.c.sequence)
    )
    result = {}
    for r in await tx.execute(stmt):
        rid, item = r.run_id, r.body
        turn = result.setdefault(rid, dict(turn=r.turn_seq, messages=[], meta=r.meta, epochs=r.epochs))
        i = len(turn["messages"])
        require(i < 2 and r.role == ("USER", "ASSISTANT")[i] and r.sequence == 2 * r.turn_seq - 1 + i)
        require((item["role"], item["runId"], item["sequence"]) == (r.role, rid, r.sequence))
        turn["messages"].append(item)
    require(result.keys() == set(ids) and all(len(t["messages"]) == 2 for t in result.values()))
    return result


async def _rebuild(ledger, owner, run, session, pid, *, previous_epoch):
    keys = dict(t=run["tenant_id"], o=run["owner_user_id"], k=pid)
    found = await ledger.rows(
        """SELECT session_id,projection_kind,revision,from_seq,through_seq,source_history_version,
                  source_fingerprint,consent_epoch,erase_epoch,status,input_bytes,output_bytes,
                  message_count,expires_at,prompt_version,
                  CASE WHEN status='INVALID' AND CAST(content_json AS CHAR)='{}' THEN 1 ELSE 0 END AS cleared
           FROM agent_memory_projection WHERE tenant_id=:t AND owner_user_id=:o AND projection_id=:k""",
        **keys,
    )
    require(len(found) == 1)
    header = found[0]
    start, end, n = header["from_seq"], header["through_seq"], header["message_count"]
    sid = run["session_id"]
    # ProjectionChecks.eraseOwner clears the generated JSON but retains the
    # original edges. Rebuild those edges for audit only. A bad current
    # projection must still stop the import, as must a missing original.
    retired = previous_epoch and header["status"] == "INVALID" and header["cleared"] == 1
    require(
        header["session_id"] == sid
        and header["projection_kind"] == "SESSION"
        and (header["status"] == "READY" or retired)
        and header["revision"] > 0
        and header["prompt_version"] == "session-summary-v1"
        and 0 <= header["source_history_version"] <= session["history_version"]
        and 0 < start <= end < 2 * run["turn_seq"] - 1
        and start % 2 == 1
        and end % 2 == 0
        and 4 <= n == end - start + 1 <= MAX_TURNS * 2
        and 0 < header["output_bytes"] < header["input_bytes"] <= 4194304
    )
    rows = await ledger.rows(
        """SELECT d.run_id,d.message_id,d.source_hash,r.history_visible,r.session_id
           FROM agent_memory_projection_member d
           LEFT JOIN agent_run r ON r.tenant_id=d.tenant_id AND r.owner_user_id=d.owner_user_id AND r.run_id=d.run_id
           WHERE d.tenant_id=:t AND d.owner_user_id=:o AND d.projection_id=:k LIMIT 513""",
        **keys,
    )
    # A filtered inner join could silently drop an extra edge to an invalid source.
    require(len(rows) == n and all(r["history_visible"] == 1 and r["session_id"] == sid for r in rows))
    members = h._unique([(r["message_id"], (r["run_id"], r["source_hash"])) for r in rows])
    turns = await _turns(ledger.tx, owner, sid, {r["run_id"] for r in rows})
    items = [m for turn in turns.values() for m in turn["messages"]]
    require(len(items) == n and sum(len(m["text"].encode()) for m in items) <= header["input_bytes"])
    for seq, m in enumerate(items, start):
        require(m["sequence"] == seq and members.pop(m["id"], None) == (m["runId"], h.digest(m["text"])))
    require(not members)
    for numeric in (False, True):
        raw = _plan_bytes(items, numeric)
        if len(raw) == header["input_bytes"] and h.digest(raw) == header["source_fingerprint"]:
            break
    else:
        raise AgentError(h.MISMATCH, 409)
    expiry = min(
        datetime.fromisoformat(h.timestamp(value))
        for value in [header["expires_at"], *(t["meta"]["javaExpiresAt"] for t in turns.values())]
    )
    doc = dict(
        id=pid,
        session=sid,
        revision=header["revision"],
        epochs=[header["consent_epoch"], header["erase_epoch"]],
        through=end,
        expiresAt=expiry.isoformat(),
        source=header["source_fingerprint"],
        sources={k: fingerprint(t) for k, t in turns.items()},
    )
    if retired:
        doc["retired"] = True
        ledger.counts["retired_projections"] += 1
    await ledger.put(owner, NAMESPACE, pid, doc)
    ledger.counts["projections"] += 1
    ledger.counts["projection_members"] += n
    return fingerprint([owner, doc])


async def _closure(tx, owner, proof, *, importing_previous_epoch=False):
    """Follow only strictly earlier edges. Check every source once per traversal."""
    session = proof["session"]
    pending = proof["refs"]
    require(isinstance(pending, dict) and 0 < len(pending) <= MAX_DIRECT)
    edges = [(k, v, proof["turn"]) for k, v in pending.items()]
    visited, turns = {}, {}
    now = datetime.now(UTC)
    while edges:
        keys = {k for k, _, _ in edges} - visited.keys()
        require(len(keys) + len(visited) <= MAX_PROJECTIONS)
        if keys:
            docs = await tx.get_many(owner, NAMESPACE, keys)
            require(docs.keys() == keys)
            for pid, doc in docs.items():
                require(doc["session"] == session and doc["id"] == pid and doc["epochs"] == proof["epochs"])
                require(importing_previous_epoch or "retired" not in doc)
                require(datetime.fromisoformat(doc["expiresAt"]) > now, "JAVA_MIGRATION_EXPIRED")
                visited[pid] = (fingerprint([owner, doc]), doc["through"])
        for pid, seal, turn in edges:
            signature, end = visited[pid]
            require(signature == seal and end < turn * 2 - 1)
        if not keys:
            break
        ids = {rid for doc in docs.values() for rid in doc["sources"]} - turns.keys()
        require(len(ids) + len(turns) <= MAX_TURNS)
        if ids:
            turns.update(await _turns(tx, owner, session, ids))
        for doc in docs.values():
            require(all(fingerprint(turns[k]) == v for k, v in doc["sources"].items()))
        edges = []
        for rid in ids:
            turn = turns[rid]
            nested = turn["meta"].get("javaProjections", {})
            require(len(nested) <= MAX_DIRECT)
            if nested or turn["meta"].get("memoryRefs"):
                require(turn["epochs"] == proof["epochs"])
            edges.extend((k, v, turn["turn"]) for k, v in nested.items())
    return turns.values()


def proof(row):
    snap = row["snapshot"]
    return dict(
        refs=row["meta"]["javaProjections"],
        session=snap["sessionId"],
        turn=snap["turnSeq"],
        epochs=row.get("memoryEpochs"),
    )


async def bind(ledger, run, row, grants, session, owner, ids, current_epochs):
    if ids == []:
        return
    require(
        isinstance(ids, list)
        and 0 < len(ids) <= MAX_DIRECT
        and all(isinstance(i, str) for i in ids)
        and len(set(ids)) == len(ids)
        and ledger.stats["tables"]["agent_memory_projection"]
        and ledger.stats["tables"]["agent_memory_projection_member"],
        UNSUPPORTED,
    )
    # The archived boundary must match the header exactly in _closure, and
    # neither component can be ahead of the source account's current value.
    epochs = row["memoryEpochs"]
    require(all(old <= current for old, current in zip(epochs, current_epochs, strict=True)))
    previous_epoch = epochs != current_epochs
    seals = {}
    for pid in ids:
        h.uid(pid)
        key = (owner, pid)
        if key not in ledger.projection_seals:
            ledger.projection_seals[key] = await _rebuild(
                ledger, owner, run, session, pid, previous_epoch=previous_epoch
            )
        seals[pid] = ledger.projection_seals[key]
    row["meta"]["javaProjections"] = seals
    videos = set()
    # Bind all historical permissions to the consuming run so that the same
    # live bridge checks (including source versions) run on every read.
    for turn in await _closure(ledger.tx, owner, proof(row), importing_previous_epoch=previous_epoch):
        meta = turn["meta"]
        for src in [meta] if meta.get("videoId") else meta.get("historyAccess", []):
            vid = src["videoId"]
            videos.add(vid)
            require(vid in grants and (src["readable"] or not grants[vid]["readable"]) and len(videos) <= 32)
            if version := src.get("videoEvidence"):
                h.bind_video(grants, vid, version["sourceVersion"])


async def validate(tx, owner, conf, dependency):
    from .memory import validate_refs

    try:
        require(dependency["epochs"] == [conf["consentEpoch"], conf["eraseEpoch"]])
        sources = await _closure(tx, owner, dependency)
        for source in sources:
            if refs := source["meta"].get("memoryRefs"):
                await validate_refs(tx, owner, refs)
    except AgentError as exc:
        if not exc.code.startswith("JAVA_MIGRATION_"):
            raise
        raise AgentError("MEMORY_CONTEXT_CHANGED", 409) from None
    except (TypeError, KeyError, ValueError, AttributeError):
        raise AgentError("MEMORY_CONTEXT_CHANGED", 409) from None
