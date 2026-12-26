"""Work only with stopped imported candidates and the R16 synthetic Flyway snapshot."""

import asyncio
import json
import sys
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

import pytest
import test_java_cutover_v16
import test_java_memory_v15
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from test_java_migration_v13 import AT, DELETED, HTML, MID, OWNER, RID, TID, P

from echoagent import java_cutover as x
from echoagent import java_delta, java_history, java_migration
from echoagent.contracts import AgentError
from echoagent.store import Tx

world = test_java_cutover_v16.world


async def snapshot(url):
    async with x._target(url) as (tx, _):
        return await x._baseline(tx, ["all-columns"])


async def inject(url, sql):
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(sql))
    finally:
        await engine.dispose()


async def topic(world, value):
    await world.db.execute(text("UPDATE agent_memory_topic SET name=:name"), dict(name=value))


@pytest.mark.parametrize(
    "action,previous",
    [
        ("sync", None),
        ("sync", "x" * 64),
        ("sync", "A" * 64),
        ("sync", "b" * 63),
        ("sync", 2),
        ("stage", "1" * 64),
        ("baseline", "0" * 64),
        ("recover", "b" * 64),
        ("check", "1" * 64),
    ],
)
def test_strict_receipt_format_and_scope(action, previous):
    with pytest.raises(AgentError, match=x.SCHEMA):
        x._check(
            action,
            None if action == "baseline" else "a" * 64,
            "b" * 64 if action == "check" else None,
            0,
            10,
            previous,
        )


@pytest.mark.parametrize("action", ["recover", "sync"])
async def test_no_implicit_candidate_creation(world, action):
    filename = Path(make_url(world.new).database)
    with pytest.raises(AgentError, match="STORAGE_SOURCE_NOT_FOUND"):
        await world.step(action, previous=world.token if action == "sync" else None)
    assert not filename.exists()


async def test_repeated_sync_skips_sql_writes_and_only_updates_changed_rows(world, monkeypatch):
    stage = await world.step()
    old = await snapshot(world.old)
    writes = []
    execute = Tx.execute

    async def capture(self, statement, *args, **kwargs):
        if getattr(statement, "is_dml", False):
            writes.append((statement.table.name, statement.is_update))
        return await execute(self, statement, *args, **kwargs)

    monkeypatch.setattr(Tx, "execute", capture)
    before = await world.step("sync", previous=stage["review"])
    assert not any(before["writes"].values()) and not writes
    assert before["review"] == stage["review"]
    await topic(world, "private-topic-1")
    first = await world.step("sync", previous=before["review"])
    assert writes == [(x.docs.name, True)] * 2  # one topic and the seal
    assert first["counts"] == dict(added=0, modified=1, removed=0)
    assert first["writes"]["documents_updated"] == 1 and first["writes"]["seal_updated"]
    assert first["review"] != before["review"] and not first["verified"]
    assert not any(s in json.dumps(first) for s in ("private-topic", TID, "alice", RID))
    writes.clear()
    with pytest.raises(AgentError, match=x.CANDIDATE_CHANGED):
        await world.step("sync", previous=before["review"])
    recovered = await world.step("recover")
    assert recovered["review"] == first["review"] and not recovered["verified"] and not writes
    with pytest.raises(AgentError, match=x.NOT_APPROVED):
        await world.step("check", approve=before["review"])
    assert not writes
    await world.db.execute(text("DELETE FROM agent_creator_draft"))
    world.stats["tables"]["agent_creator_draft"] = 0
    second = await world.step("sync", previous=first["review"], limit=1)
    assert writes == [(x.runs.name, True), (x.docs.name, True)]
    assert second["writes"]["runs_updated"] == 1 and second["counts"]["modified"] == 2
    page = await world.step("recover", offset=second["next_offset"], limit=1)
    assert page["review"] == second["review"] and page["next_offset"] is None
    assert {second["items"][0]["resource"], page["items"][0]["resource"]} == {"topics", "runs"}
    assert (await world.step("check", approve=second["review"]))["verified"]
    assert await snapshot(world.old) == old


