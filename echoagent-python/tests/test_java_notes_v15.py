"""Java full-video publications are independent of chat and new model policies."""

import json

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from test_java_migration_v13 import seed

from echoagent import java_history as h
from echoagent import java_migration as migration
from echoagent import java_notes as notes
from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError, Principal
from echoagent.store import Store
from echoagent.video.bridge import video

JID = "10000000-0000-0000-0000-000000000001"
OWNER = Principal("demo", "alice", "").owner
# Fixed vectors from the original Java NotesJob.sourcePlan (Jackson),
# MysqlNotesJobStore.rootKey field order and NotesDocument.contentDigest.
ROOT = "a52c6413f63acd3dd31a0e51d8c2a9ab4eb41bcc82cb32429a0d7ddee3d0840d"
PLAN = "af93f186b30d6c36b096a7580ecda1d761d491d49675fe36ba2de7212091b6e2"
DIGEST = "236a1615fd5592cd21b8155eb77e909af7da187a9a0d13d4428908f46cb9eec7"
SOURCE = "b37b61ba3eb892a457db25c9b87fc90d5aff5b83353a6462b0e1944fffb46033"
PATH = "videos/1001/notes"
DOC = f"{PATH}/{JID}/document"


def envelope():
    asset = dict(
        tenantId="demo", videoId="1001", sourceVersion=SOURCE, authorizationDomain="public", revocationEpoch=1
    )
    span = dict(startMs=0, endMs=31000)
    unit = dict(
        id="clip:0:31000",
        asset=asset,
        owned=span,
        dependency=span,
        audio="TRANSCRIBED",
        visual="SAMPLED",
        audioDigest="a" * 64,
        visualDigest="b" * 64,
        sampledAtMs=[10, 30999],
    )
    cov = dict(asset=asset, durationMs=31000, policyDigest=notes._hash(["analysis"]), units=[unit])
    refs = [
        dict(unitId=unit["id"], modality=mod, range=span, sourceDigest=unit[mod.lower() + "Digest"])
        for mod in ("AUDIO", "VISUAL")
    ]
    block = dict(kind="TABLE", text="", items=[], rows=[["帧", "旁白"]], citations=refs)
    sec = dict(id="section-1", title="第一节", range=span, blocks=[block], uncertainties=[])
    doc = dict(
        schemaVersion=1,
        title="摘要🎬",
        overview="概览",
        keyPoints=["要点"],
        sections=[sec],
        conclusions=[],
        coverage=cov,
    )
    quality = dict(documentDigest=DIGEST, policyDigest="c" * 64, passed=True, majorIssues=[])
    return dict(
        schemaVersion=1,
        rootId=JID,
        generation=1,
        planDigest=PLAN,
        quality=quality,
        qualityPolicyDigest=quality["policyDigest"],
        document=doc,
    )


def tables(root, env, *, aliases=2):
    snapshot = env["document"]
    quality = env["quality"]
    checksum = quality["documentDigest"] = notes.document_digest(snapshot)
    body = json.dumps(env, sort_keys=True, ensure_ascii=False).encode()
    key = "notes-" + notes._hash([JID, 1, PLAN, h.digest(body)]) + ".json"
    ref = dict(objectKey=key, bytes=len(body), sha256=h.digest(body), documentDigest=checksum)
    (root / key).write_bytes(body)
    pub = dict(
        root_id=JID,
        generation=1,
        reference_json=ref,
        document_digest=checksum,
        plan_digest=PLAN,
        source_snapshot_digest="e" * 64,
        quality_policy_digest="c" * 64,
        quality_json=quality,
    )
    policy = dict(
        language="zh",
        schemaVersion="1",
        analysisVersion="analysis",
        generationVersion="generation",
        segmentMs=60000,
        overlapMs=5000,
        budgetMicros=100000,
    )
    request = dict(
        tenantId="demo",
        userId="alice",
        asset=envelope()["document"]["coverage"]["asset"],
        durationMs=31000,
        policy=policy,
        idempotencyKey="original-0",
    )
    job = dict(
        job_id=JID,
        root_key=ROOT,
        tenant_id="demo",
        user_id="alice",
        request_json=request,
        status="READY",
        version=9,
        generation=1,
        plan_digest=PLAN,
        budget_micros=100000,
        reserved_micros=0,
        used_micros=123,
        document_digest=checksum,
        error_code=None,
    )
    bindings = [
        dict(
            tenant_id="demo",
            user_id="alice",
            idempotency_key=f"original-{i}",
            job_id=JID,
            request_digest=notes._hash([ROOT]),
        )
        for i in range(aliases)
    ]
    return dict(video_notes_job=[job], video_notes_document=[pub], video_notes_binding=bindings)


