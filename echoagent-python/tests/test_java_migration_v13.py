"""Offline invariants complement the opt-in real Flyway and Java writer drill."""

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from echoagent import java_history as h
from echoagent import java_migration as migration
from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError, Principal
from echoagent.storage_relational import runs
from echoagent.store import Store, docs

NOW = datetime.now(UTC)
AT = NOW.isoformat()
LATER = (NOW + timedelta(days=8)).isoformat()
P = Principal("demo", "alice", "")
SID, RID, TID, MID, DELETED = [str(uuid4()) for _ in range(5)]
OWNER = dict(tenant_id="demo", owner_user_id="alice")
SCOPE = dict(**OWNER, session_id=SID, run_id=RID)
IDENTITY = dict(tenantId="demo", userId="alice")
RAW = "ar_" + str(uuid4())
HTML = "rp_" + str(uuid4())
EID = "ev_" + str(uuid4())


def test_flyway_inventory_covers_each_created_table_once():
    path = Path(__file__).resolve().parents[2] / "EchoVideo/agent/src/main/resources/db/migration"
    scripts = list(path.glob("V*.sql"))
    tables = set()
    for file in scripts:
        tables.update(
            re.findall(
                r"(?im)^\s*CREATE\s+TABLE\s+(?:IF NOT EXISTS\s+)?(\w+)", file.read_text(encoding="utf-8-sig")
            )
        )
    assert len(scripts) == 36 and len(tables) == 58 and migration.TABLES == tables
    assert len(migration.MIGRATE) + len(migration.EXCLUDE) + len(migration.REBUILD) == 58
    assert {
        "demo_video_metric",
        "agent_report_leases",
        "agent_tool_call",
        "agent_outbox",
    } <= migration.EXCLUDE


def history(path):
    page = "<html><body>合成报告</body></html>"
    answer = dict(text="昨天有 4 条弹幕。", evidenceIds=[EID], dataNotes=[])
    query = "昨天有多少弹幕？"
    snapshot = dict(
        runId=RID,
        sessionId=SID,
        turnSeq=1,
        status="SUCCEEDED",
        traceId=uuid4().hex,
        answer=answer,
        createdAt=AT,
        preparation={"prompt": "private-example"},
        executionPolicy={"semanticsVersion": "java", "token": "private-example"},
    )
    access = dict(**IDENTITY, videoIds=[1001], readableVideoIds=[1001], authorizationRef="private-example")
    row = dict(
        **SCOPE,
        status="SUCCEEDED",
        turn_seq=1,
        trace_id=snapshot["traceId"],
        snapshot_json=snapshot,
        request_json=dict(message=query),
        access_scope_json=access,
        idempotency_key="settled",
        reply_to_run_id=None,
        version=9,
        deadline_at=LATER,
        last_event_seq=2,
        data_expires_at=LATER,
        events_expires_at=LATER,
    )
    texts = [
        dict(
            **SCOPE,
            role=role,
            message_seq=i,
            message_id=str(uuid4()),
            content=value,
            content_sha256=h.digest(value),
            created_at=AT,
        )
        for i, (role, value) in enumerate((("USER", query), ("ASSISTANT", answer["text"])), 1)
    ]
    log = [
        dict(**SCOPE, event_type="ANSWER", event_seq=1, payload_json=answer, done_marker=None, created_at=AT),
        dict(
            **SCOPE,
            event_type="DONE",
            event_seq=2,
            payload_json=dict(run_id=RID, status="SUCCEEDED"),
            done_marker=1,
            created_at=AT,
        ),
    ]
    facts = {"metric": "bullet_count", "videoId": 1001, "value": 4}
    raw = json.dumps(facts)
    receipts = [
        dict(**SCOPE, evidence_id=EID, facts_json=facts, content_sha256=h.digest(raw), raw_artifact_id=RAW)
    ]
    assets = []
    for aid, body, ext, media in (
        (RAW, raw, ".json", "application/json"),
        (HTML, page, ".html", "text/html"),
    ):
        key = aid + ext
        (path / key).write_bytes(body.encode())
        assets.append(
            dict(
                **SCOPE,
                artifact_id=aid,
                object_key=key,
                media_type=media,
                size_bytes=len(body.encode()),
                status="READY",
                content_sha256=h.digest(body),
                source_evidence_id=EID if aid == HTML else None,
            )
        )
    return row, texts, log, receipts, assets


