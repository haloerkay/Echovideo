"""Offline delta writer for a locked candidate verified by java_cutover.sync.

The source has no single transaction watermark across all imported resources.
Rebuild every expected value and compare it, rather than filtering on timestamps.
Only identities (one digest per projected key) survive between batches.
"""

from datetime import datetime

from sqlalchemy import select, text, tuple_, update

from . import java_history as history
from .java_history import require
from .java_migration import MARKER, LedgerImport
from .ledger import fingerprint, stamp
from .storage_relational import _body, runs
from .store import docs

CONFLICT = "JAVA_CUTOVER_HISTORY_CONFLICT"


def _digest(key):
    return bytes.fromhex(fingerprint(key))


def check_history(old, new):
    """Allow session appends and draft lifecycle changes. Never relax an archived answer's grants."""
    before, after = old["javaHistory"], new["javaHistory"]
    require(after["version"] >= before["version"], CONFLICT)
    for field in ("version", "generation", "history_version", "session_epoch"):
        require(after["session"][field] >= before["session"][field], CONFLICT)
    for field in ("expiresAt", "eventsExpireAt"):
        require(datetime.fromisoformat(after[field]) <= datetime.fromisoformat(before[field]), CONFLICT)

    def immutable(row):
        archive = dict(row["javaHistory"])
        for field in ("version", "session", "draft", "draftHash", "expiresAt", "eventsExpireAt"):
            archive.pop(field, None)
        meta = dict(row["meta"])
        for field in ("javaExpiresAt", "javaEventsExpireAt"):
            meta.pop(field, None)
        return fingerprint({**row, "meta": meta, "javaHistory": archive})

    require(immutable(old) == immutable(new), CONFLICT)


def check_document(ns, old, new):
    """A source rollback cannot look like a new revision or lift a privacy restriction."""
    if ns == "sessions":
        require(new["runs"][: len(old["runs"])] == old["runs"], CONFLICT)
    elif ns == "memory":
        require(new["version"] > old["version"] and new["sequence"] > old["sequence"], CONFLICT)
    elif ns == "prefs":
        for field in ("version", "sequence", "consentEpoch", "eraseEpoch"):
            require(new[field] >= old[field], CONFLICT)
        if any(new[k] != old[k] for k in ("mode", "autoExtract")):
            require(new["version"] > old["version"] and new["consentEpoch"] > old["consentEpoch"], CONFLICT)
    elif ns == "memory_tombstones":
        require(new["version"] >= old["version"] and new["eraseEpoch"] >= old["eraseEpoch"], CONFLICT)
    elif ns == "java_projection":
        require(not old.get("retired") or new.get("retired"), CONFLICT)
        for field in ("id", "session", "revision", "epochs", "through", "source"):
            require(new[field] == old[field], CONFLICT)
    elif ns == "java_notes_job":
        for field in ("id", "owner", "identity", "root"):
            require(new[field] == old[field], CONFLICT)
        require(new["version"] > old["version"] and new["generation"] >= old["generation"], CONFLICT)
        if old["status"] in {"STALE", "REVOKED"} and new["status"] == "READY":
            require(new["generation"] > old["generation"], CONFLICT)


async def _keys(tx, table):
    """Walk the primary index without loading object bodies or retaining a cursor over DML."""
    cols = list(table.primary_key.columns)
    after = None
    while True:
        query = select(*cols).order_by(*cols).limit(128)
        if after is not None:
            query = query.where(tuple_(*cols) > after)
        batch = (await tx.execute(query)).all()
        if not batch:
            return
        for row in batch:
            yield tuple(row)
        after = tuple(batch[-1])


class DeltaImport(LedgerImport):
    """Use the original projector, object checks, mapping and seal format."""

    async def apply(self):
        self.writes = dict(
            runs_added=0,
            runs_updated=0,
            runs_removed=0,
            documents_added=0,
            documents_updated=0,
            documents_removed=0,
            seal_updated=False,
        )
        await self._remove_missing_runs()
        self.seen = set()
        await self.process()
        return self.writes

    async def _remove_missing_runs(self):
        # Remove entire missing turns before session membership, unique slot
        # and idempotency checks. FK cascades remove only their own children.
        retained = set()
        query = text("SELECT tenant_id,owner_user_id,run_id FROM agent_run")
        async with self.db.stream(query) as stream:
            async for row in stream.mappings():
                owner = self.actor(row).owner
                retained.add(_digest((owner, history.uid(row["run_id"]))))
        require(len(retained) == self.stats["tables"]["agent_run"], history.MISMATCH)
        self.removed_ids = set()
        async for owner, rid in _keys(self.tx, runs):
            if _digest((owner, rid)) not in retained:
                self.removed_ids.add(_digest(rid))
                await self.tx.delete(owner, "runs", rid)
                self.writes["runs_removed"] += 1

    async def write_run(self, owner, row):
        rid = row["snapshot"]["runId"]
        old = await self.tx.get(owner, "runs", rid)
        if old is None:
            require(_digest(rid) not in self.removed_ids, CONFLICT)
            await super().write_run(owner, row)
            self.writes["runs_added"] += 1
            return
        require(old.version == 1 and old["phase"] == row["phase"] == "archived", CONFLICT)
        if fingerprint(old) == fingerprint(row):
            return
        check_history(old, row)
        # Version 1 denotes a pristine offline projection. The outer receipt
        # is our CAS, not a live writer's append-only version transition.
        changed = await self.tx.execute(
            update(runs)
            .where(runs.c.owner == owner, runs.c.run_id == rid, runs.c.version == 1)
            .values(body=_body(row), updated_at=stamp())
        )
        require(changed.rowcount == 1, CONFLICT)
        self.writes["runs_updated"] += 1

    async def write_document(self, owner, ns, key, data):
        address = (owner, ns, key)
        identity = _digest(address)
        require(identity not in self.seen, history.MISMATCH)
        self.seen.add(identity)
        if address == MARKER:
            # The seal is the final projection, before per-table counts.
            # Includes removed artifacts, note bindings, origins and projections.
            async for prior in _keys(self.tx, docs):
                if _digest(prior) not in self.seen:
                    require(prior[1] not in ("prefs", "memory_tombstones"), CONFLICT)
                    if prior[1] == "memory":
                        require(_digest((prior[0], "memory_tombstones", prior[2])) in self.seen, CONFLICT)
                    await self.tx.delete(*prior)
                    self.writes["documents_removed"] += 1
        old = await self.tx.get(*address)
        if old is not None and fingerprint(old) == fingerprint(data):
            return
        if ns == "memory":
            require(not await self.tx.get(owner, "memory_tombstones", key), CONFLICT)
        if old is not None:
            check_document(ns, old, data)
        await self.tx.put(*address, data)
        if address == MARKER:
            self.writes["seal_updated"] = True
        else:
            self.writes["documents_added" if old is None else "documents_updated"] += 1
