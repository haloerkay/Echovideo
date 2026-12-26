"""Owner-scoped Trace maintenance. No exporter, background recovery, or API starts here.

Use the same ECHO_DATABASE, ECHO_STORAGE_NORMALIZED and bridge settings as the
service. Stop writers before running this CLI. Supply a current website identity
via ECHO_TRACE_OPS_TOKEN only. A replay queues metadata for the normal exporter.
"""

import argparse
import asyncio
import json
import os
import re
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import or_, select

from . import chat_digest, memory, telemetry
from .config import Settings
from .contracts import AgentError
from .ledger import ACTIVE, fingerprint, stamp
from .message_visibility import Visibility, guarded
from .storage_relational import check_run, runs
from .store import docs

REASONS = frozenset(
    {
        "TIMEOUT",
        "HTTP_STATUS",
        "TRANSPORT",
        "FILE_IO",
        "OTLP_REJECTED",
        "TRACE_TOO_LARGE",
        "INVALID_DATA",
        "EXPORT_FAILED",
        "INVALID_OUTBOX",
        "ATTEMPTS_EXHAUSTED",
        "STALE_REPLAY",
    }
)
MAX_BATCH = 100
_CLI_CODES = {
    "INVALID_REQUEST",
    "UNAUTHORIZED",
    "AUTH_CONTEXT_EXPIRED",
    "FORBIDDEN",
    "RUN_NOT_FOUND",
    "TRACE_NOT_FOUND",
    "MEMORY_CONTEXT_CHANGED",
    "VIDEO_VERSION_CHANGED",
    "STORAGE_FENCED",
    "STORAGE_PROFILE_MISMATCH",
    "STORAGE_VERSION_CONFLICT",
    "STORAGE_SOURCE_NOT_FOUND",
    "STORAGE_CORRUPT",
    "TRACE_TOO_LARGE",
}


def _require(ok):
    if not ok:
        raise AgentError("INVALID_REQUEST")


def _id(value):
    try:
        _require(isinstance(value, str) and str(UUID(value)) == value)
        return value
    except ValueError:
        raise AgentError("INVALID_REQUEST") from None


def _instant(value):
    try:
        dt = datetime.fromisoformat(value)
        _require(dt.tzinfo is not None)
        return dt.astimezone(UTC).isoformat()
    except (ValueError, OverflowError, TypeError):
        raise AgentError("INVALID_REQUEST") from None


def _query(owner, normalized, *, run_id=None, reason=None, since=None, before=None, cursor=None, limit):
    """Read one keyset page, scoped by the run, without fetching any run content."""
    _require(type(limit) is int and 1 <= limit <= MAX_BATCH)
    dead = docs.alias("dead")
    rid = dead.c.name
    failed = dead.c.body["failedAt"].as_string()
    if normalized:
        scope = runs.c.owner == owner
        join = dead.join(runs, runs.c.run_id == rid)
    else:
        scope = (docs.c.owner == owner) & (docs.c.namespace == "runs")
        join = dead.join(docs, docs.c.name == rid)
    stmt = (
        select(rid, dead.c.body)
        .select_from(join)
        .where(
            scope,
            dead.c.owner == telemetry.DEAD[0],
            dead.c.namespace == telemetry.DEAD[1],
        )
    )
    if run_id is not None:
        stmt = stmt.where(rid == _id(run_id))
    if reason is not None:
        _require(isinstance(reason, str) and reason in REASONS)
        stmt = stmt.where(dead.c.body["reason"].as_string() == reason)
    if since is not None:
        stmt = stmt.where(failed >= _instant(since))
    if before is not None:
        stmt = stmt.where(failed < _instant(before))
    if cursor is not None:
        _require(isinstance(cursor, str) and len(cursor) <= 80)
        at, _, key = cursor.partition("|")
        at = _instant(at)
        stmt = stmt.where(or_(failed > at, (failed == at) & (rid > _id(key))))
    return stmt.order_by(failed, rid).limit(limit + 1)


def _summary(rid, marker):
    # Corrupt records must not turn the operations interface into a content reader.
    try:
        if (
            not isinstance(marker, dict)
            or marker.keys() != {"attempts", "reason", "failedAt"}
            or type(marker["attempts"]) is not int
            or not 0 <= marker["attempts"] <= telemetry.MAX_ATTEMPTS
            or not isinstance(marker["reason"], str)
            or marker["reason"] not in REASONS
            or _instant(marker["failedAt"]) != marker["failedAt"]
        ):
            raise AgentError("STORAGE_CORRUPT", 409)
        return {"runId": _id(rid), **marker}
    except AgentError:
        raise AgentError("STORAGE_CORRUPT", 409) from None