def test_original_java_hash_including_non_bmp_text_and_nested_table():
    env = envelope()
    doc = env["document"]
    assert notes.document_digest(doc) == DIGEST
    assert notes.document_digest(json.loads(json.dumps(doc, sort_keys=True))) == DIGEST
    doc["sections"][0]["blocks"][0]["rows"][0].reverse()
    assert notes.document_digest(doc) != DIGEST


async def transfer(root, data, url, writing=True, mapping=None):
    engine = create_async_engine("sqlite+aiosqlite://")
    store = Store(url, normalized=True)
    try:
        await store.start()
        async with engine.begin() as conn, store.transaction() as tx:
            await conn.execute(
                text(
                    "CREATE TABLE agent_session (tenant_id,owner_user_id,session_id,"
                    "next_turn_seq,session_epoch,history_version,generation,version,status,expires_at)"
                )
            )
            await conn.execute(text("CREATE TABLE agent_memory_account (tenant_id,owner_user_id)"))
            inventory = await seed(conn, data)
            return await migration.LedgerImport(
                conn, tx, inventory, mapping, root, "isolated-demo", writing
            ).process()
    finally:
        await store.close()
        await engine.dispose()


@pytest.fixture
async def imported(tmp_path):
    env = envelope()
    url = "sqlite+aiosqlite:///" + (tmp_path / "import.db").as_posix()
    data = tables(tmp_path, env)
    report = await transfer(tmp_path, data, url)
    assert report == await transfer(tmp_path, data, url, False)
    assert report["counts"]["notes_documents"] == report["counts"]["notes_jobs"] == 1
    assert report["counts"]["notes_bindings"] == 2
    app = build_app(Settings(database=url, storage_normalized=True))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            base_url="http://local/api/agent/",
            headers={"Authorization": "Bearer demo-alice"},
            transport=httpx.ASGITransport(app=app),
        ) as client,
    ):
        yield app.state.service, client


async def test_imported_notes_replay_without_generating_or_copying_secret_keys(imported, monkeypatch):
    svc, client = imported

    def fail(*args, **kwargs):
        pytest.fail("no processing or paid request allowed")

    monkeypatch.setattr(video(svc), "require_models", fail)
    expected = dict(jobId=JID, status="READY", sourceVersion=SOURCE, durationMs=31000)
    for path in (PATH, f"{PATH}/{JID}"):
        assert (await client.get(path)).json() == expected
    assert (await client.get(DOC)).json() == envelope()["document"]
    for key in ("original-0", "original-1"):
        r = await client.post(PATH, json={"sourceVersion": SOURCE}, headers={"Idempotency-Key": key})
        assert r.status_code == 202 and r.json() == expected
    assert (await client.post(f"{PATH}/{JID}/retry")).status_code == 409
    assert await svc.store.get(OWNER, "notes_job", JID) is None
    assert await svc.store.get(OWNER, "java_notes_key", "original-0") is None
    assert await svc.store.get("video-workers", "notes_active", JID) is None
    assert (await client.get(DOC, headers={"Authorization": "Bearer demo-bob"})).status_code == 403


@pytest.mark.parametrize("field", ["revocationEpoch", "sourceVersion", "durationMs", "revoked", "removed"])
async def test_check_again_after_document_read(imported, monkeypatch, field):
    svc, client = imported
    v = video(svc)
    identity = v.identity
    reads = 0

    async def change(p, vid):
        nonlocal reads
        reads += 1
        value = await identity(p, vid)
        if reads == 2:
            if field == "revoked":
                raise AgentError("FORBIDDEN", 403)
            elif field == "durationMs":
                value["durationMs"] += 1
            elif field == "removed":
                async with svc.store.transaction() as tx:
                    await tx.delete(OWNER, "java_notes_document", JID)
            else:
                value["asset"][field] = 2 if field == "revocationEpoch" else "0" * 64
        return value

    monkeypatch.setattr(v, "identity", change)
    response = await client.get(DOC)
    assert reads == 2 and response.status_code == (403 if field == "revoked" else 409)
    assert "摘要" not in response.text


@pytest.mark.parametrize("change", ["body", "quality", "header", "type"])
async def test_changed_target_refuses_read(imported, change):
    svc, client = imported
    ns = "java_notes_document" if change in {"body", "type"} else "java_notes_job"
    async with svc.store.transaction() as tx:
        value = await tx.get(OWNER, ns, JID)
        if change == "body":
            value["overview"] = "替换正文"
        if change == "type":
            value["sections"][0]["range"]["startMs"] = "0"
        if change == "quality":
            value["quality"]["passed"] = False
        if change == "header":
            value["version"] += 1
        await tx.put(OWNER, ns, JID, value)
    assert (await client.get(DOC)).status_code == 409


