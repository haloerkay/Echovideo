"""Verify two stopped, side-by-side imports. Never update the serving copy or route traffic.

Record baseline before resuming Java writes and stage into a second, empty
database. At each further freeze, sync only that sealed candidate with the
previous review receipt. Recover a lost receipt under the same freeze. Review
every page of the business-key delta, then check with the approved digest.
"""

import argparse
import asyncio
import hashlib
import json
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path

from sqlalchemy import inspect, select, text, tuple_
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from . import java_migration as migration
from .contracts import AgentError
from .java_history import MISMATCH, SCHEMA, require
from .ledger import fingerprint
from .storage_due import published, queue
from .storage_relational import events, messages, runs
from .store import Store, docs

VERSION = "java-cutover-v1"
BATCH = 32
TABLES = (docs, runs, events, messages, queue)
EXPECTED = {t.name for t in TABLES}
BASE_CHANGED = "JAVA_CUTOVER_BASELINE_CHANGED"
NOT_APPROVED = "JAVA_CUTOVER_REVIEW_REQUIRED"
NOT_EMPTY = "JAVA_MIGRATION_TARGET_NOT_EMPTY"
CANDIDATE_CHANGED = "JAVA_CUTOVER_CANDIDATE_CHANGED"


def _check(action, baseline, approve, offset, limit, previous=None):
    require(action in ("baseline", "stage", "check", "sync", "recover"), SCHEMA)
    for required, value in (
        (action != "baseline", baseline),
        (action == "check", approve),
        (action == "sync", previous),
    ):
        require(
            isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) if required else value is None,
            SCHEMA,
        )
    require(type(offset) is int and 0 <= offset < 2**63 and type(limit) is int and 1 <= limit <= 100, SCHEMA)


async def _identity(conn):
    if conn.dialect.name == "sqlite":
        path = Path(conn.engine.url.database).resolve()
        stat = path.stat()
        return fingerprint(["sqlite", stat.st_dev, stat.st_ino])
    instance, database = (await conn.execute(text("SELECT @@server_uuid, DATABASE()"))).one()
    require(instance and database, SCHEMA)
    return fingerprint(["mysql", instance, database.casefold()])


@asynccontextmanager
async def _source(url):
    engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
            await conn.execute(text("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY"))
            yield conn, await migration.inventory(conn), await _identity(conn)
    finally:
        await engine.dispose()


@asynccontextmanager
async def _target(url, *, create=False, writable=False):
    writable = create or writable
    parsed = make_url(url)
    if parsed.drivername == "sqlite+aiosqlite":
        require(not parsed.query and not parsed.database.startswith("file:"), SCHEMA)
        require(create or Path(parsed.database).is_file(), "STORAGE_SOURCE_NOT_FOUND")
    store = Store(url, normalized=True)
    try:
        # An existing sealed database must not be bootstrapped or repaired.
        # In particular, never open a live pooled writer's metadata tables.
        async with store.engine.connect() as conn:
            tables = set(await conn.run_sync(lambda c: inspect(c).get_table_names()))
            views = await conn.run_sync(lambda c: inspect(c).get_view_names())
            require(not views and (tables == EXPECTED or (create and not tables)), SCHEMA)
        await store.start(existing=bool(tables))
        if store.mysql:
            access = "READ WRITE" if writable else "READ ONLY"
            await store.conn.execute(
                text(f"SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ, {access}")
            )
        elif not writable:
            await store.conn.execute(text("PRAGMA query_only=ON"))
        await store.conn.commit()
        async with store.transaction() as tx:
            # sqlite3 legacy mode does not start a transaction on SELECT.
            # Keep all keyset pages in a single snapshot for each database.
            if not store.mysql:
                await tx.execute(text("BEGIN IMMEDIATE" if writable else "BEGIN"))
            elif writable and not create:
                # Fence even an out-of-band writer during the compare/apply
                # window, before the first consistent read of the candidate.
                for table in TABLES:
                    keys = list(table.primary_key.columns)
                    async with tx.conn.stream(select(*keys).order_by(*keys).with_for_update()) as rows:
                        async for _ in rows.partitions(BATCH):
                            pass
            require(await published(tx), MISMATCH)
            identity = await _identity(tx.conn)
            yield tx, identity
            require(writable or not tx.dirty, MISMATCH)
    finally:
        await store.close()


