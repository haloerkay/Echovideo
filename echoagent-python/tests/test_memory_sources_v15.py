"""Offline full-ledger migration and HTTP lifecycle of Java multi-message memory."""

import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import create_async_engine
from test_java_migration_v13 import (
    AT,
    IDENTITY,
    LATER,
    MID,
    NOW,
    OWNER,
    TID,
    P,
    fixture_data,
    seed,
)
from test_memory_v3 import run

from echoagent import java_history as h
from echoagent import memory, memory_consolidation, memory_sources, memory_support, memory_vectors
from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError, Task
from echoagent.java_migration import LedgerImport
from echoagent.memory_support import POLICY
from echoagent.storage_relational import messages, runs
from echoagent.store import Store, docs

SID = str(uuid4())
EXPIRES = (NOW + timedelta(days=2)).isoformat()
PREFERENCE = "回答请先举例"


def data(path, count=2, *, topic=False, explicit=False):
    records = fixture_data(path)
    records["session"].append(dict(records["session"][0], session_id=SID, next_turn_seq=count + 1))
    records["memory_revision"][0].update(
        scope_type="TOPIC" if topic else "USER",
        scope_key=TID if topic else "self",
        support_policy=POLICY,
        kind="PREFERENCE",
        content=PREFERENCE,
        expires_at=LATER,
    )
    records["memory_source"] = []
    records["memory_dependency"] = []
    for turn in range(1, count + 1):
        source, rid, mid = [str(uuid4()) for _ in range(3)]
        scope = dict(**OWNER, session_id=SID, run_id=rid)
        quote = "示例偏好" if turn == 1 else f"请先举例{turn}"
        query = "记住这条：" + quote
        answer = dict(text="好的。", evidenceIds=[], dataNotes=[])
        snap = dict(
            runId=rid,
            sessionId=SID,
            turnSeq=turn,
            status="SUCCEEDED",
            traceId=uuid4().hex,
            answer=answer,
            createdAt=AT,
        )
        records["run"].append(
            dict(
                records["run"][0],
                **scope,
                turn_seq=turn,
                trace_id=snap["traceId"],
                snapshot_json=snap,
                request_json=dict(message=query),
                idempotency_key=rid,
                access_scope_json=dict(**IDENTITY, videoIds=[], readableVideoIds=[]),
            )
        )
        for i, (role, value) in enumerate((("USER", query), ("ASSISTANT", answer["text"]))):
            records["message"].append(
                dict(
                    **scope,
                    role=role,
                    message_seq=turn * 2 - 1 + i,
                    message_id=mid if i == 0 else str(uuid4()),
                    content=value,
                    content_sha256=h.digest(value),
                    created_at=AT,
                )
            )
        records["run_event"].extend(
            [
                dict(records["run_event"][0], **scope, payload_json=answer),
                dict(records["run_event"][1], **scope, payload_json=dict(run_id=rid, status="SUCCEEDED")),
            ]
        )
        records["memory_source"].append(
            dict(
                **OWNER,
                source_id=source,
                source_kind="EXPLICIT_DECLARATION" if explicit else "AUTO_EXTRACTED",
                declaration=quote,
                status="ACTIVE",
                origin_session_id=SID,
                origin_run_id=rid,
                origin_message_id=mid,
                origin_message_hash=h.digest(query),
                source_expires_at=EXPIRES if turn == 1 else LATER,
                content_hash=h.digest(quote),
            )
        )
        records["memory_dependency"].append(dict(**OWNER, memory_id=MID, version=3, source_id=source))
    return records


@asynccontextmanager
async def importing(path, records):
    engine = create_async_engine("sqlite+aiosqlite://")
    url = "sqlite+aiosqlite:///" + (path / "history.db").as_posix()
    target = Store(url, normalized=True)
    await target.start()
    try:
        async with engine.begin() as db:
            inventory = await seed(db, records)

            async def load(write=True):
                async with target.transaction() as tx:
                    return await LedgerImport(db, tx, inventory, None, path, "isolated-demo", write).process()

            yield target, load, url
    finally:
        await target.close()
        await engine.dispose()


@asynccontextmanager
async def client(path, **options):
    async with importing(path, data(path, **options)) as (_, load, url):
        assert await load() == await load(False)
    app = build_app(
        Settings(database=url, storage_normalized=True, memory_consolidation=True, share_preferences=True)
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            base_url="http://local/api/agent/",
            headers={"Authorization": "Bearer demo-alice"},
            transport=httpx.ASGITransport(app=app),
        ) as c,
    ):
        yield c, app.state.service