@pytest.mark.parametrize(
    "tamper",
    [
        "UPDATE echo_runs_v2 SET updated_at='late'",
        "UPDATE echo_runs_v2 SET version=2",
        "UPDATE echo_events_v2 SET body='{}' WHERE sequence=1",
        "DELETE FROM echo_messages_v2 WHERE sequence=1",
        "INSERT INTO echo_due_queue_v2 VALUES ('active','late','somebody',0)",
        "DELETE FROM echo_documents_v1 WHERE name='java_import_v1'",
        "UPDATE echo_documents_v1 SET body='{}' WHERE namespace='topics'",
        "INSERT INTO echo_documents_v1 VALUES ('late','extra','private','{}')",
    ],
)
async def test_unaccounted_candidate_write_is_never_repaired(world, tamper):
    stage = await world.step()
    await topic(world, "source changed too")
    await inject(world.new, tamper)
    physical = await snapshot(world.new)
    with pytest.raises(AgentError, match=x.CANDIDATE_CHANGED):
        await world.step("sync", previous=stage["review"])
    assert physical == await snapshot(world.new)


@pytest.mark.parametrize("wrong", ["old", "alias", "copy", "mapping", "source"])
async def test_seal_not_transferable(world, wrong, tmp_path, monkeypatch):
    stage = await world.step()
    options = {}
    if wrong == "old":
        await inject(world.old, "UPDATE echo_runs_v2 SET updated_at='late'")
    elif wrong == "alias":
        options["candidate"] = world.old
    elif wrong == "copy":
        options["candidate"] = "sqlite+aiosqlite:///" + (tmp_path / "copy.db").as_posix()
        (tmp_path / "copy.db").write_bytes((tmp_path / "new.db").read_bytes())
    elif wrong == "mapping":
        options["owners"] = {("demo", "alice"): ("demo", "alice")}
    else:
        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def replacement(url):
            yield world.db, world.stats, "other"

        monkeypatch.setattr(x, "_source", replacement)
    await topic(world, "new")
    target = options.get("candidate", world.new)
    prior = await snapshot(target)
    with pytest.raises(AgentError):
        await world.step("sync", previous=stage["review"], **options)
    assert await snapshot(target) == prior


async def test_session_purge_and_multiple_pages_of_removed_documents(world):
    first = await world.step()
    records = [dict(**OWNER, id=str(uuid4()), value=f"topic-{n}") for n in range(260)]
    await world.db.execute(
        text("INSERT INTO agent_memory_topic VALUES (:tenant_id,:owner_user_id,:id,:value)"), records
    )
    world.stats["tables"]["agent_memory_topic"] += len(records)
    stage = await world.step("sync", previous=first["review"])
    assert stage["writes"]["documents_added"] == len(records)
    await world.db.execute(text("DELETE FROM agent_memory_topic WHERE topic_id<>:keep"), dict(keep=TID))
    world.stats["tables"]["agent_memory_topic"] -= len(records)
    for name in ("session", "run", "run_event", "message", "creator_draft", "artifact", "evidence"):
        await world.db.execute(text(f"DELETE FROM agent_{name}"))
        world.stats["tables"]["agent_" + name] = 0
    purged = await world.step("sync", previous=stage["review"])
    assert purged["writes"]["runs_removed"] == 1
    assert purged["writes"]["documents_removed"] == len(records) + 2
    assert purged["counts"]["removed"] == 7
    async with x._target(world.new) as (tx, _):
        assert not await tx.get(P.owner, "runs", RID)
        assert not await tx.get(P.owner, "artifacts", RID)
        assert not await tx.scan(P.owner, "traces")
        assert await tx.get(P.owner, "memory", MID)
        assert (await tx.get(*java_migration.MARKER))["counts"]["events"] == 0
    assert (await world.step("check", approve=purged["review"]))["verified"]


