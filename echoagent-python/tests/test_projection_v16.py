"""Session compaction receipts. Only selected origins can authorize a historical answer."""

import json
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import update
from test_java_migration_v13 import MID, NOW, OWNER, P, fixture_data
from test_memory_sources_v15 import SID, data, importing

from echoagent import java_history as h
from echoagent import java_projections as projection
from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.message_visibility import HIDDEN, Visibility
from echoagent.storage_relational import messages, runs


def test_jackson_control_escapes_preserve_literal_backslashes():
    assert projection._quoted("🌳\x1f\\u001f") == r'"\uD83C\uDF33\u001F\\u001f"'
    assert projection._instant("2024-01-01T08:00:00.123000+08:00", False) == '"2024-01-01T00:00:00.123Z"'
    assert projection._instant("2024-01-01T08:00:00.123456+08:00", True) == "1704067200.123456000"


def selected(path, *, numeric=False):
    records = fixture_data(path)
    origins = data(path, 5)
    for key in ("session", "run", "message", "run_event"):
        records[key] = origins[key]
    records["session"][1]["history_version"] = 5
    for run in records["run"]:
        run["history_visible"] = 1
    for key in ("memory_projection", "memory_projection_member", "memory_run"):
        records[key] = []
    for start in (1, 3):
        pid = str(uuid4())
        rows = records["message"][start * 2 : start * 2 + 4]
        items = []
        for row in rows:
            records["memory_projection_member"].append(
                dict(
                    **OWNER,
                    projection_id=pid,
                    message_id=row["message_id"],
                    run_id=row["run_id"],
                    source_hash=row["content_sha256"],
                )
            )
            items.append(
                dict(
                    id=row["message_id"],
                    runId=row["run_id"],
                    sequence=row["message_seq"],
                    role=row["role"],
                    text=row["content"],
                    at=row["created_at"],
                )
            )
        source = projection._plan_bytes(items, numeric)
        records["memory_projection"].append(
            dict(
                **OWNER,
                projection_id=pid,
                session_id=SID,
                projection_kind="SESSION",
                revision=1,
                from_seq=2 * start - 1,
                through_seq=2 * start + 2,
                source_history_version=start + 1,
                source_fingerprint=h.digest(source),
                consent_epoch=7,
                erase_epoch=2,
                status="READY",
                input_bytes=len(source),
                output_bytes=140,
                message_count=4,
                expires_at=(NOW + timedelta(days=1)).isoformat(),
                content_json={"synopsis": "private-generated-body"},
                prompt_version="session-summary-v1",
            )
        )
        records["memory_run"].append(
            dict(
                **OWNER,
                run_id=records["run"][start + 2]["run_id"],
                session_id=SID,
                memory_seq=4,
                consent_epoch=7,
                erase_epoch=2,
                mode="ON",
                consumed=0,
                selected_json="[]",
                pending_json={
                    "compaction_refs": [pid],
                    "initial_compaction_refs": [pid],
                    "model": "private-metadata",
                },
            )
        )
    return records


def retired(path, action):
    records = selected(path)
    account = records["memory_account"][0]
    if action == "off":
        account.update(mode="OFF", consent_epoch=8)
    elif action == "reopened":
        account.update(mode="ON", consent_epoch=9)
    elif action == "erase":
        account.update(erase_epoch=3, memory_seq=5)
    for header in records["memory_projection"]:
        header.update(status="INVALID", content_json={})
    return records


@pytest.mark.parametrize("action", ["off", "reopened", "erase"])
async def test_erased_java_projection_is_a_permanent_denial_not_a_migration_blocker(tmp_path, action):
    records = retired(tmp_path, action)
    ids = [r["run_id"] for r in records["memory_run"]]
    async with importing(tmp_path, records) as (store, load, url):
        stats = await load()
        assert stats == await load(False)
        assert stats["counts"]["retired_projections"] == 2
        assert stats["counts"]["projection_members"] == 8
        markers = await store.scan(P.owner, projection.NAMESPACE)
        assert len(markers) == 2 and all(doc["retired"] is True for doc in markers.values())
        assert "private-generated-body" not in json.dumps(markers)
        # Even restoring the old account settings from a backup cannot
        # reauthorize an invalidated dependency.
        async with store.transaction() as tx:
            prefs = await tx.get(P.owner, "prefs", "memory")
            await tx.put(P.owner, "prefs", "memory", dict(prefs, mode="ON", consentEpoch=7, eraseEpoch=2))
            for rid in ids:
                row = await tx.get(P.owner, "runs", rid)
                assert await Visibility(tx, P.owner).allowed(row) is None
            await tx.put(P.owner, "prefs", "memory", prefs)
        assert await load(False) == stats
    app = build_app(Settings(database=url, storage_normalized=True))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://local/api/agent/",
            headers={"Authorization": "Bearer demo-alice"},
        ) as c,
    ):
        if action == "off":
            response = await c.patch("memory-settings", json=dict(mode="ON", expectedVersion=9))
            assert response.raise_for_status().json()["consentEpoch"] == 9
        page = (await c.get(f"sessions/{SID}/messages")).raise_for_status().json()
        assert [m["sequence"] for m in page if m["text"] == HIDDEN] == [6, 10]
        assert (await c.get("runs/" + records["run"][1]["run_id"])).status_code == 200
        for rid in ids:
            tid = next(r["trace_id"] for r in records["run"] if r["run_id"] == rid)
            for route in (f"runs/{rid}", f"runs/{rid}/events", f"traces/{tid}"):
                denied = await c.get(route)
                assert denied.status_code == 409 and denied.json()["code"] == "MEMORY_CONTEXT_CHANGED"
            assert (await c.get(f"runs/{rid}/memory")).raise_for_status().json()["items"] == []
        assert (await c.delete(f"sessions/{SID}")).is_success
        assert not await app.state.service.store.scan(P.owner, projection.NAMESPACE)