@pytest.mark.parametrize("count,topic,explicit", [(1, False, False), (2, True, False), (6, False, True)])
async def test_import_and_verify_all_witnesses(tmp_path, count, topic, explicit):
    records = data(tmp_path, count, topic=topic, explicit=explicit)
    async with importing(tmp_path, records) as (target, load, _):
        report = await load()
        assert report == await load(False)
        item = await target.get(P.owner, "memory", MID)
        assert datetime.fromisoformat(item["content"]["expiresAt"]) == datetime.fromisoformat(EXPIRES)
        binding = await target.get(P.owner, memory_sources.ORIGINS, MID)
        assert binding["session"] == SID and binding["run"] == records["run"][-1]["run_id"]
        assert binding["explicit"] is explicit
        assert len(binding["supports"]) == count
        assert "示例偏好" not in json.dumps(binding, ensure_ascii=False)
        assert not await target.get("demo:bob", "memory", MID)
        binding["supports"].popitem()
        async with target.transaction() as tx:
            await tx.put(P.owner, memory_sources.ORIGINS, MID, binding)
        with pytest.raises(AgentError, match=h.MISMATCH):
            await load(False)


@pytest.mark.parametrize(
    "fault",
    [
        "limit",
        "session",
        "other_session",
        "other_owner",
        "other_tenant",
        "topic",
        "expired",
        "untimed",
        "deleted",
        "hash",
        "quote",
        "fragment",
        "assistant",
        "duplicate",
        "unbound",
        "mixed",
        "legacy",
        "unknown",
        "retired",
        "video",
    ],
)
async def test_refuse_entire_import_on_one_bad_dependency(tmp_path, fault):
    records = data(tmp_path, 7 if fault == "limit" else 2, topic=fault == "topic")
    rev = records["memory_revision"][0]
    src = records["memory_source"][0]
    if fault == "session":
        rev.update(scope_type="SESSION", scope_key=SID)
    if fault == "other_session":
        src.update(origin_session_id=records["session"][0]["session_id"])
    if fault == "other_owner":
        src.update(owner_user_id="bob")
    if fault == "other_tenant":
        src.update(tenant_id="other")
    if fault == "topic":
        records["memory_topic"][0]["name"] = "不存在"
    if fault == "expired":
        src.update(source_expires_at=AT)
    if fault == "untimed":
        src.update(source_expires_at=None)
    if fault == "deleted":
        src.update(status="DELETED")
    if fault == "hash":
        src.update(origin_message_hash="0" * 64)
    if fault == "quote":
        src.update(content_hash="0" * 64)
    if fault == "fragment":
        src.update(declaration="没有说过", content_hash=h.digest("没有说过"))
    if fault == "assistant":
        msg = records["message"][3]
        src.update(
            origin_message_id=msg["message_id"],
            origin_message_hash=msg["content_sha256"],
            declaration=msg["content"],
            content_hash=msg["content_sha256"],
        )
    if fault == "duplicate":
        src.update(origin_run_id=records["memory_source"][1]["origin_run_id"])
    if fault == "unbound":
        records["memory_dependency"][0]["source_id"] = str(uuid4())
    if fault == "mixed":
        src.update(source_kind="EXPLICIT_DECLARATION")
    if fault == "legacy":
        rev["support_policy"] = "LEGACY_V1"
    if fault == "unknown":
        rev["support_policy"] = "ANY"
    if fault == "retired":
        records["memory_index"] = [dict(**OWNER, memory_id=MID, version=3, retired=1)]
    if fault == "video":
        records["run"][1]["access_scope_json"]["readableVideoIds"] = [1001]
    async with importing(tmp_path, records) as (target, load, _):
        with pytest.raises(AgentError):
            await load()
        async with target.transaction() as tx:
            for table in (runs, docs):
                assert (await tx.execute(select(table).limit(1))).first() is None


@pytest.mark.parametrize("action", ["delete_session", "manual", "reset", "delete"])
async def test_memory_lifecycle_and_no_public_witnesses(tmp_path, action):
    async with client(tmp_path) as (c, svc):
        path = f"memories/{MID}"
        entry = (await c.get(path)).raise_for_status().json()
        assert set(entry) == {"id", "sequence", "version", "content", "createdAt"}
        assert (await c.get("memories")).json()["items"] == [entry]
        assert (await c.get(path, headers={"Authorization": "Bearer demo-bob"})).status_code == 404
        headers = {"Idempotency-Key": str(uuid4())}
        async with svc.store.transaction() as tx:
            await tx.put(P.owner, memory_vectors.CURRENT, MID, "v")
            await tx.put(P.owner, memory_vectors.CACHE, "v", {"vector": "old"})
        if action == "manual":
            body = dict(expectedVersion=3, content=dict(entry["content"], text="本人编辑"))
            assert (await c.patch(path, json=body, headers=headers)).raise_for_status().json()["version"] == 4
        if action == "delete":
            (await c.delete(path + "?expectedVersion=3", headers=headers)).raise_for_status()
        if action == "reset":
            (await c.post("memories/reset", headers=headers)).raise_for_status()
        (await c.delete(f"sessions/{SID}")).raise_for_status()
        if action == "manual":
            assert (await c.get(path)).json()["content"]["text"] == "本人编辑"
        else:
            assert (await c.get(path)).status_code == 404
            assert (await c.get("memory-settings")).json()["eraseEpoch"] == 3
        for name in (memory_sources.ORIGINS, memory_vectors.CACHE, memory_vectors.CURRENT):
            assert not await svc.store.scan(P.owner, name)


