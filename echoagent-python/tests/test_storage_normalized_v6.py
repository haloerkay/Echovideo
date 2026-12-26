"""One public ledger, two storage profiles. Use only private fixtures and credentials."""

import asyncio
import os
import secrets
from contextlib import ExitStack, asynccontextmanager
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import insert, inspect, select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from test_checkpoints_v6 import interrupt, settled

from echoagent import history
from echoagent import storage_migration as migration
from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.ledger import event, fingerprint, policy
from echoagent.service import Service
from echoagent.storage_due import queue
from echoagent.storage_relational import CORE, RelationalTx, events, messages, runs
from echoagent.store import Store, docs

ASK = {"message": "视频1001昨天有多少条弹幕？"}


def sqlite(path):
    return "sqlite+aiosqlite:///" + path.as_posix()


@pytest.fixture
def pilot_url(tmp_path, monkeypatch):
    """Use a new disposable MySQL instance when explicitly requested."""
    home = os.environ.get("ECHO_TEST_STORAGE_MYSQL_HOME")
    if not home:
        yield sqlite(tmp_path / "pilot.db")
        return
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from sessioncheck import check

    with TemporaryDirectory(prefix="echo-pilot-") as work, ExitStack() as stack:
        password = secrets.token_hex(24)
        with patch.object(check, "secrets") as source:
            source.token_hex.side_effect = (password, secrets.token_hex(24), secrets.token_hex(24))
            port, _, sql = stack.enter_context(check.mysql(Path(home).resolve(), Path(work).resolve()))
        assert not sql("SHOW TABLES")
        yield f"mysql+asyncmy://fixture:{password}@127.0.0.1:{port}/bridgecheck"
        assert set(sql("SHOW TABLES").splitlines()) == {
            docs.name,
            runs.name,
            events.name,
            messages.name,
            queue.name,
        }
    assert not Path(work).exists()


@asynccontextmanager
async def service(url=Settings.database, normalized=True):
    svc = Service(Settings(database=url, storage_normalized=normalized))
    await svc.start()
    try:
        yield svc, await svc.bridge.principal("demo")
    finally:
        await svc.close()


async def submit(svc, p, body, key=None):
    snap = await svc.create(p, dict(body), key)
    return await settled(svc, p, snap["runId"])


async def counts(store):
    async with store.transaction() as tx:
        return [await migration._count(tx, table) for table in (runs, events, messages)]


async def test_off_by_default_no_extra_tables_or_policy_hash_drift(monkeypatch):
    monkeypatch.delenv("ECHO_STORAGE_NORMALIZED", raising=False)
    assert not Settings.env().storage_normalized
    monkeypatch.setenv("ECHO_STORAGE_NORMALIZED", "1")
    assert Settings.env().storage_normalized
    with pytest.raises(ValueError):
        Settings(storage_normalized=1)
    plain = Settings()
    baseline = policy(plain, None, None, None)
    assert baseline["semanticsVersion"] == "echovideo-python-v9"
    assert baseline["contentHash"] == "5ce76468cf61017e64d3b77923c2a3f1faf310bd6b88716c8d9c8eac97fc4510"
    assert baseline == policy(replace(plain, storage_normalized=True, worker_leases=True), None, None, None)
    async with service(normalized=False) as (svc, p):
        await submit(svc, p, ASK, "a")
        async with svc.store.transaction() as tx:
            assert await tx.conn.run_sync(lambda c: inspect(c).get_table_names()) == [docs.name]
            assert set(
                (await tx.execute(select(docs.c.namespace).where(docs.c.owner == p.owner))).scalars()
            ) >= set(CORE)