@pytest.mark.parametrize(
    "fault",
    [
        "gap",
        "duplicate",
        "marker",
        "end",
        "extra",
        "answer",
        "corrupt",
        "foreign",
        "message",
        "missing",
        "turn",
        "login",
        "owner",
        "account",
        "unfinished",
        "reference",
        "repeat",
        "credential",
        "look",
        "scope",
    ],
)
def test_no_partial_or_reassigned_turn(tmp_path, fault):
    r, m, e, b, a = history(tmp_path)
    if fault == "gap":
        e[0]["event_seq"] = 3
    if fault == "duplicate":
        e[0]["event_type"] = "DONE"
    if fault == "marker":
        e[-1]["done_marker"] = None
    if fault == "end":
        e[-1]["payload_json"]["status"] = "FAILED"
    if fault == "extra":
        e.append(e[-1])
    if fault == "answer":
        e[0]["payload_json"] = {"text": "伪造"}
    if fault == "corrupt":
        m[0]["content"] = "新值"
    if fault == "foreign":
        m[0]["owner_user_id"] = "bob"
    if fault == "message":
        m[1]["message_seq"] = 1
    if fault == "missing":
        m.pop()
    if fault == "turn":
        r["turn_seq"] = 0
    if fault == "login":
        r["access_scope_json"]["userId"] = "bob"
    if fault == "owner":
        b[0]["tenant_id"] = "another"
    if fault == "account":
        e[1]["session_id"] = str(uuid4())
    if fault == "unfinished":
        r["status"] = "WAITING_OPERATION"
    if fault == "reference":
        r["snapshot_json"]["answer"]["evidenceIds"] = ["missing"]
    if fault == "repeat":
        b.append(b[0])
    if fault == "credential":
        e[-1]["payload_json"]["authorizationRef"] = "opaque"
    if fault == "look":
        b[0]["facts_json"] = {"kind": "resource-lookup-v1", "videoIds": [1002]}
    if fault == "scope":
        r["access_scope_json"]["videoIds"] = []
    with pytest.raises(AgentError):
        grants = h.access(r)
        facts = h.evidence(r, b, grants, P)
        h.archive_run(r, None, m, e, facts, grants)


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "size",
        "sha",
        "body",
        "raw",
        "detach",
        "expired",
        "other",
        "escape",
        "kind",
        "mix",
        "unknown",
    ],
)
def test_immutable_objects_and_evidence(tmp_path, fault):
    r, _, _, facts, assets = history(tmp_path)
    item = assets[0]
    file = tmp_path / item["object_key"]
    if fault == "missing":
        file.unlink()
    if fault == "size":
        item["size_bytes"] += 1
    if fault == "sha":
        item["content_sha256"] = "0" * 64
    if fault == "body":
        file.write_bytes(b"x" * item["size_bytes"])
    if fault == "raw":
        facts[0]["facts_json"]["value"] = 99
    if fault == "detach":
        assets.pop(0)
    if fault == "expired":
        item["status"] = "DELETED"
    if fault == "other":
        item["owner_user_id"] = "bob"
    if fault == "escape":
        item["object_key"] = "../object.json"
    if fault == "kind":
        item["media_type"] = "text/html"
    if fault == "mix":
        assets[1]["run_id"] = str(uuid4())
    if fault == "unknown":
        assets[1]["source_evidence_id"] = "nonexistent"
    with pytest.raises(AgentError):
        h.artifacts(r, assets, facts, tmp_path)


@pytest.mark.parametrize(
    "bad",
    [
        "RUNNING",
        "QUEUED",
        "WAITING_OPERATION",
        "DISPATCHING",
        "PENDING",
        "RESERVED",
        "PROCESSING",
        "RETRY_WAIT",
        "PREPARED",
        "RESULT_STAGED",
        "WAITING_AUTH",
        "INFLIGHT",
        "UNKNOWN",
        "CLAIMED",
    ],
)
async def test_inspect_refuses_outstanding_operations(bad):
    class Result(list):
        def scalars(self):
            return self

        def all(self):
            return self

    class Inventory:
        async def execute(self, q):
            sql = str(q)
            if "information_schema" in sql:
                return Result(migration.TABLES | {"flyway_schema_history"})
            if "flyway_schema_history" in sql:
                return Result((k, 1, f"V{k}__sample.sql") for k in range(1, 37))
            assert sql == "SELECT DISTINCT state FROM agent_tool_call"
            return Result([bad])

        async def scalar(self, q):
            return int("agent_tool_call" in str(q))

    with pytest.raises(AgentError, match=h.BUSY):
        await migration.inventory(Inventory())