@pytest.mark.parametrize(
    "fault",
    [
        "same_epoch",
        "ahead",
        "wrong_epoch",
        "uncleared",
        "foreign",
        "missing",
        "extra_session",
        "extra_orphan",
        "hash",
        "wrong_type",
        "initial",
    ],
)
async def test_retired_projection_must_prove_old_epoch_and_original_edges(tmp_path, fault):
    records = retired(tmp_path, "current" if fault == "same_epoch" else "reopened")
    header = records["memory_projection"][0]
    if fault == "ahead":
        records["memory_account"][0]["erase_epoch"] = 1
    elif fault == "wrong_epoch":
        header["consent_epoch"] = 8
    elif fault == "uncleared":
        header["content_json"] = {"synopsis": "must already be cleared"}
    elif fault == "foreign":
        header["owner_user_id"] = "bob"
    elif fault == "missing":
        records["memory_projection_member"].pop()
    elif fault in {"extra_session", "extra_orphan"}:
        other = records["message"][0]
        records["memory_projection_member"].append(
            dict(
                **OWNER,
                projection_id=header["projection_id"],
                message_id=other["message_id"],
                run_id=other["run_id"] if fault == "extra_session" else str(uuid4()),
                source_hash=other["content_sha256"],
            )
        )
    elif fault == "hash":
        header["source_fingerprint"] = "b" * 64
    elif fault == "wrong_type":
        header["status"] = "DELETED"
    elif fault == "initial":
        records["memory_run"][0]["pending_json"]["initial_compaction_refs"] = {}
    async with importing(tmp_path, records) as (store, load, _):
        with pytest.raises(AgentError) as failure:
            await load()
        assert failure.value.status == 409
        assert not await store.scan(P.owner, projection.NAMESPACE)
        assert not await store.get(P.owner, "runs", records["run"][1]["run_id"])


@pytest.mark.parametrize("numeric", [False, True])
async def test_transitive_originals_and_no_unverified_summary(tmp_path, numeric):
    records = selected(tmp_path, numeric=numeric)
    first, last = records["memory_run"]
    async with importing(tmp_path, records) as (store, load, url):
        stats = await load()
        assert await load(False) == stats
        assert stats["counts"]["projection_members"] == 8 and stats["counts"]["projections"] == 2
        proof = await store.scan(P.owner, projection.NAMESPACE)
        run = await store.get(P.owner, "runs", last["run_id"])
        dumped = json.dumps([proof, run], ensure_ascii=False)
        assert "private-generated-body" not in dumped and "private-metadata" not in dumped
        assert all(row["content"] not in json.dumps(proof, ensure_ascii=False) for row in records["message"])
        async with store.transaction() as tx:
            assert await Visibility(tx, P.owner).allowed(run)
            assert await Visibility(tx, "demo:bob").allowed(run) is None
        original = first["pending_json"]["compaction_refs"][0]
        async with store.transaction() as tx:
            await tx.delete(P.owner, projection.NAMESPACE, original)
        with pytest.raises(AgentError):
            await load(False)
    app = build_app(Settings(database=url, storage_normalized=True))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://local/api/agent/",
            headers={"Authorization": "Bearer demo-alice"},
        ) as c,
    ):
        page = (await c.get(f"sessions/{SID}/messages")).raise_for_status().json()
        assert len(page) == 10
        assert [m["sequence"] for m in page if m["text"] == HIDDEN] == [6, 10]
        assert (
            await c.get(f"sessions/{SID}/messages", headers={"Authorization": "Bearer demo-bob"})
        ).status_code == 404
        assert (await c.delete(f"sessions/{SID}")).is_success
        assert not await app.state.service.store.scan(P.owner, projection.NAMESPACE)