async def test_racing_key_owner_isolation_and_stale_version_rollback():
    async with service() as (svc, p):
        answers = await asyncio.gather(*(svc.ledger.admit(p, dict(ASK), "same") for _ in range(18)))
        assert sum(fresh for _, fresh in answers) == 1
        ids = {row["snapshot"]["runId"] for row, _ in answers}
        assert len(ids) == 1
        rid = ids.pop()
        with pytest.raises(AgentError, match="IDEMPOTENCY_CONFLICT") as exc:
            await svc.ledger.admit(p, {"message": "changed"}, "same")
        assert exc.value.status == 409
        other = await svc.bridge.principal("other")
        row, fresh = await svc.ledger.admit(other, dict(ASK), "same")
        assert fresh and row["snapshot"]["runId"] != rid
        assert await svc.store.get(other.owner, "runs", rid) is None
        a = await svc.store.get(p.owner, "runs", rid)
        b = deepcopy(a)
        event(a, "PROGRESS", {"stage": "first"})
        with svc.sse.subscribe(p.owner, rid) as wake:
            await svc.store.put(p.owner, "runs", rid, a)
            assert wake.is_set()
            wake.clear()
            with pytest.raises(AgentError, match="STORAGE_VERSION_CONFLICT") as exc:
                async with svc.store.transaction() as tx:
                    await tx.put(p.owner, "test", "unrelated", {"changed": True})
                    event(b, "PROGRESS", {"stage": "stale"})
                    await tx.put(p.owner, "runs", rid, b)
            assert exc.value.status == 409 and not wake.is_set()
        assert not await svc.store.get(p.owner, "test", "unrelated")
        current = await svc.store.get(p.owner, "runs", rid)
        assert current.version == 2 and current == a
        with pytest.raises(AgentError, match="STORAGE_VERSION_CONFLICT"):
            await svc.store.put(other.owner, "runs", rid, current)
        with pytest.raises(AgentError, match="STORAGE_VERSION_CONFLICT"):
            await svc.store.put(p.owner, "runs", rid, dict(current))


@pytest.mark.parametrize(
    "bad", ["gap", "duplicate_seq", "two_done", "after_done", "missing_done", "prefix", "new_user", "spoof"]
)
async def test_append_only_and_single_done_at_transaction_boundary(bad):
    async with service() as (svc, p):
        row = await submit(svc, p, ASK)
        rid = row["snapshot"]["runId"]
        original = deepcopy(row)
        log = row["events"]
        assert log[-1]["type"] == "DONE" and row["snapshot"]["status"] == "SUCCEEDED"
        if bad == "gap":
            log[0]["sequence"] = 9
        elif bad == "duplicate_seq":
            log[-1]["sequence"] -= 1
        elif bad == "two_done":
            event(row, "DONE", log[-1]["data"])
        elif bad == "after_done":
            event(row, "PROGRESS", {})
        elif bad == "missing_done":
            log.pop()
        elif bad == "prefix":
            log[0]["data"]["stage"] = "fake"
        elif bad == "new_user":
            row["messages"][0]["text"] = "fake"
        else:
            row["request"]["message"] = "injected"
        with pytest.raises(AgentError) as exc:
            await svc.store.put(p.owner, "runs", rid, row)
        assert exc.value.status == 409
        assert await svc.store.get(p.owner, "runs", rid) == original


async def _constraints(svc, p, reference):
    """Direct SQL inserts exercise the DB constraints independently of ledger validation."""
    rid = reference["snapshot"]["runId"]
    async with svc.store.transaction() as tx:
        original = (await tx.execute(select(runs).where(runs.c.run_id == rid))).mappings().one()
        assert not {"events", "messages"} & original["body"].keys()
        assert original["request_hash"] == fingerprint(ASK)
        assert (await tx.execute(select(docs).where(docs.c.namespace.in_(CORE)))).first() is None
    for changes in (dict(run_id="other", idempotency_key=None), dict(run_id="other", turn_seq=99)):
        with pytest.raises(IntegrityError):
            async with svc.store.transaction() as tx:
                await tx.execute(insert(runs).values({**original, **changes}))
    for flag in (1, 0):
        # asyncmy classifies CHECK violations as OperationalError 3819.
        with pytest.raises(OperationalError if svc.store.mysql and not flag else IntegrityError) as caught:
            async with svc.store.transaction() as tx:
                await tx.execute(
                    insert(events).values(
                        owner=p.owner,
                        run_id=rid,
                        sequence=len(reference["events"]) + 1,
                        event_type="DONE",
                        is_done=flag,
                        body={},
                    )
                )
        if svc.store.mysql:
            assert caught.value.orig.args[0] == (1062 if flag else 3819)


