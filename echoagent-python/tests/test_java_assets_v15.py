"""Synthetic Java feedback and preview records imported through the normalized store."""

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from test_java_migration_v13 import EID, HTML, IDENTITY, LATER, RID, SCOPE, P, fixture_data, history, seed

from echoagent import java_history as h
from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.java_migration import LedgerImport
from echoagent.store import Store
from echoagent.video.bridge import digest

VERSION = digest(["demo-video-short-v1", "1001"])
WORK, JOB = str(uuid4()), str(uuid4())
AS_OF = "2026-01-02T00:00:00Z"
EXPIRY = (datetime.now(UTC) + timedelta(days=1)).isoformat()
COUNTS = dict(comments=1, danmaku=1, authorComments=0, authorDanmaku=0, uniqueAudience=1)
QUERY = dict(videoId=1001, start="2026-01-01T00:00:00", end="2026-01-02T00:00:00")
REQUEST = dict(
    query=QUERY,
    sources=["DANMAKU", "COMMENT"],
    grounding="VIDEO_GROUNDED",
    rulesVersion="feedback-five-buckets-v2",
    videoStartMs=1000,
    videoEndMs=5000,
)
BINDING = dict(
    jobId=JOB,
    request=REQUEST,
    snapshotHash="f" * 64,
    counts=COUNTS,
    model="archive",
    policyHash="abc",
    dataAsOf=AS_OF,
)
VIDEO = dict(kind="video-content-v1", videoId=1001, sourceVersion=VERSION, startMs=1000, endMs=5000)


def sources(root, fault=None):
    objects = []

    def write(value, *, expiry=LATER):
        key = f"fb_{uuid4().hex}.json"
        data = json.dumps(value, ensure_ascii=False).encode()
        (root / key).write_bytes(data)
        objects.append(dict(job_id=JOB, object_key=key, expires_at=expiry))
        return dict(key=key, bytes=len(data), sha256=h.digest(data))

    parts = {}
    for source in ("COMMENT", "DANMAKU"):
        comment = source == "COMMENT"
        unit = dict(
            id=source[0] + ":1",
            source=source,
            originalId="1",
            text=source,
            createdAt="2025-12-31T16:00:00Z",
            authorNickname=" 昵称 ",
            userId="42",
            playbackMs=None if comment else 9000,
            author=False,
            replyContext="上文" if comment else "",
        )
        if fault == "end":
            unit["createdAt"] = "2026-01-01T16:00:00Z"
        if fault == "author":
            unit["author"] = True
        if fault == "original":
            unit["originalId"] = "2"
        if fault == "likes":
            unit["likeCount"] = -1
        if fault == "comment_time":
            unit["playbackMs"] = 0
        if fault == "audience" and comment:
            unit["userId"] = "12"
        counts = {**COUNTS, "comments": int(comment), "danmaku": int(not comment)}
        chunk = write(dict(units=[unit]), expiry="2020-01-01T00:00:00Z" if fault == "expired" else EXPIRY)
        parts[source] = dict(source=source, counts=counts, chunks=[chunk])
    scope = dict(
        video_id="1001",
        start="2026-01-01T00:00",
        end="2026-01-02T00:00",
        timezone="Asia/Shanghai",
        sources=["COMMENT", "DANMAKU"],
        grounding="VIDEO_GROUNDED",
    )
    report = dict(
        schemaVersion="feedback-report-json-v1",
        scope=scope,
        dataAsOf=AS_OF,
        topics=[],
        otherTopics=[],
        method=dict(
            eligible_comments=1,
            eligible_danmaku=1,
            topics=0,
            raw_comments=1,
            interpretation="internal detail",
        ),
        originalSearchPool=[dict(text="stale")],
    )
    if fault == "video":
        scope["video_id"] = "1002"
    if fault == "sources":
        scope["sources"] = ["COMMENT"]
    if fault == "wall":
        scope["start"] = "2026-01-01T00:01"
    if fault == "cutoff":
        report["dataAsOf"] = "2026-01-03T00:00:00Z"
    if fault == "raw":
        report["method"]["raw_comments"] = 99
    snap = dict(
        **IDENTITY,
        version="shared-feedback-snapshot-v1",
        runId=RID,
        dataAsOf=AS_OF,
        request={**REQUEST, "sources": ["COMMENT", "DANMAKU"]},
        counts=COUNTS,
        partitions=parts,
    )
    manifest = write(snap)
    proof = dict(
        memberId="C:1",
        field="clean_text",
        snapshotHash=manifest["sha256"],
        valueHash=h.digest("COMMENT"),
        startCodePoint=0,
        endCodePoint=3,
        originalCodePoints=7,
    )
    quote = dict(id="C:1", source="COMMENT", text="COM", context="上文", excerpt=True, textProvenance=proof)
    if fault == "quote":
        quote["id"] = "C:9"
    if fault == "proof":
        proof["valueHash"] = h.digest("COM")
    if fault == "manifest":
        proof["snapshotHash"] = BINDING["snapshotHash"]
    if fault == "context":
        quote["context"] = "假上文"
    if fault == "offset":
        proof["endCodePoint"] = 4
    if fault == "content":
        quote["text"] = "CAM"
    report["unclassifiedExamples"] = [quote]
    refs = [
        dict(job_id=JOB, step="SNAPSHOT", state="COMPLETE", result_json=manifest),
        dict(job_id=JOB, step="REPORT_JSON", state="COMPLETE", result_json=write(report)),
    ]
    asset = dict(
        **IDENTITY,
        jobId=JOB,
        producerRun=RID,
        request=REQUEST,
        video=VIDEO,
        model="archive",
        policyHash="abc",
        snapshot=dict(
            version="feedback-snapshot-v1", contentHash=BINDING["snapshotHash"], counts=COUNTS, dataAsOf=AS_OF
        ),
    )
    if fault == "binding":
        asset["snapshot"]["contentHash"] = "0" * 64
    if fault == "model":
        asset["model"] = "unexpected"
    if fault == "changed":
        asset["video"] = {**VIDEO, "sourceVersion": "other"}
    if fault == "version":
        asset["video"] = {**VIDEO, "sourceVersion": ""}
    if fault == "job":
        asset["producerRun"] = str(uuid4())
    if fault == "missing":
        objects.pop()
    job = dict(job_id=JOB, run_id=RID, phase="READY", asset_json=write(asset))
    return job, refs, objects, write