def fixture_data(path):
    r, m, e, b, a = history(path)
    return dict(
        session=[
            dict(
                **OWNER,
                session_id=SID,
                next_turn_seq=2,
                session_epoch=1,
                history_version=1,
                generation=1,
                version=3,
                status="OPEN",
                expires_at=LATER,
            )
        ],
        run=[r],
        message=m,
        run_event=e,
        evidence=b,
        artifact=a,
        creator_draft=[
            dict(
                run_id=RID,
                payload=dict(
                    **IDENTITY,
                    runId=RID,
                    videoId="1001",
                    kind="COMMENT",
                    state="DRAFT",
                    items=[dict(id="1", text="示例")],
                ),
            )
        ],
        memory_account=[
            dict(
                **OWNER,
                memory_seq=4,
                settings_version=9,
                consent_epoch=7,
                erase_epoch=2,
                mode="ON",
                auto_extract=0,
            )
        ],
        memory_item=[
            dict(**OWNER, memory_id=MID, current_version=3, status="ACTIVE"),
            dict(**OWNER, memory_id=DELETED, current_version=1, status="DELETED"),
        ],
        memory_topic=[dict(**OWNER, topic_id=TID, name="示例偏好")],
        memory_tombstone=[dict(**OWNER, target_id=DELETED, erase_epoch=2, created_at=AT)],
        memory_revision=[
            dict(
                **OWNER,
                memory_id=MID,
                version=3,
                scope_type="TOPIC",
                scope_key=TID,
                kind="GOAL",
                content="快速剪辑",
                valid_from_seq=3,
                valid_to_seq=None,
                created_at=AT,
                expires_at=None,
            )
        ],
        memory_source=[
            dict(
                **OWNER,
                source_id="source",
                source_kind="MANUAL",
                status="ACTIVE",
                origin_session_id=None,
                origin_run_id=None,
                source_expires_at=None,
                content_hash=h.digest("快速剪辑"),
            )
        ],
        memory_dependency=[dict(**OWNER, memory_id=MID, version=3, source_id="source")],
    )


async def seed(db, data):
    for table, rows in data.items():
        columns = list(rows[0])
        await db.execute(text(f"CREATE TABLE agent_{table} ({','.join(columns)})"))
        for row in rows:
            params = {
                k: json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else v for k, v in row.items()
            }
            await db.execute(
                text(f"INSERT INTO agent_{table} VALUES ({','.join(':' + k for k in columns)})"), params
            )
    await db.execute(
        text(
            "CREATE TABLE agent_feedback_job (job_id,run_id,tenant_id,user_id,phase,model_calls,charged_tokens,version,completed_work)"
        )
    )
    tables = {f"agent_{k}": len(v) for k, v in data.items()}
    return dict(flyway="36", tables={name: tables.get(name, 0) for name in migration.TABLES})


@pytest.fixture
async def archive(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite://")
    url = "sqlite+aiosqlite:///" + (tmp_path / "history.db").as_posix()
    try:
        async with engine.begin() as db:
            data = fixture_data(tmp_path)
            inventory = await seed(db, data)

            async def load(write, owners=None):
                target = Store(url, normalized=True)
                try:
                    await target.start()
                    async with target.transaction() as tx:
                        return await migration.LedgerImport(
                            db, tx, inventory, owners, tmp_path, "isolated-demo", write
                        ).process()
                finally:
                    await target.close()

            yield db, load, url
    finally:
        await engine.dispose()


async def test_real_target_readback_and_frozen_history(archive, monkeypatch):
    monkeypatch.setenv("ECHO_MEMORY_ENABLED", "1")
    db, load, url = archive
    result = await load(True)
    assert result == await load(False)
    assert result["counts"]["messages"] == 2 and result["counts"]["done"] == 1
    app = build_app(Settings(database=url, storage_normalized=True))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            base_url="http://local/api/agent/",
            headers={"Authorization": "Bearer demo-alice"},
            transport=httpx.ASGITransport(app=app),
        ) as client,
    ):
        run = f"runs/{RID}"
        report = f"{run}/reports/{HTML}"
        draft = f"{run}/creator-draft"
        paths = [
            run,
            f"sessions/{SID}/messages",
            f"{run}/evidence/{EID}",
            f"{run}/artifacts",
            report,
            draft,
            f"memories/{MID}",
            f"{run}/events",
        ]
        for path in paths:
            response = await client.get(path)
            assert response.status_code == 200 and "private-example" not in response.text
            assert (await client.get(path, headers={"Authorization": "Bearer demo-bob"})).status_code == 404
        assert (await client.get(f"memories/{DELETED}")).status_code == 404
        assert (await client.get(f"memories/{MID}")).json()["version"] == 3
        assert (await client.get("memory-settings")).json()["eraseEpoch"] == 2
        assert (await client.get(report + "/json")).status_code == 404
        assert (await client.post(draft + "/confirm", json={"items": []})).status_code == 409
        assert (await client.post("runs", json=dict(message="继续", sessionId=SID))).status_code == 409
        assert (await client.get(f"{run}/events", headers={"Last-Event-ID": "1"})).text.count(
            "event:DONE"
        ) == 1
        svc = app.state.service

        async def revoked(*a, **kw):
            raise AgentError("FORBIDDEN", 403)

        monkeypatch.setattr(svc.bridge, "require", revoked)
        for path in paths[:6]:
            assert (await client.get(path)).status_code == 403
    assert await load(False) == result