async def test_memory_erasure_projects_tombstone_without_resurrecting_old_content(world):
    first = await world.step()
    await world.db.execute(text("UPDATE agent_memory_item SET status='DELETED'"))
    await world.db.execute(text("UPDATE agent_memory_account SET erase_epoch=3,memory_seq=5"))
    await world.db.execute(
        text("INSERT INTO agent_memory_tombstone VALUES (:tenant_id,:owner_user_id,:id,3,:at)"),
        dict(**OWNER, id=MID, at=AT),
    )
    world.stats["tables"]["agent_memory_tombstone"] += 1
    updated = await world.step("sync", previous=first["review"])
    assert updated["counts"] == {"added": 1, "modified": 1, "removed": 1}
    async with x._target(world.new) as (tx, _):
        assert not await tx.get(P.owner, "memory", MID)
        assert (await tx.get(P.owner, "memory_tombstones", MID))["eraseEpoch"] == 3
        assert await tx.get(P.owner, "memory_tombstones", DELETED)
    await world.db.execute(
        text("UPDATE agent_memory_item SET status='ACTIVE' WHERE memory_id=:mid"), dict(mid=MID)
    )
    await world.db.execute(text("DELETE FROM agent_memory_tombstone WHERE target_id=:mid"), dict(mid=MID))
    world.stats["tables"]["agent_memory_tombstone"] -= 1
    saved = await snapshot(world.new)
    with pytest.raises(AgentError, match=java_delta.CONFLICT):
        await world.step("sync", previous=updated["review"])
    assert await snapshot(world.new) == saved


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE agent_run SET version=1",
        "UPDATE agent_run SET idempotency_key='another'",
        "UPDATE agent_message SET created_at='2025-01-03T00:00:00Z'",
        "UPDATE agent_run_event SET created_at='2025-01-03T00:00:00Z'",
        "UPDATE agent_memory_account SET memory_seq=3",
        "UPDATE agent_memory_account SET erase_epoch=1",
        "UPDATE agent_memory_account SET consent_epoch=1",
        "UPDATE agent_memory_account SET mode='READ_ONLY'",
        "UPDATE agent_memory_account SET auto_extract=1",
        "UPDATE agent_memory_tombstone SET erase_epoch=1",
        "UPDATE agent_session SET session_epoch=0",
        "UPDATE agent_session SET generation=0",
        "UPDATE agent_session SET history_version=0",
        "UPDATE agent_session SET version=2",
    ],
)
async def test_refuse_rewritten_terminal_history_or_clock_regression(world, sql):
    stage = await world.step()
    saved = await snapshot(world.new)
    await world.db.execute(text(sql))
    with pytest.raises(AgentError, match=java_delta.CONFLICT):
        await world.step("sync", previous=stage["review"])
    assert await snapshot(world.new) == saved


@pytest.mark.parametrize(
    "field",
    [
        "memoryRefs",
        "javaProjections",
        "historyAccess",
        "readable",
        "memoryEpochs",
        "evidence",
        "sourcePolicy",
        "sourceSnapshot",
        "expiresAt",
        "eventsExpireAt",
    ],
)
async def test_archived_turn_cannot_drop_grants_or_extend_expiry(world, field):
    await world.step()
    async with x._target(world.new) as (tx, _):
        old = await tx.get(P.owner, "runs", RID)
        changed = deepcopy(dict(old))
        if field in ("memoryRefs", "javaProjections", "historyAccess"):
            old["meta"][field] = [{"example": "guarded"}]
        elif field == "readable":
            changed["meta"]["readable"] = not old["meta"].get("readable")
        elif field == "memoryEpochs":
            old[field] = [1, 2]
        elif field == "evidence":
            changed["evidence"] = []
        elif field in ("eventsExpireAt", "expiresAt"):
            old["javaHistory"][field] = "2000-01-01T00:00:00+00:00"
        else:
            changed["javaHistory"][field] = "different"
        with pytest.raises(AgentError, match=java_delta.CONFLICT):
            java_delta.check_history(old, changed)


@pytest.mark.parametrize("action", ["sync", "stage"])
async def test_no_settings_rollback_via_new_candidate(world, action):
    if action == "sync":
        first = await world.step()
        kwargs = {"previous": first["review"]}
    else:
        kwargs = {}
    await world.db.execute(text("UPDATE agent_memory_account SET mode='OFF',settings_version=10"))
    with pytest.raises(AgentError, match=java_delta.CONFLICT):
        await world.step(action, **kwargs)


async def test_dropping_original_memory_dependencies_rolls_back(tmp_path):
    from test_java_migration_v13 import seed

    url = "sqlite+aiosqlite:///" + (tmp_path / "memory.db").as_posix()
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as db:
            stats = await seed(db, test_java_memory_v15.fixture(tmp_path))
            async with x._target(url, create=True) as (tx, _):
                await java_migration.LedgerImport(
                    db, tx, stats, None, tmp_path, "isolated-demo", True
                ).process()
            before = await snapshot(url)
            await db.execute(text("DELETE FROM agent_memory_run"))
            stats["tables"]["agent_memory_run"] = 0
            with pytest.raises(AgentError, match=java_delta.CONFLICT):
                async with x._target(url, writable=True) as (tx, _):
                    await java_delta.DeltaImport(db, tx, stats, None, tmp_path, "isolated-demo", True).apply()
            assert before == await snapshot(url)
    finally:
        await engine.dispose()


@pytest.mark.parametrize("table", ["agent_message", "agent_run_event"])
async def test_restaging_must_not_rewrite_retained_history(world, table):
    await world.db.execute(text(f"UPDATE {table} SET created_at='2025-01-03T00:00:00Z'"))
    with pytest.raises(AgentError, match=java_delta.CONFLICT):
        await world.step("stage")
    async with x._target(world.new) as (tx, _):
        assert not await tx.get(*java_migration.MARKER)