@pytest.mark.parametrize(
    "fault",
    [
        "end",
        "author",
        "quote",
        "proof",
        "manifest",
        "context",
        "offset",
        "content",
        "original",
        "likes",
        "comment_time",
        "audience",
        "expired",
        "video",
        "sources",
        "wall",
        "cutoff",
        "raw",
        "binding",
        "model",
        "changed",
        "version",
        "job",
        "missing",
    ],
)
def test_refuse_unbound_history(tmp_path, fault):
    job, refs, objects, _ = sources(tmp_path, fault)
    registry = {r["object_key"]: r["expires_at"] for r in objects}
    archive = dict(expiresAt=LATER)
    grants = {"1001": dict(readable=False, videoEvidence=dict(videoId="1001", sourceVersion=VERSION))}
    with pytest.raises(AgentError):
        h.bind_feedback(SCOPE, job, BINDING, registry, tmp_path, archive, grants)
        h.report_json(SCOPE, job, refs, registry, tmp_path, BINDING, archive)


def test_embedded_reply_requires_matching_normalized_text_and_parent():
    unit = dict(author=False, text="快  了Ａ", replyContext='[{"id":"1"}]', source="COMMENT", likeCount=3)
    reply = dict(text="快 了A", parentId="C:1", likes=3)
    h._check_quote(unit, reply, True, "")
    for change in [dict(parentId="C:2"), dict(text="快了A"), dict(likes=99)]:
        with pytest.raises(AgentError):
            h._check_quote(unit, {**reply, **change}, True, "")


@pytest.mark.parametrize("count", [0, 1, 2])
def test_legacy_report_requires_unambiguous_final_evidence(tmp_path, count):
    run, _, _, facts, assets = history(tmp_path)
    assets[-1]["source_evidence_id"] = None
    run["snapshot_json"]["answer"]["evidenceIds"] = [EID, "ev_other"][:count]
    if count == 1:
        assert h.artifacts(run, assets, facts, tmp_path)[-1]["evidenceId"] == EID
    else:
        with pytest.raises(AgentError):
            h.artifacts(run, assets, facts, tmp_path)


@pytest.mark.parametrize("target", [EID, "ev_checkpoint", "ev_missing"])
def test_checkpoint_resolves_only_same_run_analysis(tmp_path, target):
    run, _, _, facts, _ = history(tmp_path)
    facts[0]["facts_json"] = dict(query=QUERY)
    point = dict(kind="audience-report-checkpoint-v1", evidenceId=target, classification=dict(offset=3))
    facts.insert(0, dict(**SCOPE, evidence_id="ev_checkpoint", raw_artifact_id="raw", facts_json=point))
    if target == EID:
        assert h.evidence(run, facts, h.access(run), P)["ev_checkpoint"]["reportCheckpoint"] == point
    else:
        with pytest.raises(AgentError):
            h.evidence(run, facts, h.access(run), P)