@pytest.mark.parametrize("fault", ["message", "metadata", "link", "missing", "expiry"])
async def test_changed_origin_not_visible_to_any_reader_or_reviewer(tmp_path, fault, monkeypatch):
    async with client(tmp_path) as (c, svc):
        path = f"memories/{MID}"
        entry = (await c.get(path)).raise_for_status().json()
        history = await run(c, svc, "查看我的记忆")
        assert (await c.get(history + "/memory")).json()["items"][0]["available"]
        task = Task(history.split("/")[-1], "", P, "给我些灵感", {}, NOW.date())
        assert (await memory.for_chat(svc, task))[0] == [PREFERENCE]
        async with svc.store.transaction() as tx:
            origin = await tx.get(P.owner, memory_sources.ORIGINS, MID)
            if fault == "message":
                clause = (messages.c.session_id == SID) & (messages.c.sequence == 1)
                original = (await tx.execute(select(messages.c.body).where(clause))).scalar_one()
                await tx.execute(update(messages).where(clause).values(body=dict(original, text="更改")))
            if fault == "metadata":
                await tx.execute(update(runs).where(runs.c.session_id == SID).values(version=2))
            if fault == "link":
                origin["supports"].popitem()
                await tx.put(P.owner, memory_sources.ORIGINS, MID, origin)
            if fault == "missing":
                await tx.delete(P.owner, memory_sources.ORIGINS, MID)
        if fault == "expiry":

            class Expired(datetime):
                @classmethod
                def now(cls, tz=None):
                    return cls.fromisoformat(EXPIRES)

            # Simulate expiration between the local visibility gate and the SQL read.
            monkeypatch.setattr(memory_support, "datetime", Expired)
        assert (await c.get(path)).status_code == 404
        assert not (await c.get("memories")).json()["items"]
        assert not (await c.get(history + "/memory")).json()["items"][0]["available"]
        assert await memory.for_chat(svc, task) == ([], [])
        assert PREFERENCE not in (await c.get(await run(c, svc, "查看我的记忆"))).text
        response = await c.patch(
            path,
            json=dict(expectedVersion=3, content=entry["content"]),
            headers={"Idempotency-Key": str(uuid4())},
        )
        assert response.status_code == 404
        ref = dict(id=MID, version=3, consentEpoch=7)
        with pytest.raises(AgentError, match="MEMORY_CONTEXT_CHANGED"):
            async with svc.store.transaction() as tx:
                await memory.validate_refs(tx, P.owner, [ref])
        principal = await svc.bridge.principal("demo-alice")
        assert not await memory_consolidation.generate(svc, principal)


async def test_recheck_review_and_owner_mapping(tmp_path):
    async with client(tmp_path) as (c, svc):
        content = (await c.get(f"memories/{MID}")).json()["content"]
        added = await c.post(
            "memories",
            json=dict(content=content, expectedVersion=0),
            headers={"Idempotency-Key": str(uuid4())},
        )
        fresh = added.raise_for_status().json()["id"]
        principal = await svc.bridge.principal("demo-alice")
        [proposal] = await memory_consolidation.generate(svc, principal)
        assert [item["id"] for item in proposal["items"]] == [fresh, MID]
        await memory_consolidation.review(svc, principal, proposal["id"], "CONFIRM")
        other = await svc.bridge.principal("demo-bob")
        async with svc.store.transaction() as tx:
            for ns in ("memory", memory_sources.ORIGINS):
                await tx.put(other.owner, ns, MID, await tx.get(P.owner, ns, MID))
            original = await tx.get(P.owner, memory_sources.ORIGINS, MID)
            original["explicit"] = True
            await tx.put(P.owner, memory_sources.ORIGINS, MID, original)
        assert (
            await c.get(f"memories/{MID}", headers={"Authorization": "Bearer demo-bob"})
        ).status_code == 404
        assert not await memory_consolidation.list_reviews(svc, principal)
        with pytest.raises(AgentError, match="MEMORY_VERSION_CONFLICT"):
            await memory_consolidation.apply_confirmed(svc, principal, proposal["id"], {MID: 3, fresh: 1})