@pytest.mark.parametrize(
    "change",
    [
        {"version": 1},
        {"generation": 1},
        {"status": "READY"},
        {"owner": "other"},
        {"identity": {"asset": "new"}},
        {"root": "new"},
    ],
)
def test_revoked_note_cannot_change_owner_or_resume_old_generation(change):
    old = dict(
        id="id",
        owner=P.owner,
        identity={"asset": "asset"},
        root="root",
        version=2,
        generation=2,
        status="REVOKED",
    )
    with pytest.raises(AgentError, match=java_delta.CONFLICT):
        java_delta.check_document("java_notes_job", old, {**old, "version": 3, **change})


async def test_deleted_item_cannot_disappear_during_sync(world):
    first = await world.step()
    before = await snapshot(world.new)
    await world.db.execute(text("DELETE FROM agent_memory_tombstone"))
    await world.db.execute(text("DELETE FROM agent_memory_item WHERE status='DELETED'"))
    world.stats["tables"]["agent_memory_tombstone"] = 0
    world.stats["tables"]["agent_memory_item"] -= 1
    with pytest.raises(AgentError, match=java_delta.CONFLICT):
        await world.step("sync", previous=first["review"])
    assert before == await snapshot(world.new)


@pytest.mark.parametrize("ids", [[], ["first"], ["first", "other"], ["second", "first"]])
def test_only_append_turns_to_retained_session(ids):
    old = dict(runs=["first", "second"])
    with pytest.raises(AgentError, match=java_delta.CONFLICT):
        java_delta.check_document("sessions", old, dict(runs=ids))
    java_delta.check_document("sessions", old, dict(runs=[*old["runs"], "third"]))


@pytest.mark.parametrize("version,sequence", [(1, 2), (2, 3), (3, 1), (3, 2)])
def test_revised_memory_requires_both_clocks(version, sequence):
    old = dict(version=2, sequence=2)
    with pytest.raises(AgentError, match=java_delta.CONFLICT):
        java_delta.check_document("memory", old, dict(version=version, sequence=sequence))
    java_delta.check_document("memory", old, dict(version=3, sequence=3))


@pytest.mark.parametrize("fault", ["cancel", "object", "last-page", "seal"])
async def test_late_failure_rolls_back_before_retry(world, monkeypatch, fault, tmp_path):
    stage = await world.step()
    await topic(world, "private write")
    initial = await snapshot(world.new)
    file = tmp_path / (HTML + ".html")
    original = file.read_bytes()
    process = java_migration.LedgerImport.process

    async def sabotage(self):
        result = await process(self)
        if self.writing:
            assert self.writes["documents_updated"] == 1
            if fault == "cancel":
                raise asyncio.CancelledError
            if fault == "object":
                file.write_bytes(b"tampered")
            if fault == "seal":
                await self.tx.put(*java_migration.MARKER, {"late": True})
        return result

    with monkeypatch.context() as patch:
        patch.setattr(java_migration.LedgerImport, "process", sabotage)
        with pytest.raises(asyncio.CancelledError if fault == "cancel" else AgentError):
            await world.step("sync", previous=stage["review"], offset=9 if fault == "last-page" else 0)
    assert await snapshot(world.new) == initial
    file.write_bytes(original)
    with pytest.raises(AgentError, match=java_history.MISMATCH):
        await world.step("recover")
    synced = await world.step("sync", previous=stage["review"])
    assert synced["review"] == (await world.step("recover"))["review"]


def test_cli_dispatches_previous_without_exposing_credentials(monkeypatch, capsys):
    monkeypatch.setenv("ECHO_MIGRATION_SOURCE", "private-source")
    monkeypatch.setenv("ECHO_MIGRATION_CURRENT", "private-current")
    monkeypatch.setenv("ECHO_MIGRATION_TARGET", "private-target")
    monkeypatch.setattr(sys, "argv", ["cutover", "sync", "--baseline", "f" * 64, "--previous", "a" * 64])

    async def fake(action, source, current, candidate, **kwargs):
        assert action == "sync" and kwargs["previous"] == "a" * 64 and kwargs["baseline"] == "f" * 64
        assert [source, current, candidate] == ["private-source", "private-current", "private-target"]
        return {"verified": False}

    monkeypatch.setattr(x, "run", fake)
    x.main()
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"verified": False} and not captured.err
