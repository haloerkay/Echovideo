"""Side-by-side cutover against a synthetic Flyway snapshot and real SQLite stores."""

import asyncio
import json
import sys
from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import create_async_engine
from test_java_migration_v13 import OWNER, SID, TID, fixture_data, seed

from echoagent import java_cutover as x
from echoagent.contracts import AgentError
from echoagent.java_migration import MARKER, LedgerImport
from echoagent.store import Store


@pytest.fixture
async def world(tmp_path, monkeypatch):
    # Only the Flyway catalog and read-only MySQL entry are simulated.
    # All migration logic and both normalized DB transactions are real.
    engine = create_async_engine("sqlite+aiosqlite://")
    source = "mysql+asyncmy://user:omit-this@127.0.0.1/demo"
    old = "sqlite+aiosqlite:///" + (tmp_path / "old.db").as_posix()
    new = "sqlite+aiosqlite:///" + (tmp_path / "new.db").as_posix()
    try:
        async with engine.begin() as db:
            data = fixture_data(tmp_path)
            stats = await seed(db, data)
            async with x._target(old, create=True) as (tx, _):
                await LedgerImport(db, tx, stats, None, tmp_path, "isolated-demo", True).process()

            @asynccontextmanager
            async def fixture(url):
                assert url == source
                yield db, stats, "fixture-identity"

            monkeypatch.setattr(x, "_source", fixture)

            async def step(action="stage", **kwargs):
                target = kwargs.pop("candidate", new) if action != "baseline" else None
                if target:
                    kwargs.setdefault("baseline", token)
                return await x.run(action, source, old, target, object_dir=tmp_path, **kwargs)

            token = (await step("baseline"))["baseline"]
            yield SimpleNamespace(db=db, stats=stats, step=step, old=old, new=new, token=token)
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    "action,baseline,approve,offset,limit",
    [
        ("inspect", None, None, 0, 1),
        ("baseline", "1" * 64, None, 0, 1),
        ("stage", None, None, 0, 20),
        ("stage", "A" * 64, None, 0, 20),
        ("stage", "0" * 64, "1" * 64, 0, 2),
        ("check", "0" * 64, None, 0, 20),
        ("check", "1" * 64, "0" * 63, 0, 20),
        ("stage", "1" * 64, None, -1, 10),
        ("stage", "1" * 64, None, 0, 0),
        ("stage", "1" * 64, None, False, 20),
        ("stage", "1" * 64, None, 0, 101),
        ("check", "1" * 64, "2" * 64, 0, True),
    ],
)
def test_early_rejection(action, baseline, approve, offset, limit):
    with pytest.raises(AgentError, match=x.SCHEMA):
        x._check(action, baseline, approve, offset, limit)


async def test_exact_rerun_and_approval(world):
    stage = await world.step()
    assert stage == await world.step()
    assert stage["total"] == 0 and not stage["items"] and stage["next_offset"] is None
    assert stage["baseline"] == world.token and not stage["verified"]
    with pytest.raises(AgentError, match=x.NOT_APPROVED):
        await world.step("check", approve=world.token)
    checked = await world.step("check", approve=stage["review"])
    assert checked == dict(stage, verified=True)
    assert (await world.step("baseline"))["baseline"] == world.token


async def test_change_pages_cover_all_keys_once_and_never_leak_owner_or_content(world, monkeypatch):
    monkeypatch.setattr(x, "BATCH", 2)
    topic = str(uuid4())
    await world.db.execute(
        text("INSERT INTO agent_memory_topic VALUES (:tenant_id,:owner_user_id,:id,:name)"),
        dict(**OWNER, id=topic, name="private-topic"),
    )
    world.stats["tables"]["agent_memory_topic"] += 1
    await world.db.execute(
        text("UPDATE agent_memory_topic SET name='changed' WHERE topic_id=:id"), dict(id=TID)
    )
    await world.db.execute(text("DELETE FROM agent_creator_draft"))
    world.stats["tables"]["agent_creator_draft"] = 0
    # The missing frozen preview changes its run body but not its events.
    await world.db.execute(text("DELETE FROM agent_memory_tombstone"))
    await world.db.execute(text("DELETE FROM agent_memory_item WHERE status='DELETED'"))
    world.stats["tables"]["agent_memory_tombstone"] = 0
    world.stats["tables"]["agent_memory_item"] -= 1
    full = await world.step()
    assert full["counts"] == dict(added=1, modified=2, removed=1)
    assert full["total"] == 4 and {r["resource"] for r in full["items"]} == {
        "runs",
        "topics",
        "memory_tombstones",
    }
    assert len({r["key_hash"] for r in full["items"]}) == 4
    assert not any(
        key in json.dumps(full) for key in (TID, SID, topic, "alice", "private-topic", "omit-this")
    )
    pages = []
    offset = 0
    while offset is not None:
        page = await world.step(limit=1, offset=offset)
        assert page["review"] == full["review"] and len(page["items"]) == 1
        pages.extend(page["items"])
        offset = page["next_offset"]
    assert pages == full["items"]
    with pytest.raises(AgentError, match="JAVA_CUTOVER_BAD_OFFSET"):
        await world.step(offset=99)
    assert (await world.step("check", approve=full["review"], limit=2))["verified"]
    with pytest.raises(AgentError, match=x.MISMATCH):
        await world.step("baseline")