async def test_pilot_migration_rollback_reopen_race_and_database_constraints(pilot_url, tmp_path):
    old = sqlite(tmp_path / "old.db")
    async with service(old, False) as (svc, p):
        row = await submit(svc, p, ASK, "first")
        sid = row["snapshot"]["sessionId"]
        await submit(svc, p, dict(message="前天呢？", sessionId=sid))
        await submit(svc, p, dict(message="你好", sessionId=sid))
        other = await svc.bridge.principal("other")
        await submit(svc, other, dict(message="你好"), "first")
        await svc.store.put(p.owner, "extra", "seed", {"kept": "测试"})
    before = (tmp_path / "old.db").read_bytes()
    report = await migration.run("migrate", old, pilot_url)
    assert report["runs"] == report["done"] == 4 and report["sessions"] == report["keys"] == 2
    assert report["messages"] == 8 and report["events"] > 8 and len(report["message_digest"]) == 64
    assert (
        report
        == await migration.run("migrate", old, pilot_url)
        == await migration.run("verify", old, pilot_url)
    )
    assert await migration.run("rollback-check", old, pilot_url) == dict(report, rollback_safe=True)
    assert before == (tmp_path / "old.db").read_bytes()
    async with service(pilot_url) as (svc, p):
        await _constraints(svc, p, row)
        assert await svc.store.get(p.owner, "extra", "seed") == {"kept": "测试"}
        assert (await svc.create(p, dict(ASK), "first")) == row["snapshot"]
        assert not svc.inflight
        assert len(await svc.message_page(p, sid, 4)) == 3
        attempts = await asyncio.gather(*(svc.ledger.admit(p, dict(ASK), "new") for _ in range(8)))
        assert sum(fresh for _, fresh in attempts) == 1
        rid = attempts[0][0]["snapshot"]["runId"]
        stale = await svc.store.get(p.owner, "runs", rid)
        await svc.ledger.stop(p.owner, rid, cancel=True)
        with pytest.raises(AgentError, match="STORAGE_VERSION_CONFLICT") as conflict:
            await svc.store.put(p.owner, "runs", rid, stale)
        assert conflict.value.status == 409
        await svc.ledger.delete_session(p.owner, sid)
        assert not await svc.store.get(p.owner, "keys", "first")
        assert await svc.store.get(other.owner, "keys", "first")
        assert not await svc.store.get(p.owner, "sessions", sid)
        assert (await counts(svc.store))[::2] == [2, 3]
    for action in ("verify", "migrate", "rollback-check"):
        with pytest.raises(AgentError, match="STORAGE_RECONCILIATION_FAILED"):
            await migration.run(action, old, pilot_url)
    assert before == (tmp_path / "old.db").read_bytes()


@pytest.mark.parametrize("mode", ["legacy_into_pilot", "pilot_into_legacy", "same_url", "not_found"])
async def test_wrong_profile_never_implicitly_switches_or_creates_source(tmp_path, mode):
    url = sqlite(tmp_path / "test.db")
    if mode == "not_found":
        with pytest.raises(AgentError, match="STORAGE_SOURCE_NOT_FOUND"):
            await migration.run("verify", url, sqlite(tmp_path / "other.db"))
        assert not (tmp_path / "test.db").exists()
        return
    original = mode == "pilot_into_legacy"
    async with service(url, original) as (svc, p):
        await submit(svc, p, ASK)
    if mode == "same_url":
        with pytest.raises(AgentError, match="STORAGE_PROFILE_MISMATCH"):
            await migration.run("migrate", url, url)
        return
    with pytest.raises(AgentError, match="STORAGE_(PROFILE_MISMATCH|MIGRATION_REQUIRED)"):
        await Store(url, normalized=not original).start()
    async with service(url, original) as (svc, p):
        assert len(await svc.store.scan(p.owner, "runs")) == 1


