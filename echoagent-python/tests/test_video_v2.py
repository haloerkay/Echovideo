"""Offline parity checks. No generated audio, provider credentials or website traffic."""

import asyncio
import json
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.service import Service
from echoagent.video import admit_transcript, prepare_transcript, start_workers, stop_workers
from echoagent.video.bailian import parse
from echoagent.video.bridge import now, video, window
from echoagent.video.index import index
from echoagent.video.notes import NotesWorker, find
from echoagent.video.production import ACTIVE, WORK
from echoagent.video.synthesis import draft, quality, synthesize
from echoagent.video.transcripts import Query, read


@pytest.fixture
async def env(monkeypatch):
    for key in ("TRANSCRIPT_WORKER", "TRANSCRIPT_QUERY", "NOTES"):
        monkeypatch.setenv("ECHO_VIDEO_" + key, "1")
    svc = Service(Settings())
    await svc.start()
    try:
        await start_workers(svc)
        yield svc, video(svc), await svc.bridge.principal("demo")
    finally:
        await stop_workers(svc)
        await svc.close()


async def until(store, key, status):
    async with asyncio.timeout(5):
        while True:
            doc = await store.get(*key)
            if doc and doc["status"] == status:
                return doc
            await asyncio.sleep(0.01)


async def args(v, p):
    current = await v.identity(p, "2001")
    return {
        "request_id": uuid4(),
        "source_version": current["asset"]["sourceVersion"],
        "start": 0,
        "end": 30000,
        "anchor": 30000,
    }


async def test_explicit_admission_deduplicates_watched_units(env, monkeypatch):
    svc, v, p = env
    request = await args(v, p)
    query = Query(sourceVersion=request["source_version"], mode="CURRENT", anchorMs=30000)
    assert (await read(v, p, "2001", query))["status"] == "NOT_READY"
    assert not await svc.store.scan(*WORK)
    entered, release = asyncio.Event(), asyncio.Event()
    original = v.processing_media
    attempts = []

    async def hold(*a):
        attempts.append(a)
        entered.set()
        await release.wait()
        return await original(*a)

    monkeypatch.setattr(v, "processing_media", hold)
    job = await admit_transcript(svc, p, "2001", **request)
    await asyncio.wait_for(entered.wait(), 2)
    assert (await read(v, p, "2001", query))["status"] == "NOT_READY"
    second = await svc.bridge.principal("other")
    assert job == await admit_transcript(svc, second, "2001", **{**request, "request_id": uuid4()})
    with pytest.raises(AgentError, match="IDEMPOTENCY_CONFLICT"):
        await admit_transcript(svc, second, "2001", **request)
    release.set()
    final = await until(svc.store, (*WORK, job), "SUCCEEDED")
    assert final["attempts"] == 1 and len(attempts) == 1 and not await svc.store.scan(*ACTIVE)
    assert (await read(v, second, "2001", query))["status"] == "READY"


async def test_recover_after_staging_both_pipelines(tmp_path, monkeypatch):
    monkeypatch.setenv("ECHO_VIDEO_NOTES", "1")
    monkeypatch.setenv("ECHO_VIDEO_TRANSCRIPT_WORKER", "1")
    db = Settings(database="sqlite+aiosqlite:///" + str(tmp_path / "video.db"))
    svc = Service(db)
    await svc.start()
    try:
        await stop_workers(svc)
        v = video(svc)
        p = await svc.bridge.principal("demo")
        identity = await v.identity(p, "1001")
        old = (now() - timedelta(seconds=5)).isoformat()
        job = await find(v, p, identity, None, True, "resume")
        request = await args(v, p)

        async def interrupt(grant, phase):
            if phase == "COMMIT":
                raise AgentError("BUSINESS_UNAVAILABLE", 503)

        monkeypatch.setattr(v, "checkpoint", interrupt)
        worker = NotesWorker(v, p.owner, job)
        await worker.run()
        body = await svc.store.get(*worker.key)
        assert body["calls"]["audio:u-0"]["state"] == "RESULT_STAGED"
        await svc.store.put(*worker.key, {**body, "leaseUntil": old})
        with pytest.raises(AgentError, match="BUSINESS_UNAVAILABLE"):
            await prepare_transcript(svc, p, "2001", **request)
        key = (*WORK, str(request["request_id"]))
        row = await svc.store.get(*key)
        assert row["status"] == "RETRY_WAIT" and row["staged"]
        await svc.store.put(*key, {**row, "leaseUntil": old})
    finally:
        await svc.close()

    same = Service(db)
    v = video(same)
    media = v.processing_media
    fetched = []

    async def record(grant, duration, a, b, audio):
        fetched.append((grant["asset"]["videoId"], a, audio))
        return await media(grant, duration, a, b, audio)

    monkeypatch.setattr(v, "processing_media", record)
    await same.start()
    try:
        transcribed = await until(same.store, key, "SUCCEEDED")
        published = await until(same.store, worker.key, "READY")
        assert published["reserved"] == 0 and published["calls"]["audio:u-0"]["attempts"] == 1
        await NotesWorker(v, p.owner, published).run()
        assert await same.store.get(*worker.key) == published
        assert ("1001", 0, True) not in fetched and ("2001", 0, True) not in fetched
        assert transcribed["attempts"] == transcribed["fence"] == 2
    finally:
        await stop_workers(same)
        await same.close()