async def _rows(tx, table):
    """Walk primary keys in index order, bounding JSON bodies held at once."""
    columns = list(table.primary_key.columns)
    after = None
    while True:
        query = select(table).order_by(*columns).limit(BATCH)
        if after is not None:
            query = query.where(tuple_(*columns) > after)
        batch = (await tx.execute(query)).mappings().all()
        if not batch:
            break
        for item in batch:
            key = tuple(item[c.name] for c in columns)
            require(after is None or key > after, MISMATCH)
            after = key
            yield key, dict(item)
        if len(batch) < BATCH:
            break


async def _baseline(tx, context):
    """Bind every stored column, including CAS versions, marker and retry queue."""
    digest = hashlib.sha256()
    digest.update(fingerprint(context).encode())
    for table in TABLES:
        async for _, item in _rows(tx, table):
            digest.update(fingerprint([table.name, item]).encode())
    return digest.hexdigest()


def _category(table, key):
    if table is docs:
        return (
            key[1]
            if key[1]
            in {
                "memory",
                "prefs",
                "topics",
                "memory_tombstones",
                "memory_origins",
                "java_projection",
                "java_notes_document",
                "java_notes_job",
                "java_notes_key",
                "java_notes_asset",
                "artifacts",
                "traces",
            }
            else "documents"
        )
    return {runs: "runs", events: "events", messages: "messages", queue: "queue"}[table]


async def _diff(current, candidate, offset, limit, *, validate=False):
    """List even incomplete snapshots for diagnostics. Only a validated receipt can be approved."""
    from .java_delta import CONFLICT, check_document, check_history

    counts = dict(added=0, modified=0, removed=0)
    ownership_changes = {"added": set(), "removed": set()}
    page = []
    total = 0
    for table in TABLES:
        left, right = _rows(current, table), _rows(candidate, table)
        a, b = await anext(left, None), await anext(right, None)
        while a or b:
            if b is None or a is not None and a[0] < b[0]:
                kind, key = "removed", a[0]
                a = await anext(left, None)
            elif a is None or b[0] < a[0]:
                kind, key = "added", b[0]
                b = await anext(right, None)
            else:
                key = a[0]
                # SQL write time is local to each import. Keep it in the full
                # seal, but do not claim every re-imported run changed.
                if table is runs:
                    a[1].pop("updated_at")
                    b[1].pop("updated_at")
                same = fingerprint(a[1]) == fingerprint(b[1])
                if validate and not same:
                    require(table is not events and table is not messages, CONFLICT)
                    if table is runs:
                        check_history(a[1]["body"], b[1]["body"])
                    elif table is docs:
                        check_document(key[1], a[1]["body"], b[1]["body"])
                a, b = await anext(left, None), await anext(right, None)
                if same or (table is docs and key == migration.MARKER):
                    continue
                kind = "modified"
            if validate and table is runs and kind in ownership_changes:
                ownership_changes[kind].add(key[1])
            if validate and table is docs and kind == "removed":
                require(key[1] != "prefs", CONFLICT)
                if key[1] == "memory_tombstones":
                    # Full restaging may report a physical purge but never a resurrection.
                    require(not await candidate.get(key[0], "memory", key[2]), CONFLICT)
            if offset <= total < offset + limit:
                page.append(
                    dict(change=kind, resource=_category(table, key), key_hash=fingerprint([table.name, key]))
                )
            counts[kind] += 1
            total += 1
    require(ownership_changes["added"].isdisjoint(ownership_changes["removed"]), CONFLICT)
    require(offset == 0 or offset < total, "JAVA_CUTOVER_BAD_OFFSET")
    return dict(
        counts=counts, total=total, items=page, next_offset=offset + limit if offset + limit < total else None
    )


async def _verify_or_stage(db, stats, tx, options, create):
    # Bootstrap DDL is outside the data transaction. An aborted import leaves
    # just the empty schema and due-index marker, both safe for a retry.
    seal = await tx.get(*migration.MARKER)
    writing = create and seal is None
    if writing:
        for table in (docs, runs, events, messages):
            require((await tx.execute(select(1).select_from(table).limit(1))).first() is None, NOT_EMPTY)
    else:
        require(seal, MISMATCH)
    await migration.LedgerImport(db, tx, stats, writing=writing, **options).process()