@pytest.mark.parametrize(
    "fault",
    [
        "digest",
        "tomb",
        "mode",
        "source",
        "next",
        "sid",
        "grant",
        "overlap",
        "version",
        "deleted",
        "status",
        "closed",
        "unmapped_scope",
    ],
)
async def test_transaction_aborts_on_source_disagreement(archive, fault):
    db, load, url = archive
    sql = {
        "digest": "UPDATE agent_message SET content='changed'",
        "tomb": "UPDATE agent_memory_tombstone SET erase_epoch=8",
        "mode": "UPDATE agent_memory_account SET mode='NONE'",
        "source": "UPDATE agent_memory_source SET status='DELETED'",
        "next": "UPDATE agent_session SET next_turn_seq=10",
        "sid": "UPDATE agent_message SET session_id='other'",
        "grant": "UPDATE agent_memory_dependency SET source_id='gone'",
        "overlap": "UPDATE agent_memory_tombstone SET target_id='" + MID + "'",
        "version": "UPDATE agent_memory_item SET current_version=7",
        "deleted": "DELETE FROM agent_memory_tombstone",
        "status": "UPDATE agent_run SET status='QUEUED'",
        "closed": "UPDATE agent_session SET status='DELETING'",
        "unmapped_scope": "UPDATE agent_memory_revision SET scope_type='SESSION'",
    }
    await db.execute(text(sql[fault]))
    with pytest.raises(AgentError):
        await load(True)
    target = Store(url, normalized=True)
    try:
        await target.start()
        async with target.transaction() as tx:
            for table in (runs, docs):
                assert (await tx.execute(select(table).limit(1))).first() is None
    finally:
        await target.close()


@pytest.mark.parametrize(
    "change",
    [
        "extra",
        "memory",
        "event",
        "messages",
        "tombstone",
        "object",
        "version",
        "topic",
        "marker",
        "run_version",
    ],
)
async def test_verify_never_repairs_a_modified_target(archive, change):
    _, load, url = archive
    await load(True)
    store = Store(url, normalized=True)
    try:
        await store.start()
        async with store.transaction() as tx:
            if change in {"event", "messages"}:
                table = "echo_events_v2" if change == "event" else "echo_messages_v2"
                await tx.execute(text(f"DELETE FROM {table} WHERE sequence=1"))
            elif change == "run_version":
                await tx.execute(text("UPDATE echo_runs_v2 SET version=3"))
            elif change == "version":
                entry = await tx.get(P.owner, "memory", MID)
                await tx.put(P.owner, "memory", MID, {**entry, "version": 33})
            elif change == "marker":
                await tx.delete(*migration.MARKER)
            elif change == "extra":
                await tx.put(P.owner, "memory", "unbound", {})
            else:
                ns, key = {
                    "memory": ("memory", MID),
                    "tombstone": ("memory_tombstones", DELETED),
                    "object": ("artifacts", RID),
                    "topic": ("topics", TID),
                }[change]
                await tx.delete(P.owner, ns, key)
    finally:
        await store.close()
    for _ in range(2):
        with pytest.raises(AgentError):
            await load(False)


async def test_mapping_is_explicit_owner_scoped_and_verified(archive):
    _, load, _ = archive
    with pytest.raises(AgentError):
        await load(True, {})
    with pytest.raises(AgentError):
        await load(True, {("demo", "alice"): ("demo", "a:b")})
    owners = {("demo", "alice"): ("demo", "creator")}
    result = await load(True, owners)
    assert result == await load(False, owners)
    with pytest.raises(AgentError):
        await load(False)