async def _legacy_access(tx, owner, meta):
    """Older nested access records are separate from the run's flattened memory grants."""
    if grants := meta.get("historyMemory"):
        await Visibility(tx, owner).validate(grants)
    if refs := meta.get("memoryRefs"):
        await memory.validate_refs(tx, owner, refs)
    if guard := meta.get("chatDigest"):
        if not await chat_digest.authorized(tx, owner, guard.get("epochs")):
            raise AgentError("MEMORY_CONTEXT_CHANGED", 409)
    if overview := meta.get("memoryOverview"):
        conf = await memory.settings(tx, owner)
        if conf["mode"] != "ON" or overview != [conf["sequence"], conf["consentEpoch"], conf["eraseEpoch"]]:
            raise AgentError("MEMORY_CONTEXT_CHANGED", 409)
    for grant in meta.get("historyAccess", []):
        await _legacy_access(tx, owner, grant)


class TraceOps:
    """Allowed operations on one authenticated account, never on an operator-selected tenant."""

    def __init__(self, svc, principal):
        self.svc = svc
        self.principal = principal

    async def _actor(self):
        p = await self.svc.bridge.principal(self.principal.token)
        if p.owner != self.principal.owner:
            raise AgentError("FORBIDDEN", 403)
        return p

    async def list(self, *, limit=25, **filters):
        p = await self._actor()
        query = _query(p.owner, self.svc.store.normalized, limit=limit, **filters)
        async with self.svc.store.transaction() as tx:
            rows = (await tx.execute(query)).all()
        items = [_summary(rid, marker) for rid, marker in rows[:limit]]
        cursor = f"{items[-1]['failedAt']}|{items[-1]['runId']}" if len(rows) > limit else None
        return dict(items=items, nextCursor=cursor)

    async def _requeue(self, item):
        rid = item["runId"]
        p = await self._actor()
        owner = p.owner
        svc = self.svc
        # Authorization can involve remote I/O. Never wait for it with a SQL guard held.
        original = await svc.store.get(owner, "runs", rid)
        if not original:
            raise AgentError("TRACE_NOT_FOUND", 404)
        version = telemetry.replay_version(original)
        await svc.record(p, rid)
        check_run(original, rid)
        snap = original["snapshot"]
        tid = snap["traceId"]
        if (
            not original.get("exportTrace")
            or snap["status"] in ACTIVE
            or not isinstance(tid, str)
            or not re.fullmatch("[0-9a-f]{32}", tid)
        ):
            raise AgentError("TRACE_NOT_FOUND", 404)
        telemetry.render(original)
        await self._actor()
        async with svc.store.transaction() as tx:
            await tx.guard_owner(owner)
            row = await tx.get(owner, "runs", rid)
            session = await tx.get(owner, "sessions", snap["sessionId"])
            i = snap["turnSeq"] - 1
            if (
                not row
                or not session
                or session["runs"][i : i + 1] != [rid]
                or await tx.get(owner, "traces", tid) != {"id": rid}
            ):
                raise AgentError("TRACE_NOT_FOUND", 404)
            if telemetry.replay_version(row) != version:
                raise AgentError("STORAGE_VERSION_CONFLICT", 409)
            if guarded(row):
                if await Visibility(tx, owner).allowed(row) is None or (
                    row["meta"].get("memoryOverview") and (await memory.settings(tx, owner))["mode"] != "ON"
                ):
                    raise AgentError("MEMORY_CONTEXT_CHANGED", 409)
            for grant in row["meta"].get("historyAccess", []):
                await _legacy_access(tx, owner, grant)
            audit = await tx.get(owner, telemetry.REPLAY, rid)
            marker = await tx.get(*telemetry.DEAD, rid)
            if marker is None:
                return False
            if item != _summary(rid, marker) or await tx.get_many(*telemetry.OUTBOX, [rid]):
                raise AgentError("STORAGE_VERSION_CONFLICT", 409)
            # Older dead letters predate the quarantine revision. They still
            # require a matching terminal record across authorization and CAS.
            if audit is not None and (
                not isinstance(audit, dict)
                or audit.get("version") != version
                or audit.get("failedAt") != item["failedAt"]
                or type(audit.get("count")) is not int
                or audit["count"] < 0
            ):
                raise AgentError("STORAGE_VERSION_CONFLICT", 409)
            now = stamp()
            await tx.put(
                owner,
                telemetry.REPLAY,
                rid,
                dict(
                    version=version,
                    count=(audit["count"] if audit else 0) + 1,
                    replayedAt=now,
                ),
            )
            await tx.put(
                *telemetry.OUTBOX, rid, dict(owner=owner, next=now, attempts=0, replayVersion=version)
            )
            await tx.delete(*telemetry.DEAD, rid)
        return True

    async def replay(
        self, *, run_id=None, batch_size=None, reason=None, since=None, before=None, cursor=None
    ):
        _require((run_id is None) != (batch_size is None))
        if not (self.svc.settings.otlp_url or self.svc.settings.trace_dir):
            raise AgentError("TRACE_UNAVAILABLE", 503)
        page = await self.list(
            run_id=run_id,
            reason=reason,
            since=since,
            before=before,
            cursor=cursor,
            limit=1 if run_id is not None else batch_size,
        )
        queued, rejected = 0, 0
        for item in page["items"]:
            try:
                queued += int(await self._requeue(item))
            except AgentError as exc:
                if run_id is not None or exc.status in (401, 503):
                    raise
                rejected += 1
        return dict(queued=queued, rejected=rejected, nextCursor=page["nextCursor"])

    async def prune(self, *, older_than_days, limit=25, reason=None, cursor=None):
        _require(type(older_than_days) is int and 1 <= older_than_days <= 36500)
        before = (datetime.now(UTC) - timedelta(days=older_than_days)).isoformat()
        page = await self.list(limit=limit, reason=reason, before=before, cursor=cursor)
        owner = self.principal.owner
        removed = 0
        async with self.svc.store.transaction() as tx:
            await tx.guard_owner(owner)
            for item in page["items"]:
                rid = item["runId"]
                marker = await tx.get(*telemetry.DEAD, rid)
                if marker and item == _summary(rid, marker):
                    await tx.delete(*telemetry.DEAD, rid)
                    audit = await tx.get(owner, telemetry.REPLAY, rid)
                    if isinstance(audit, dict) and not audit.get("count"):
                        await tx.delete(owner, telemetry.REPLAY, rid)
                    elif isinstance(audit, dict) and type(audit.get("count")) is int:
                        await tx.put(owner, telemetry.REPLAY, rid, {"count": audit["count"]})
                    removed += 1
        return dict(removed=removed, nextCursor=page["nextCursor"])


