"""Offline v1 -> separate empty v2 database. Never switches a running service."""

import argparse
import asyncio
import hashlib
import json
import os

from sqlalchemy import func, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from .contracts import AgentError
from .ledger import ACTIVE, fingerprint
from .storage_due import project, published, queue
from .storage_relational import CORE, events, messages, require, runs
from .store import Store, docs

MISMATCH = "STORAGE_RECONCILIATION_FAILED"


async def _count(tx, table):
    return (await tx.execute(select(func.count()).select_from(table))).scalar_one()


async def _empty(tx):
    for table in (runs, events, messages, docs):
        if await _count(tx, table):
            return False
    return await _count(tx, queue) == 1  # Only the committed bootstrap marker.


async def _documents(tx, *, sessions):
    """Bound the offline working set. Do not load all run bodies for a tenant."""
    scope = docs.c.namespace == "sessions" if sessions else docs.c.namespace.not_in(CORE)
    offset = 0
    while True:
        page = (
            await tx.execute(
                select(docs)
                .where(scope)
                .order_by(docs.c.owner, docs.c.namespace, docs.c.name)
                .offset(offset)
                .limit(64)
            )
        ).all()
        if not page:
            return
        for row in page:
            yield row
        offset += len(page)


async def _walk(source, target, *, copy=False):
    totals = dict(sessions=0, runs=0, events=0, done=0, messages=0, keys=0, other_documents=0)
    transcript = hashlib.sha256()
    contents = hashlib.sha256()
    active = (
        await source.execute(
            select(func.count()).select_from(docs).where(docs.c.owner == "_", docs.c.namespace == "active")
        )
    ).scalar_one()
    totals["due_entries"] = 0
    site = await source.get("_", "schema", "site")
    async for d in _documents(source, sessions=True):
        require(isinstance(site, dict) and site.get("site"), MISMATCH)
        owner, sid, session = d.owner, d.name, d.body
        ids = session["runs"]
        require(
            set(session) == {"runs"} and isinstance(ids, list) and ids and len(set(ids)) == len(ids), MISMATCH
        )
        totals["sessions"] += 1
        for turn, rid in enumerate(ids, 1):
            row = await source.get(owner, "runs", rid)
            require(row is not None, MISMATCH)
            snap = row["snapshot"]
            require((snap["runId"], snap["sessionId"], snap["turnSeq"]) == (rid, sid, turn), MISMATCH)
            require(row["previous"] == (ids[turn - 2] if turn > 1 else None), MISMATCH)
            if snap["status"] in ACTIVE:
                marker = await source.get("_", "active", rid)
                expected = {"owner": owner, "deadline": row["deadline"]}
                if marker and marker.get("paused") is True:
                    require(row.get("phase") == "waiting_auth", MISMATCH)
                    expected["paused"] = True
                require(marker == expected, MISMATCH)
                active -= 1
            require(await source.get(owner, "traces", snap["traceId"]) == {"id": rid}, MISMATCH)
            key = row["key"]
            digest = fingerprint(row["request"])
            if key is not None:
                binding = await source.get(owner, "keys", key)
                require(binding and binding == {"id": rid, "hash": binding["hash"]}, MISMATCH)
                digest = binding["hash"]
                totals["keys"] += 1
            if copy:
                await target.add_run(owner, row, digest)
            else:
                actual = await target.get(owner, "runs", rid)
                require(actual and fingerprint(row) == fingerprint(actual), MISMATCH)
                if key is not None:
                    require(await target.get(owner, "keys", key) == binding, MISMATCH)
                transcript.update(fingerprint([owner, sid, turn, actual["messages"]]).encode())
                contents.update(fingerprint([owner, sid, turn, rid, digest, actual]).encode())
            totals["runs"] += 1
            totals["done"] += int(snap["status"] not in ACTIVE)
            totals["events"] += len(row["events"])
            totals["messages"] += len(row["messages"])
        if not copy:
            require(await target.get(owner, "sessions", sid) == session, MISMATCH)
    require(not active, MISMATCH)
    async for d in _documents(source, sessions=False):
        indexes = await project(source, d.owner, d.namespace, d.name, d.body)
        totals["due_entries"] += len(indexes)
        if copy:
            await target.put(d.owner, d.namespace, d.name, d.body)
        else:
            stored = (
                await target.execute(select(docs.c.body).where(target.scope(d.owner, d.namespace, d.name)))
            ).one_or_none()
            require(stored is not None, MISMATCH)
            actual = stored.body
            require(fingerprint(actual) == fingerprint(d.body), MISMATCH)
            contents.update(fingerprint([d.owner, d.namespace, d.name, actual]).encode())
            for expected in indexes:
                found = (
                    (
                        await target.execute(
                            select(queue).where(queue.c.queue == expected["queue"], queue.c.item_id == d.name)
                        )
                    )
                    .mappings()
                    .one_or_none()
                )
                require(found == expected, MISMATCH)
        totals["other_documents"] += 1
    # Detect extra sessions, orphan rows/keys and any missing page, even when IDs overlap across owners.
    for namespace in CORE:
        count = (
            await source.execute(select(func.count()).select_from(docs).where(docs.c.namespace == namespace))
        ).scalar_one()
        require(count == totals[namespace], MISMATCH)
    for table, key in ((runs, "runs"), (events, "events"), (messages, "messages"), (docs, "other_documents")):
        require(await _count(target, table) == totals[key], MISMATCH)
    require(await _count(target, queue) == totals["due_entries"] + 1, MISMATCH)
    done = (
        await target.execute(select(func.count()).select_from(events).where(events.c.is_done == 1))
    ).scalar_one()
    require(done == totals["done"], MISMATCH)
    return dict(**totals, message_digest=transcript.hexdigest(), content_hash=contents.hexdigest())