def draft_seed(tmp_path, fault=None):
    data = fixture_data(tmp_path)
    answer = data["run"][0]["snapshot_json"]["answer"]
    answer["evidenceIds"].append("ev_video")
    draft = data["creator_draft"][0]["payload"]
    topic = WORK + ":T1"
    draft.update(
        kind="DANMAKU",
        items=[dict(id="1", text="示例", playbackMs=1000)],
        basis=dict(videoEvidenceId="ev_video", feedbackEvidenceId=EID, itemTopics={"1": topic}),
    )
    if fault == "earlier":
        draft["items"][0]["playbackMs"] = 999
    if fault == "later":
        draft["items"][0]["playbackMs"] = 5000
    if fault == "missing_item":
        draft["basis"]["itemTopics"] = {}
    if fault == "wrong_topic":
        draft["basis"]["itemTopics"]["1"] = WORK + ":T2"
    if fault == "answer":
        answer["evidenceIds"].pop()
    for i, facts in enumerate((BINDING, VIDEO)):
        if i:
            data["evidence"].append(
                {**data["evidence"][0], "evidence_id": "ev_video", "raw_artifact_id": "ar_video"}
            )
            data["artifact"].append(
                {**data["artifact"][0], "artifact_id": "ar_video", "object_key": "ar_video.json"}
            )
        raw = json.dumps(facts).encode()
        asset = data["artifact"][-1 if i else 0]
        (tmp_path / asset["object_key"]).write_bytes(raw)
        asset.update(size_bytes=len(raw), content_sha256=h.digest(raw))
        data["evidence"][i].update(facts_json=facts, content_sha256=h.digest(raw))
    job, refs, objects, write = sources(tmp_path)
    node = dict(workId=WORK, kind="CLASSIFY", topics=[dict(id=topic)])
    if fault == "work":
        node["workId"] = str(uuid4())
    data["feedback_work"] = [
        dict(job_id=JOB, work_id=WORK, kind="CLASSIFY", state="COMPLETE", result_json=write(node))
    ]
    data["feedback_preparation"] = refs
    data["feedback_object"] = objects
    return data, job


async def load_archive(tmp_path, fault=None):
    data, job = draft_seed(tmp_path, fault)
    engine = create_async_engine("sqlite+aiosqlite://")
    url = "sqlite+aiosqlite:///" + (tmp_path / "target.db").as_posix()
    store = Store(url, normalized=True)
    try:
        await store.start()
        async with engine.begin() as db:
            stats = await seed(db, data)
            await db.execute(text("ALTER TABLE agent_feedback_job ADD COLUMN asset_json"))
            await db.execute(
                text(
                    "INSERT INTO agent_feedback_job VALUES (:job_id,:run_id,'demo','alice','READY',1,20,2,1,:asset_json)"
                ),
                {**job, "asset_json": json.dumps(job["asset_json"])},
            )
            stats["tables"]["agent_feedback_job"] = 1
            for write in (True, False):
                async with store.transaction() as tx:
                    await LedgerImport(db, tx, stats, None, tmp_path, "isolated-demo", write).process()
    finally:
        await store.close()
        await engine.dispose()
    return url


@pytest.mark.parametrize("fault", ["earlier", "later", "missing_item", "wrong_topic", "answer", "work"])
async def test_reject_invalid_preview(tmp_path, fault):
    with pytest.raises(AgentError):
        await load_archive(tmp_path, fault)


async def test_import_verify_and_read_authorized_creator_assets(tmp_path):
    app = build_app(Settings(database=await load_archive(tmp_path), storage_normalized=True))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            base_url="http://local/api/agent/",
            headers={"Authorization": "Bearer demo-alice"},
            transport=httpx.ASGITransport(app=app),
        ) as client,
    ):
        svc = app.state.service
        row = await svc.store.get(P.owner, "runs", RID)
        assert row["meta"]["javaExpiresAt"] == EXPIRY
        assert row["meta"]["videoEvidence"]["sourceVersion"] == VERSION
        report = f"runs/{RID}/reports/{HTML}"
        draft = f"runs/{RID}/creator-draft"
        for path in [draft, report, report + "/json"]:
            assert (await client.get(path, headers={"Authorization": "Bearer demo-bob"})).status_code == 404
            response = await client.get(path)
            assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
        body = response.json()
        assert body["method"] == dict(eligible_comments=1, eligible_danmaku=1, topics=0)
        comments, danmaku = body["originalSearchPool"]
        assert comments["text"] == "COMMENT" and comments["reply"] and comments["authorNickname"] == "昵称"
        assert (
            danmaku["text"] == "DANMAKU" and danmaku["playbackMs"] == 9000 and not danmaku["authorNickname"]
        )
        assert all("userId" not in unit for unit in [comments, danmaku])
        items = (await client.get(draft)).json()["items"]
        assert (await client.post(draft + "/confirm", json={"items": items})).status_code == 409
        async with svc.store.transaction() as tx:
            row = await tx.get(P.owner, "runs", RID)
            row["javaHistory"]["draft"]["items"][0]["text"] = "changed"
            await tx.put(P.owner, "runs", RID, row)
        assert (await client.get(draft)).status_code == 409