@pytest.mark.parametrize("fault", ["session", "run", "event", "message", "key", "write_failure"])
async def test_failure_rolls_back_every_target_row(tmp_path, monkeypatch, fault):
    old = sqlite(tmp_path / "test.db")
    new = sqlite(tmp_path / "pilot.db")
    async with service(old, False) as (svc, p):
        row = await submit(svc, p, ASK, "key")
        rid, sid = row["snapshot"]["runId"], row["snapshot"]["sessionId"]
        if fault == "session":
            await svc.store.put(p.owner, "sessions", sid, {"runs": [rid, rid]})
        elif fault == "key":
            await svc.store.put(p.owner, "keys", "key", dict(hash="bad", id=rid))
        elif fault == "run":
            await svc.store.put(p.owner, "runs", "orphan", row)
        elif fault == "event":
            row["events"].pop(0)
            await svc.store.put(p.owner, "runs", rid, row)
        elif fault == "message":
            row["messages"][0]["text"] = "bad"
            await svc.store.put(p.owner, "runs", rid, row)
        else:

            async def fail(*args):
                raise RuntimeError("interrupted")

            monkeypatch.setattr(RelationalTx, "_append", fail)
    with pytest.raises((AgentError, RuntimeError)):
        await migration.run("migrate", old, new)
    store = Store(new, normalized=True)
    await store.start()
    try:
        async with store.transaction() as tx:
            assert await migration._empty(tx)
    finally:
        await store.close()