async def _receipt(base, target, baseline, target_id, offset, limit, *, validate=True):
    delta = await _diff(base, target, offset, limit, validate=validate)
    digest = await _baseline(target, [VERSION, baseline, target_id, delta["counts"]])
    return digest, delta


async def run(
    action,
    source,
    current,
    candidate=None,
    *,
    baseline=None,
    approve=None,
    previous=None,
    owners=None,
    object_dir=None,
    site="isolated-demo",
    offset=0,
    limit=50,
):
    """Offline service entry. Returns opaque approval evidence, never data rows."""
    _check(action, baseline, approve, offset, limit, previous)
    require(bool(current) and (candidate is None if action == "baseline" else bool(candidate)), SCHEMA)
    migration.check_urls(source, current)
    if candidate:
        migration.check_urls(source, candidate)
    settings = dict(owners=owners, root=object_dir, site=site)
    mapping = sorted(owners.items()) if owners is not None else None
    async with _source(source) as (db, stats, source_id), _target(current) as (base, base_id):
        require(source_id != base_id, SCHEMA)
        context = [VERSION, source_id, base_id, mapping, site]
        if action == "baseline":
            await _verify_or_stage(db, stats, base, settings, False)
            return dict(version=VERSION, baseline=await _baseline(base, context))
        require(await base.get(*migration.MARKER), BASE_CHANGED)
        require(baseline == await _baseline(base, context), BASE_CHANGED)
        async with _target(candidate, create=action == "stage", writable=action == "sync") as (
            target,
            target_id,
        ):
            require(target_id not in {source_id, base_id}, SCHEMA)
            extra = {}
            if action == "sync":
                from .java_delta import DeltaImport

                require(await target.get(*migration.MARKER), CANDIDATE_CHANGED)
                actual, _ = await _receipt(base, target, baseline, target_id, 0, 1, validate=False)
                require(previous == actual, CANDIDATE_CHANGED)
                extra["writes"] = await DeltaImport(db, target, stats, writing=True, **settings).apply()
            # Re-project from the same read-only source snapshot. Any mismatch
            # here, including an object changed during sync, rolls back the delta.
            await _verify_or_stage(db, stats, target, settings, action == "stage")
            receipt, delta = await _receipt(base, target, baseline, target_id, offset, limit)
            if action == "check":
                require(approve == receipt, NOT_APPROVED)
            return dict(
                version=VERSION,
                baseline=baseline,
                review=receipt,
                verified=action == "check",
                **delta,
                **extra,
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("baseline", "stage", "sync", "recover", "check"))
    parser.add_argument("--owners", help="Same owner mapping as java_migration")
    parser.add_argument("--baseline", help="Baseline digest recorded under the first write freeze")
    parser.add_argument("--approve", help="Reviewed stage digest, required for check")
    parser.add_argument("--previous", help="Exact previous candidate review digest, required for sync")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int, default=50)
    args = parser.parse_args()
    try:
        result = asyncio.run(
            run(
                args.action,
                os.environ["ECHO_MIGRATION_SOURCE"],
                os.environ["ECHO_MIGRATION_CURRENT"],
                None if args.action == "baseline" else os.environ["ECHO_MIGRATION_TARGET"],
                baseline=args.baseline,
                approve=args.approve,
                previous=args.previous,
                offset=args.offset,
                limit=args.limit,
                owners=migration.mapping(args.owners) if args.owners else None,
                object_dir=os.getenv("ECHO_JAVA_OBJECT_DIR"),
                site=os.getenv("ECHO_BRIDGE_URL") or "isolated-demo",
            )
        )
    except AgentError as error:
        if re.fullmatch("[A-Z_]{1,72}", error.code):
            raise SystemExit(error.code) from None
        raise SystemExit("JAVA_CUTOVER_FAILED") from None
    except Exception:
        # Driver messages and even malformed input URLs may contain credentials.
        raise SystemExit("JAVA_CUTOVER_FAILED") from None
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