@pytest.mark.parametrize("phase", ["CLAIM", "DISPATCH", "COMMIT"])
async def test_revocation_never_publishes(env, monkeypatch, phase):
    svc, v, p = env
    request = await args(v, p)
    checkpoints = []

    async def revoke(grant, current):
        checkpoints.append(current)
        if current == phase:
            raise AgentError("FORBIDDEN", 403)

    monkeypatch.setattr(v, "checkpoint", revoke)
    job = await admit_transcript(svc, p, "2001", **request)
    final = await until(svc.store, (*WORK, job), "REVOKED")
    assert not final["staged"] and checkpoints[-1] == phase
    query = Query(sourceVersion=request["source_version"], mode="CURRENT", anchorMs=30000)
    assert (await read(v, p, "2001", query))["status"] == "NOT_READY"
    notes = await find(v, p, await v.identity(p, "1001"), None, True, "revoked")
    worker = NotesWorker(v, p.owner, notes)
    await worker.run()
    assert (await svc.store.get(*worker.key))["status"] == "REVOKED"
    assert await svc.store.get(p.owner, "notes_document", notes["id"]) is None


async def test_lost_transcript_fence_blocks_dispatch(env, monkeypatch):
    svc, v, p = env
    request = await args(v, p)
    key = (*WORK, str(request["request_id"]))

    async def displace(grant, stage):
        if stage == "DISPATCH":
            row = await svc.store.get(*key)
            await svc.store.put(*key, {**row, "fence": 99})

    monkeypatch.setattr(v, "checkpoint", displace)
    with pytest.raises(AgentError, match="STORAGE_FENCED"):
        await prepare_transcript(svc, p, "2001", **request)
    assert (await svc.store.get(*key))["fence"] == 99


async def test_index_cancellation_stops_unshared_model_call(env, monkeypatch):
    svc, v, p = env
    started, stopped = asyncio.Event(), asyncio.Event()

    async def long_running(*a):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    monkeypatch.setattr(v, "sample", long_running)
    await index(svc, p, "1001", "POST")
    await asyncio.wait_for(started.wait(), 2)
    assert (await index(svc, p, "1001", "DELETE"))["status"] == "CANCELLED"
    await asyncio.wait_for(stopped.wait(), 2)
    assert not await svc.store.scan(p.owner, "video_cache")


def materials():
    units = [
        {
            "id": f"u-{s}",
            "dependency": window(s, s + 1000),
            "audioDigest": "a" * 64,
            "visualDigest": "b" * 64,
            "audio": "TRANSCRIBED",
            "visual": "SAMPLED",
        }
        for s in (0, 1000)
    ]
    first = {
        "kind": "LIST",
        "text": "",
        "items": ["要点"],
        "rows": [],
        "citations": [{"unitId": "u-0", "modality": "AUDIO", "range": window(2, 3), "sourceDigest": "bad"}],
    }
    last = {
        "kind": "TABLE",
        "text": "",
        "items": [],
        "rows": [["一", "二"], ["三", "四"]],
        "citations": [{"unitId": "u-1000", "modality": "VISUAL"}],
    }
    return {"units": units, "durationMs": 2000}, {
        "title": "全片",
        "overview": "两段",
        "keyPoints": ["事情"],
        "conclusions": ["结果"],
        "sections": [{"title": "重点", "uncertainties": [], "blocks": [first, last]}],
    }