async def test_message_endpoint_cursor_access_and_bounded_sql(monkeypatch):
    application = build_app(Settings(storage_normalized=True))
    async with (
        application.router.lifespan_context(application),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application),
            base_url="http://test/api/agent/",
            headers={"Authorization": "Bearer demo"},
        ) as http,
    ):
        svc = application.state.service
        p = await svc.bridge.principal("demo")
        sid = None
        transcript = []
        for _ in range(27):
            row = await submit(svc, p, dict(message="你好", **({"sessionId": sid} if sid else {})))
            sid = row["snapshot"]["sessionId"]
            transcript.extend(row["messages"])
        url = f"sessions/{sid}/messages"
        assert len(transcript) == 54
        original = RelationalTx.get
        checked = set()
        auth = history.authorized_meta

        async def bounded(self, owner, ns, key):
            assert ns != "sessions"
            return await original(self, owner, ns, key)

        async def allow(svc, p, row):
            checked.add(row["snapshot"]["turnSeq"])
            return await auth(svc, p, row)

        monkeypatch.setattr(RelationalTx, "get", bounded)
        monkeypatch.setattr(history, "authorized_meta", allow)
        for cursor in (2**80, 55, 54, 53, 6, 3, 2, 1, 0, -1):
            checked.clear()
            resp = await http.get(url, params={"before": cursor})
            expected = [m for m in transcript if m["sequence"] < cursor][-50:]
            assert resp.raise_for_status().json() == expected
            assert checked == {(m["sequence"] + 1) // 2 for m in expected}
        assert (await http.get(url, headers={"Authorization": "Bearer other"})).status_code == 404

        async def denied(*args):
            raise AgentError("FORBIDDEN", 403)

        monkeypatch.setattr(history, "authorized_meta", denied)
        assert (await http.get(url)).status_code == 403


async def test_rolled_back_versions_cannot_overwrite_next_successful_writer():
    async with service() as (svc, p):
        row, _ = await svc.ledger.admit(p, dict(ASK), None)
        rid = row["snapshot"]["runId"]
        edited = await svc.store.get(p.owner, "runs", rid)
        with pytest.raises(RuntimeError):
            async with svc.store.transaction() as tx:
                edited["phase"] = "never_committed"
                await tx.put(p.owner, "runs", rid, edited)
                reread = await tx.get(p.owner, "runs", rid)
                raise RuntimeError("rollback")
        winner = await svc.store.get(p.owner, "runs", rid)
        winner["phase"] = "committed"
        await svc.store.put(p.owner, "runs", rid, winner)
        for stale in (edited, reread, deepcopy(edited)):
            assert stale.version == winner.version
            with pytest.raises(AgentError, match="STORAGE_VERSION_CONFLICT"):
                await svc.store.put(p.owner, "runs", rid, stale)
        assert (await svc.store.get(p.owner, "runs", rid))["phase"] == "committed"
        with pytest.raises(AgentError, match="STORAGE_VERSION_CONFLICT"):
            async with svc.store.transaction() as tx:
                await tx.add_run("other", winner, fingerprint(ASK))


async def test_same_version_on_two_independent_restores_cannot_be_exchanged(tmp_path):
    source = sqlite(tmp_path / "legacy.db")
    async with service(source, False) as (svc, p):
        original = await submit(svc, p, ASK)
        rid = original["snapshot"]["runId"]
    a, b = sqlite(tmp_path / "a.db"), sqlite(tmp_path / "b.db")
    for url in (a, b):
        await migration.run("migrate", source, url)
    async with service(a) as (left, p), service(b) as (right, _):
        row = await left.store.get(p.owner, "runs", rid)
        row["phase"] = "left"
        with pytest.raises(AgentError, match="STORAGE_VERSION_CONFLICT"):
            await right.store.put(p.owner, "runs", rid, row)
        assert await right.store.get(p.owner, "runs", rid) == original


@pytest.mark.parametrize("normalized", [True, False])
async def test_transaction_scope_cannot_be_reused_after_exit_or_across_tasks(normalized):
    async with service(normalized=normalized) as (svc, p):
        async with svc.store.transaction() as tx:
            with pytest.raises(AgentError, match="INVALID_TRANSACTION"):
                await asyncio.create_task(tx.put(p.owner, "test", "orphan", {}))
        async with svc.store.transaction():
            with pytest.raises(AgentError, match="INVALID_TRANSACTION"):
                await tx.put(p.owner, "test", "orphan", {})
        assert not await svc.store.scan(p.owner, "test")


@pytest.mark.parametrize("corrupt", ["site", "metadata", "events"])
async def test_incomplete_backup_never_rebinds_existing_runs(tmp_path, corrupt):
    url = sqlite(tmp_path / "incomplete.db")
    async with service(url) as (svc, p):
        await submit(svc, p, ASK)
        async with svc.store.transaction() as tx:
            if corrupt == "site":
                await tx.delete("_", "schema", "site")
            elif corrupt == "metadata":
                await tx.execute(text("DROP TABLE echo_documents_v1"))
            else:
                await tx.execute(text("DROP TABLE echo_events_v2"))
    with pytest.raises(AgentError, match="STORAGE_PROFILE_MISMATCH"):
        await Store(url, normalized=True).start()


async def test_normalized_graph_recovery_single_done(tmp_path):
    url = sqlite(tmp_path / "resume.db")
    async with service(url) as (svc, p):
        rid = await interrupt(svc, p, dict(ASK))
    async with service(url) as (svc, p):
        row = await settled(svc, p, rid)
        assert row["snapshot"]["status"] == "SUCCEEDED"
        assert sum(m["type"] == "DONE" for m in row["events"]) == 1
        assert await counts(svc.store) == [1, len(row["events"]), 2]


@pytest.mark.parametrize("fault", ["missing", "owner", "deadline", "orphan", "trace", "site", "valid"])
async def test_migration_preserves_active_graph_or_refuses_incomplete_indices(tmp_path, fault):
    source = sqlite(tmp_path / "inflight.db")
    target = sqlite(tmp_path / "candidate.db")
    async with service(source, False) as (svc, p):
        rid = await interrupt(svc, p, dict(ASK))
        item = await svc.store.get("_", "active", rid)
        if fault == "missing":
            await svc.store.delete("_", "active", rid)
        elif fault in {"owner", "deadline"}:
            await svc.store.put("_", "active", rid, {**item, fault: "wrong"})
        elif fault == "orphan":
            await svc.store.put("_", "active", "lost", item)
        elif fault == "trace":
            row = await svc.store.get(p.owner, "runs", rid)
            await svc.store.delete(p.owner, "traces", row["snapshot"]["traceId"])
        elif fault == "site":
            await svc.store.delete("_", "schema", "site")
    if fault != "valid":
        with pytest.raises(AgentError, match="STORAGE_RECONCILIATION_FAILED"):
            await migration.run("migrate", source, target)
    else:
        report = await migration.run("migrate", source, target)
        assert report["runs"] == 1 and report["done"] == 0
        assert (await migration.run("rollback-check", source, target))["rollback_safe"]
        async with service(target) as (svc, p):
            row = await settled(svc, p, rid)
            assert row["snapshot"]["status"] == "SUCCEEDED"
            assert sum(e["type"] == "DONE" for e in row["events"]) == 1
        with pytest.raises(AgentError, match="STORAGE_RECONCILIATION_FAILED"):
            await migration.run("rollback-check", source, target)


async def test_migration_refuses_disposable_target_or_source(tmp_path):
    file = sqlite(tmp_path / "valid.db")
    for a, b in [(file, Settings.database), (Settings.database, file)]:
        with pytest.raises(AgentError, match="STORAGE_PERSISTENT_DATABASE_REQUIRED"):
            await migration.run("migrate", a, b)
    assert not (tmp_path / "valid.db").exists()


async def test_inherited_page_uses_original_idempotency_hash_after_migration(tmp_path):
    source = sqlite(tmp_path / "legacy.db")
    target = sqlite(tmp_path / "new.db")
    async with service(source, False) as (svc, p):
        pending = await submit(svc, p, dict(message="你好", context={"videoId": "1001"}))
        snap = pending["snapshot"]
        assert snap["status"] == "NEEDS_INPUT"
        follow = dict(message="昨天弹幕数", sessionId=snap["sessionId"], replyToRunId=snap["runId"])
        row = await submit(svc, p, follow, "ask")
        assert row["request"]["context"] == {"videoId": "1001"} and "context" not in follow
    await migration.run("migrate", source, target)
    async with service(target) as (svc, p):
        assert await svc.create(p, dict(follow), "ask") == row["snapshot"]
        assert not svc.inflight
        with pytest.raises(AgentError, match="IDEMPOTENCY_CONFLICT"):
            await svc.create(p, row["request"], "ask")


async def test_version_claim_is_not_published_when_commit_itself_fails(monkeypatch):
    async with service() as (svc, p):
        row, _ = await svc.ledger.admit(p, dict(ASK), None)
        rid = row["snapshot"]["runId"]
        edited = await svc.store.get(p.owner, "runs", rid)
        event(edited, "PROGRESS", {"stage": "not_published"})

        async def fail(*_):
            raise RuntimeError("commit failed")

        with svc.sse.subscribe(p.owner, rid) as wake:
            with monkeypatch.context() as mp:
                mp.setattr(type(svc.store.conn), "commit", fail)
                with pytest.raises(RuntimeError, match="commit failed"):
                    await svc.store.put(p.owner, "runs", rid, edited)
            assert not wake.is_set()
        assert (await svc.store.get(p.owner, "runs", rid))["events"] == row["events"]
        assert not edited.origin.published


async def test_deleting_active_session_rolls_back_children_on_conflict():
    async with service() as (svc, p):
        row = await submit(svc, p, ASK, "key")
        rid, sid = row["snapshot"]["runId"], row["snapshot"]["sessionId"]
        before = await counts(svc.store)
        await svc.store.put(p.owner, "creator_drafts", rid, {"state": "PUBLISHING"})
        with pytest.raises(AgentError, match="DRAFT_CONFLICT"):
            await svc.ledger.delete_session(p.owner, sid)
        assert await counts(svc.store) == before
        assert await svc.store.get(p.owner, "keys", "key")
        await svc.store.delete(p.owner, "creator_drafts", rid)
        await svc.ledger.delete_session(p.owner, sid)
        assert await counts(svc.store) == [0, 0, 0]