@pytest.mark.parametrize(
    "url",
    [
        "sqlite+aiosqlite://",
        "sqlite+aiosqlite:///:memory:",
        "mysql+asyncmy://other@host:3306/db",
        "postgresql://host/db",
    ],
)
def test_source_alias_and_disposable_target_refused(url):
    with pytest.raises(AgentError):
        migration.check_urls("mysql+asyncmy://host/db", url)


@pytest.mark.parametrize("src,dest", [("demo", "live"), ("live", "demo"), ("demo", "demo")])
def test_demo_owners_cannot_be_mapped_into_business(src, dest):
    projection = migration.LedgerImport(
        None, None, {}, {(src, "a"): (dest, "b")}, None, "https://site.invalid", False
    )
    with pytest.raises(AgentError, match="JAVA_MIGRATION_OWNER_MAPPING"):
        projection.actor(dict(tenant_id=src, owner_user_id="a"))


@pytest.mark.parametrize("fault", ["id", "duplicate", "video", "topic", "unknown", "pending", "playback"])
def test_reject_corrupt_archived_drafts(tmp_path, fault):
    data = fixture_data(tmp_path)
    r = data["run"][0]
    row = data["creator_draft"][0]
    draft = row["payload"]
    if fault == "id":
        draft["items"][0]["id"] = "x"
    elif fault == "duplicate":
        draft["items"] *= 2
    elif fault == "video":
        draft["videoId"] = "2001"
    elif fault == "topic":
        draft["basis"] = dict(itemTopics={"1": "T1"})
    elif fault == "unknown":
        draft["basis"] = dict(videoEvidenceId="absent")
    elif fault == "pending":
        draft["state"] = "PUBLISHING"
    else:
        draft["kind"] = "DANMAKU"
        draft["items"][0]["playbackMs"] = 3_600_000
    with pytest.raises(AgentError):
        h.archive_draft(r, row, P, h.access(r), {})


def test_registry_rejects_owner_collisions_and_ambiguous_json(tmp_path):
    path = tmp_path / "owners.json"
    path.write_text(json.dumps([["aa", "a", "demo", "u"], ["bb", "b", "demo", "u"]]), encoding="utf8")
    with pytest.raises(AgentError):
        migration.mapping(path)
    with pytest.raises(AgentError):
        h.decoded('{"runId":"1","runId":"2"}')


@pytest.mark.parametrize(
    "defect",
    [None, "digest", "grant", "chunks", "foreign", "owner", "counts", "source", "version", "duplicate"],
)
def test_verified_report_rehydrates_private_originals(tmp_path, defect):
    registered = set()

    def write(key, obj):
        key = f"fb_{key}.json"
        b = json.dumps(obj, ensure_ascii=False).encode()
        (tmp_path / key).write_bytes(b)
        registered.add(key)
        return dict(key=key, bytes=len(b), sha256=h.digest(b))

    job = dict(job_id="job", phase="READY", run_id=RID)
    request = dict(query=dict(videoId=1001), sources=["COMMENT"])
    binding = dict(jobId="job", request=request)
    quote = dict(id="C:12", text="例句", source="COMMENT", createdAt=AT, likeCount=2)
    if defect == "source":
        quote["source"] = "DANMAKU"
    chunk = write("part", dict(units=[quote, quote] if defect == "duplicate" else [quote]))
    if defect == "digest":
        chunk["sha256"] = "0" * 64
    if defect == "chunks":
        registered.clear()
    partition = dict(source="COMMENT", counts={"comments": 1}, chunks=[chunk])
    snap = dict(
        version="shared-feedback-snapshot-v1",
        runId=RID,
        **IDENTITY,
        request=request,
        counts={"comments": 1},
        partitions={"COMMENT": partition},
    )
    if defect == "grant":
        snap["request"] = {}
    if defect == "owner":
        snap["userId"] = "bob"
    if defect == "foreign":
        snap["runId"] = str(uuid4())
    if defect == "counts":
        snap["counts"]["comments"] = 2
    if defect == "version":
        snap["version"] = "unknown"
    refs = [
        dict(
            step="REPORT_JSON",
            state="COMPLETE",
            result_json=write("report", dict(schemaVersion="feedback-report-json-v1")),
        ),
        dict(step="SNAPSHOT", state="COMPLETE", result_json=write("snapshot", snap)),
    ]
    args = (SCOPE, job, refs, registered, tmp_path, binding)
    if defect:
        with pytest.raises(AgentError):
            h.report_json(*args)
    else:
        assert h.report_json(*args)["originalSearchPool"][0]["text"] == "例句"