@pytest.mark.parametrize(
    "fault",
    [
        "early",
        "future",
        "status",
        "retired",
        "wrong_owner",
        "wrong_session",
        "revision",
        "fingerprint",
        "unknown_version",
        "size",
        "member",
        "foreign_member",
        "role",
        "history",
        "message_hash",
        "ref",
        "duplicate",
        "over_limit",
        "initial",
        "missing",
        "missing_table",
        "owner_video",
        "cycle",
        "consent",
        "truncated",
        "gap",
        "not_a_list",
    ],
)
async def test_invalid_projection_stops_import_atomically(tmp_path, fault):
    records = selected(tmp_path)
    header = records["memory_projection"][0]
    member = records["memory_projection_member"][0]
    first = records["memory_run"][0]
    pending = first["pending_json"]
    pid = header["projection_id"]
    if fault == "early":
        header["expires_at"] = (NOW - timedelta(days=1)).isoformat()
    elif fault == "future":
        header["source_history_version"] = 6
    elif fault == "retired":
        header["status"] = "INVALID"
    elif fault == "status":
        header["projection_kind"] = "GLOBAL"
    elif fault == "wrong_owner":
        header["owner_user_id"] = "bob"
    elif fault == "wrong_session":
        header["session_id"] = str(uuid4())
    elif fault == "revision":
        header["revision"] = 0
    elif fault == "fingerprint":
        header["source_fingerprint"] = "a" * 64
    elif fault == "unknown_version":
        header["prompt_version"] = "other-v1"
    elif fault == "size":
        header["input_bytes"] += 1
    elif fault == "member":
        member["message_id"] = records["message"][0]["message_id"]
    elif fault == "foreign_member":
        member["owner_user_id"] = "other"
    elif fault == "role":
        member["run_id"] = records["run"][2]["run_id"]
    elif fault == "history":
        records["run"][1]["history_visible"] = 0
    elif fault == "message_hash":
        member["source_hash"] = "a" * 64
    elif fault == "ref":
        pending.update(compaction_refs=[str(uuid4())], initial_compaction_refs=[])
    elif fault == "duplicate":
        pending["compaction_refs"] = [pid, pid]
    elif fault == "over_limit":
        pending["compaction_refs"] += [str(uuid4()) for _ in range(16)]
    elif fault == "initial":
        pending["initial_compaction_refs"] = [str(uuid4())]
    elif fault == "missing":
        records["memory_projection_member"].pop(1)
    elif fault == "missing_table":
        del records["memory_projection"]
    elif fault == "owner_video":
        records["run"][1]["access_scope_json"].update(videoIds=[1001], readableVideoIds=[1001])
        records["run"][3]["access_scope_json"].update(readableVideoIds=[1001])
    elif fault == "cycle":
        first["run_id"] = records["run"][1]["run_id"]
    elif fault == "consent":
        header["consent_epoch"] = 3
    elif fault == "truncated":
        header["message_count"] = 3
    elif fault == "gap":
        header["from_seq"] = 2
    elif fault == "not_a_list":
        pending["compaction_refs"] = {}
    async with importing(tmp_path, records) as (store, load, _):
        with pytest.raises(AgentError) as failure:
            await load()
        assert failure.value.status == 409
        assert not await store.scan(P.owner, projection.NAMESPACE)
        assert not await store.get(P.owner, "runs", records["run"][1]["run_id"])


@pytest.mark.parametrize(
    "change",
    ["memory", "version", "expiry", "disabled", "content", "moved", "receipt", "owner", "forged", "erased"],
)
async def test_all_dependencies_are_live_and_immutable(tmp_path, change):
    records = selected(tmp_path)
    source = records["run"][1]["run_id"]
    last = records["run"][5]["run_id"]
    records["memory_run"].append(
        dict(
            records["memory_run"][0],
            run_id=source,
            pending_json=None,
            consumed=1,
            selected_json=json.dumps([dict(id=MID, version=3, initial=True)]),
        )
    )
    async with importing(tmp_path, records) as (store, load, _):
        await load()
        row = await store.get(P.owner, "runs", last)
        async with store.transaction() as tx:
            grants = await Visibility(tx, P.owner).allowed(row)
            assert grants
            if change == "memory":
                await tx.delete(P.owner, "memory", MID)
            elif change in ("disabled", "erased"):
                cfg = await tx.get(P.owner, "prefs", "memory")
                if change == "disabled":
                    cfg["mode"] = "OFF"
                else:
                    cfg["eraseEpoch"] += 1
                await tx.put(P.owner, "prefs", "memory", cfg)
            elif change == "version":
                await tx.execute(update(runs).where(runs.c.run_id == source).values(version=3))
            elif change in ("moved", "content"):
                msg = (await tx.get(P.owner, "runs", source))["messages"][0]
                msg.update({"text": "modified"} if change == "content" else {"id": str(uuid4())})
                await tx.execute(
                    update(messages)
                    .where(messages.c.run_id == source, messages.c.role == "USER")
                    .values(body=msg)
                )
            else:
                key = records["memory_projection"][0]["projection_id"]
                doc = await tx.get(P.owner, projection.NAMESPACE, key)
                if change == "expiry":
                    doc["expiresAt"] = NOW.isoformat()
                if change == "receipt":
                    doc["sources"].pop(source)
                if change == "owner":
                    doc["session"] = str(uuid4())
                if change == "forged":
                    doc["revision"] += 1
                await tx.put(P.owner, projection.NAMESPACE, key, doc)
            assert await Visibility(tx, P.owner).allowed(row) is None
            with pytest.raises(AgentError, match="MEMORY_CONTEXT_CHANGED"):
                await Visibility(tx, P.owner).validate(grants)