async def _run(command, owner, params):
    from .service import Service

    token = os.environ.get("ECHO_TRACE_OPS_TOKEN")
    if not token:
        raise AgentError("UNAUTHORIZED", 401)
    # Exclusive maintenance access even when the deployment normally pools connections.
    cfg = replace(
        Settings.env(), storage_pooled=False, worker_leases=False, process_role="all", sse_redis_url=None
    )
    svc = Service(cfg)
    try:
        await svc.store.start(existing=True)
        try:
            if await svc.store.get("_", "schema", "site") != {
                "site": fingerprint(svc.bridge.base_url or "isolated-demo")
            }:
                raise AgentError("STORAGE_PROFILE_MISMATCH", 409)
            principal = await svc.bridge.principal(token)
            if owner is not None and owner != principal.owner:
                raise AgentError("FORBIDDEN", 403)
            ops = TraceOps(svc, principal)
            return await getattr(ops, command)(**params)
        finally:
            await svc.store.close()
    finally:
        await svc.client.aclose()


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, '{"code":"INVALID_REQUEST"}\n')


def main():
    parser = _Parser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("list", "replay", "prune"):
        cmd = sub.add_parser(command, allow_abbrev=False)
        cmd.add_argument("--owner", help="Optional internal owner ID, must match the current identity")
        cmd.add_argument("--reason", choices=sorted(REASONS))
        cmd.add_argument("--cursor")
        if command != "prune":
            cmd.add_argument("--since", help="Inclusive ISO-8601 timestamp with offset")
            cmd.add_argument("--before", help="Exclusive ISO-8601 timestamp with offset")
        if command == "replay":
            target = cmd.add_mutually_exclusive_group(required=True)
            target.add_argument("--run-id")
            target.add_argument("--batch-size", type=int)
        else:
            cmd.add_argument("--limit", type=int, default=25)
        if command == "prune":
            cmd.add_argument("--older-than-days", type=int, required=True)
    options = vars(parser.parse_args())
    try:
        result = asyncio.run(_run(options.pop("command"), options.pop("owner"), options))
    except AgentError as exc:
        error = exc.code if exc.code in _CLI_CODES else "TRACE_UNAVAILABLE"
    except Exception:
        error = "TRACE_UNAVAILABLE"
    else:
        print(json.dumps(result))
        return
    print(json.dumps(dict(code=error)), file=sys.stderr)
    raise SystemExit(1)


if __name__ == "__main__":
    main()