def test_structured_draft_owns_its_sources():
    coverage, data = materials()
    result = draft(data, coverage)
    section = result["sections"][0]
    assert section["range"] == window(0, 2000)
    citation = section["blocks"][0]["citations"][0]
    assert citation["range"] == window(0, 1000) and citation["sourceDigest"] == "a" * 64
    for kind in ["PARAGRAPH", "CODE", "MATH"]:
        altered = deepcopy(data)
        altered["sections"][0]["blocks"][0].update(kind=kind, text="正文", items=[])
        assert draft(altered, coverage)["sections"][0]["blocks"][0]["kind"] == kind
    blocks = data["sections"][0]["blocks"]
    blocks[1]["rows"][1].pop()
    with pytest.raises(AgentError, match="NOTES_INVALID_DRAFT"):
        draft(data, coverage)
    blocks.pop()
    with pytest.raises(AgentError, match="NOTES_CONTENT_OMITTED"):
        draft(data, coverage)


@pytest.mark.parametrize("passed", [True, False])
async def test_repair_and_arbitration_are_bound_to_same_document(passed):
    coverage, data = materials()
    issues = {"passed": True, "majorIssues": [{"error": "需核对结尾", "unit": "u-1000"}]}
    assert json.loads(quality(issues)[0])["unit"] == "u-1000"
    stages, inputs = [], []
    responses = iter(
        [
            data,
            issues,
            {**data, "title": "修订稿"},
            issues,
            {"passed": True, "majorIssues": []} if passed else issues,
        ]
    )

    async def call(stage, prepare, invoke):
        stages.append(stage)
        return await invoke(None)

    async def complete(instruction, payload):
        inputs.append(json.loads(payload))
        return json.dumps(next(responses))

    worker = SimpleNamespace(call=call, model=SimpleNamespace(complete=complete))
    result = await synthesize(worker, {"coverage": coverage}, [{"unitId": "u-0"}, {"unitId": "u-1000"}])
    assert result["passed"] is passed
    assert stages == ["summary", "review", "repair", "recheck", "arbitrate"]
    assert inputs[3]["document"] == inputs[4]["document"] == result["document"]
    assert inputs[3]["document"]["title"] == "修订稿"
    assert inputs[4]["priorReviewIssues"] == quality(issues)


def test_bailian_retains_sentence_and_checks_word_timing():
    sentence = {
        "sentence_end": True,
        "text": "一二",
        "begin_time": 5,
        "end_time": 18,
        "words": [
            {"text": "一", "begin_time": 5, "end_time": 11},
            {"text": "二", "begin_time": 11, "end_time": 18},
        ],
    }
    response = {"output": {"output": {"sentence": sentence}}}
    assert parse(response, 200, 300)["segments"] == [{"text": "一二", **window(205, 218)}]
    sentence["words"][1]["begin_time"] = 6
    with pytest.raises(AgentError, match="INVALID_TRANSCRIPT_TIMING"):
        parse(response, 200, 300)
    sentence["text"] = ""
    assert parse(response, 200, 300)["state"] == "NO_TRANSCRIPT"
    sentence["sentence_end"] = False
    with pytest.raises(AgentError, match="INVALID_TRANSCRIPT_TIMING"):
        parse(response, 200, 300)


async def test_parallel_understanding_joins_both_and_separates_cache(env, monkeypatch):
    from echoagent.video import analyze
    from echoagent.video.analysis import timed

    svc, v, p = env
    sequential = await analyze(svc, p, "1001")
    v.parallel = True
    waiting, cancelled = asyncio.Event(), asyncio.Event()

    async def fail(*args, **kwargs):
        assert not kwargs.get("transcript")
        await waiting.wait()
        raise AgentError("INVALID_VIDEO_ANALYSIS")

    async def never(*a):
        waiting.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    monkeypatch.setattr("echoagent.video.analysis.visual", fail)
    monkeypatch.setattr("echoagent.video.analysis.transcribe", never)
    with pytest.raises(AgentError, match="INVALID_VIDEO_ANALYSIS"):
        await asyncio.wait_for(analyze(svc, p, "1001"), 2)
    assert cancelled.is_set()
    assert len(await svc.store.scan(p.owner, "video_cache")) == 1

    async def speech(*a):
        return timed({"text": "speech"}, 0, 75000)

    async def vision(*a, **kwargs):
        assert not kwargs.get("transcript")
        return {"summary": "visual", "moments": [], "sampledAtMs": [300]}

    monkeypatch.setattr("echoagent.video.analysis.visual", vision)
    monkeypatch.setattr("echoagent.video.analysis.transcribe", speech)
    parallel = await analyze(svc, p, "1001")
    assert parallel["transcript"] == "speech" and parallel["summary"] == "visual"
    v.parallel = False
    assert await analyze(svc, p, "1001") == sequential