@pytest.mark.parametrize(
    "fault",
    [
        "owner",
        "tenant",
        "plan",
        "secret",
        "epoch",
        "range",
        "samples",
        "receipt",
        "reference",
        "review",
        "shape",
        "cross",
        "missing",
        "dispatched",
        "partial",
        "pending",
        "loose",
        "digest",
        "alias",
        "bytes",
        "unknown",
        "swapped",
        "interval",
        "citation",
        "source",
        "policy",
        "quality",
        "version",
    ],
)
async def test_reject_corrupt_archive_atomically(tmp_path, fault):
    env = envelope()
    doc = env["document"]
    unit = doc["coverage"]["units"][0]
    if fault == "secret":
        doc["title"] = "Bearer forbidden-example"
    if fault == "epoch":
        doc["coverage"]["asset"]["revocationEpoch"] = 2
    if fault == "range":
        unit["owned"] = dict(startMs=1, endMs=31000)
    if fault == "samples":
        unit["sampledAtMs"] = [31000]
    if fault == "citation":
        doc["sections"][0]["blocks"][0]["citations"][1]["sourceDigest"] = "a" * 64
    if fault == "interval":
        doc["sections"][0]["blocks"][0]["citations"][0]["range"] = dict(startMs=1, endMs=31000)
    if fault == "shape":
        doc["sections"][0]["blocks"][0]["rows"].append(["a"])
    if fault == "source":
        unit["audio"] = "NO_SPEECH"
    if fault == "review":
        env["quality"]["passed"] = False
    if fault == "swapped":
        env["rootId"] = "another"
    if fault == "quality":
        env["qualityPolicyDigest"] = "0" * 64
    if fault == "policy":
        doc["coverage"]["policyDigest"] = "f" * 64
    data = tables(tmp_path, env)
    job, pub, alias = (data["video_notes_" + k][0] for k in ("job", "document", "binding"))
    if fault == "owner":
        job["request_json"]["userId"] = "bob"
    if fault == "tenant":
        job["tenant_id"] = "tenant"
    if fault == "plan":
        job["plan_digest"] = pub["plan_digest"] = "e" * 64
    if fault == "receipt":
        pub["quality_json"] = dict(pub["quality_json"], majorIssues=["not reviewed"])
    if fault == "reference":
        pub["reference_json"]["objectKey"] = "../fake.json"
    if fault == "cross":
        alias["user_id"] = "other"
    if fault == "missing":
        pub["root_id"] = "missing"
    if fault == "dispatched":
        job["status"] = "RUNNING"
    if fault == "partial":
        job["status"] = "PARTIAL"
    if fault == "pending":
        job["reserved_micros"] = 1
    if fault == "loose":
        data["video_notes_binding"].pop(0)
    if fault == "digest":
        pub["reference_json"]["documentDigest"] = "c" * 64
    if fault == "alias":
        alias["request_digest"] = "e" * 64
    if fault == "bytes":
        pub["reference_json"]["bytes"] += 1
    if fault == "unknown":
        alias["job_id"] = "other"
    if fault == "version":
        job["generation"] += 1
    url = "sqlite+aiosqlite:///" + (tmp_path / "broken.db").as_posix()
    with pytest.raises(AgentError):
        await transfer(tmp_path, data, url)
    target = Store(url, normalized=True)
    await target.start()
    try:
        assert await target.get(OWNER, "java_notes_job", JID) is None
        assert await target.get(OWNER, "java_notes_document", JID) is None
        assert await target.get(*migration.MARKER) is None
    finally:
        await target.close()


async def test_bound_alias_pages_reconcile_and_changed_target_is_not_repaired(tmp_path):
    url = "sqlite+aiosqlite:///" + (tmp_path / "alias.db").as_posix()
    data = tables(tmp_path, envelope(), aliases=133)
    result = await transfer(tmp_path, data, url)
    assert result["counts"]["notes_bindings"] == 133
    assert await transfer(tmp_path, data, url, False) == result
    target = Store(url, normalized=True)
    await target.start()
    try:
        async with target.transaction() as tx:
            await tx.delete(OWNER, "java_notes_key", h.digest("original-132"))
    finally:
        await target.close()
    with pytest.raises(AgentError, match=h.MISMATCH):
        await transfer(tmp_path, data, url, False)