async def _check(old, new, *, copy=False):
    require(old is not new and not old.normalized and new.normalized, "STORAGE_PROFILE_MISMATCH")
    # Both writers are fenced. Source uses only SELECT. Even verification runs before target COMMIT.
    async with old.transaction() as source, new.transaction() as target:
        require(await published(target), MISMATCH)
        if copy and await _empty(target):
            await _walk(source, target, copy=True)
        # A replay on a populated destination can only verify it, never overwrite it.
        return await _walk(source, target)


async def migrate(old, new):
    """Copy a quiesced Python ledger and all its auxiliary documents, then compare each record."""
    return await _check(old, new, copy=True)


async def reconcile(old, new):
    return await _check(old, new)


async def rollback_check(old, new):
    """No destructive rollback. Refuse switching back once either side has diverged."""
    return dict(await reconcile(old, new), rollback_safe=True)


async def run(action, source_url, target_url):
    require(source_url != target_url, "STORAGE_PROFILE_MISMATCH")
    for value in (source_url, target_url):
        url = make_url(value)
        require(
            url.drivername in {"sqlite+aiosqlite", "mysql+asyncmy"}
            and url.database
            and ":memory:" not in url.database
            and url.query.get("mode") != "memory",
            "STORAGE_PERSISTENT_DATABASE_REQUIRED",
        )
    operation = {"migrate": migrate, "verify": reconcile, "rollback-check": rollback_check}[action]
    source = Store(source_url)
    target = Store(target_url, normalized=True)
    try:
        await source.start(existing=True)
        await target.start(existing=action != "migrate")
        return await operation(source, target)
    finally:
        try:
            await target.close()
        finally:
            await source.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("migrate", "verify", "rollback-check"))
    args = parser.parse_args()
    try:
        result = asyncio.run(
            run(args.action, os.environ["ECHO_MIGRATION_SOURCE"], os.environ["ECHO_MIGRATION_TARGET"])
        )
    except AgentError as exc:
        raise SystemExit(exc.code) from None
    except (SQLAlchemyError, KeyError, ValueError, TypeError, OSError, AttributeError):
        raise SystemExit("STORAGE_MIGRATION_FAILED") from None
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