async def test_http_read_contract_and_unavailable_receipt(env):
    import httpx

    from echoagent.app import build_app
    from echoagent.video.transcripts import namespace

    svc, v, p = env
    app = build_app()
    app.state.service = svc
    path = "/api/agent/videos/2001/transcript"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": "Bearer demo"},
    ) as client:
        response = await client.get(path + "/identity")
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        identity = response.json()
        context = {"mode": "CURRENT", "anchorMs": 30000, "sourceVersion": identity["asset"]["sourceVersion"]}
        missing = await client.post(path + "/citation", json={"context": context})
        assert missing.status_code == 404 and missing.json()["code"] == "CONTENT_CITATION_NOT_FOUND"
        assert (await client.post(path + "/query", json={**context, "startMs": 1})).status_code == 400
        async with v.queries, v.queries, v.queries, v.queries:
            assert (await client.get(path + "/identity")).status_code == 429
        job = await prepare_transcript(svc, p, "2001", **await args(v, p))
        bundle = (await client.post(path + "/query", json=context)).json()
        item = bundle["excerpts"][0]
        await svc.store.put(*namespace(v, identity), job, {"body": {}})
        corrupt = await client.post(
            path + "/citation", json={"context": context, "citationId": item["citationId"]}
        )
        assert corrupt.status_code == 503 and corrupt.json()["code"] == "CONTENT_RESULT_UNAVAILABLE"
        incomplete = (await client.post(path + "/query", json=context)).json()
        assert incomplete["status"] == "NOT_READY" and incomplete["limitations"] == ["RESULT_UNAVAILABLE"]


async def test_stale_or_expired_jobs_are_not_dispatched(env, monkeypatch):
    from echoagent.video.production import poll_transcripts

    svc, v, p = env
    await stop_workers(svc)
    request = await args(v, p)
    job = await admit_transcript(svc, p, "2001", **request)
    stage = v.stage
    v.stage = "new"
    await poll_transcripts(v)
    row = await svc.store.get(*WORK, job)
    assert row["status"] == "QUEUED"
    v.stage = stage
    await svc.store.put(*WORK, job, {**row, "deadline": (now() - timedelta(seconds=1)).isoformat()})
    await poll_transcripts(v)
    final = await svc.store.get(*WORK, job)
    assert final["status"] == "EXPIRED" and final["attempts"] == 0
    assert await prepare_transcript(svc, p, "2001", **request) == job
    renewed = await svc.store.get(*WORK, job)
    assert renewed["grant"]["id"] != row["grant"]["id"]
    assert renewed["attempts"] == 1 and renewed["status"] == "SUCCEEDED"


async def test_no_automatic_transcript_redispatch_after_worker_crash(env, monkeypatch):
    from echoagent.video import production

    svc, v, p = env
    await stop_workers(svc)
    request = await args(v, p)
    job = await admit_transcript(svc, p, "2001", **request)
    key = (*WORK, job)
    invoked = []

    async def lost(*args):
        invoked.append(1)
        assert (await svc.store.get(*key))["dispatched"]
        raise asyncio.CancelledError()

    monkeypatch.setattr(production, "processing_transcript", lost)
    with pytest.raises(asyncio.CancelledError):
        await production.process(v, job, await svc.store.get(*key))
    interrupted = await svc.store.get(*key)
    await svc.store.put(*key, {**interrupted, "leaseUntil": (now() - timedelta(seconds=1)).isoformat()})
    await production.poll_transcripts(v)
    assert (await svc.store.get(*key))["status"] == "UNKNOWN"
    assert not await svc.store.scan(*ACTIVE)
    with pytest.raises(AgentError, match="OPERATION_RESULT_UNKNOWN"):
        await prepare_transcript(svc, p, "2001", **request)
    assert invoked == [1]