async def test_interrupted_commit_recovery(world, monkeypatch):
    original = LedgerImport.process

    async def crash(self):
        result = await original(self)
        if self.writing:
            raise asyncio.CancelledError
        return result

    with monkeypatch.context() as patch:
        patch.setattr(LedgerImport, "process", crash)
        with pytest.raises(asyncio.CancelledError):
            await world.step()
    async with x._target(world.new) as (tx, _):
        for table in x.TABLES[:-1]:
            assert (await tx.execute(select(table).limit(1))).first() is None
    staged = await world.step()
    assert staged == await world.step() and (await world.step("check", approve=staged["review"]))["verified"]


@pytest.mark.parametrize("table", ["docs", "events", "runs", "messages", "queue"])
async def test_late_old_write_blocks_even_approved_stage(world, table):
    stage = await world.step()
    engine = create_async_engine(world.old)
    try:
        async with engine.begin() as conn:
            statement = {
                "docs": "UPDATE echo_documents_v1 SET body='{}' WHERE namespace='topics'",
                "events": "UPDATE echo_events_v2 SET body='{}' WHERE sequence=1",
                "runs": "UPDATE echo_runs_v2 SET version=version+1",
                "messages": "UPDATE echo_messages_v2 SET role='MUTATED' WHERE sequence=1",
                "queue": "INSERT INTO echo_due_queue_v2 VALUES ('active','late','somebody',0)",
            }[table]
            await conn.execute(text(statement))
    finally:
        await engine.dispose()
    for action, options in (("stage", {}), ("check", dict(approve=stage["review"]))):
        with pytest.raises(AgentError, match=x.BASE_CHANGED):
            await world.step(action, **options)


@pytest.mark.parametrize(
    "change", ["new-database", "unsealed", "tamper", "changed-source", "changed-map", "different-site"]
)
async def test_refuse_unverified_target(world, tmp_path, change):
    stage = await world.step()
    kwargs = {}
    if change == "new-database":
        kwargs["candidate"] = "sqlite+aiosqlite:///" + (tmp_path / "empty.db").as_posix()
    elif change == "changed-map":
        kwargs["owners"] = {("demo", "alice"): ("demo", "alice")}
    elif change == "different-site":
        kwargs["site"] = "other"
    elif change == "changed-source":
        await world.db.execute(text("UPDATE agent_memory_topic SET name='after-review'"))
    else:
        store = Store(world.new, normalized=True)
        await store.start(existing=True)
        try:
            if change == "unsealed":
                await store.delete(*MARKER)
            else:
                await store.put("unrelated", "extra", "key", dict(unreviewed=True))
        finally:
            await store.close()
    with pytest.raises(AgentError):
        await world.step("check", approve=stage["review"], **kwargs)
    if change != "new-database":
        with pytest.raises(AgentError):
            await world.step(**kwargs)


async def test_do_not_reuse_current_or_nonempty_blank_store(world):
    with pytest.raises(AgentError):
        await world.step(candidate=world.old)
    async with x._target(world.new, create=True) as (tx, _):
        await tx.put("owner", "memory", "preserve", dict(body="keep"))
    with pytest.raises(AgentError, match=x.NOT_EMPTY):
        await world.step()
    async with x._target(world.new) as (tx, _):
        assert await tx.get("owner", "memory", "preserve") == dict(body="keep")
        assert not await tx.get(*MARKER)


async def test_engine_rejects_accidental_writes_even_in_verification(world):
    with pytest.raises(OperationalError):
        async with x._target(world.old) as (tx, _):
            assert await tx.conn.scalar(text("PRAGMA query_only")) == 1
            await tx.delete(*MARKER)
    assert (await world.step("baseline"))["baseline"] == world.token


async def test_foreign_schema_rejected_before_ddl(world):
    engine = create_async_engine(world.new)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("CREATE VIEW external_view AS SELECT 1"))
        with pytest.raises(AgentError, match=x.SCHEMA):
            await world.step()
        async with engine.connect() as conn:
            assert list(await conn.scalars(text("SELECT name FROM sqlite_master"))) == ["external_view"]
    finally:
        await engine.dispose()


async def test_projection_rows_are_compared_with_opaque_keys(world):
    async with x._target(world.old) as (old, _), x._target(world.new, create=True) as (new, _):
        await new.put("private-owner", "java_projection", "private-session", {"hash": "never-publish"})
        changes = await x._diff(old, new, 0, 100)
        projection = [r for r in changes["items"] if r["resource"] == "java_projection"]
        assert len(projection) == 1 and projection[0]["change"] == "added"
        assert "private" not in json.dumps(changes) and "never-publish" not in json.dumps(changes)


@pytest.mark.parametrize("bad", ["file:outside?mode=rw", ":memory:", "local.db?uri=true"])
async def test_ambiguous_targets_not_opened(world, bad):
    with pytest.raises(AgentError, match=x.SCHEMA):
        await world.step(candidate="sqlite+aiosqlite:///" + bad)


def test_cli_redacts_driver_failures(monkeypatch, capsys):
    monkeypatch.setenv("ECHO_MIGRATION_SOURCE", "malformed-url-private")
    monkeypatch.setenv("ECHO_MIGRATION_CURRENT", "malformed-url-private")
    monkeypatch.setattr(sys, "argv", ["cutover", "baseline"])
    with pytest.raises(SystemExit) as refused:
        x.main()
    assert str(refused.value) == "JAVA_CUTOVER_FAILED"
    captured = capsys.readouterr()
    assert not captured.out and not captured.err
