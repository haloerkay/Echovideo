"""Mixed Java notes publications and local, evidence-only silence receipts."""

import base64
import io
import json
import wave
from datetime import timedelta
from unittest.mock import AsyncMock

import httpx
import pytest
import test_java_notes_v15 as legacy
from test_video_notes_depth_v12 import document, fresh
from test_video_notes_depth_v12 import env as env

from echoagent import java_notes
from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.video import notes, notes_audio
from echoagent.video.analysis import timed
from echoagent.video.bridge import digest, now, window


def mixed():
    envelope = legacy.envelope()
    doc = envelope["document"]
    coverage = doc["coverage"]
    request = dict(
        asset=coverage["asset"],
        durationMs=31000,
        policy=dict(analysisVersion="analysis", segmentMs=15000, overlapMs=5000),
    )
    envelope["planDigest"] = java_notes._plan(request)
    coverage["units"] = []
    doc["sections"] = []
    for n, (start, end, audio) in enumerate(
        ((0, 15000, "NO_AUDIO_TRACK"), (15000, 30000, "TRANSCRIBED"), (30000, 31000, "NO_SPEECH")), 1
    ):
        span = window(max(0, start - 5000), min(31000, end + 5000))
        unit = dict(
            id=f"clip:{start}:{end}",
            asset=coverage["asset"],
            owned=window(start, end),
            dependency=span,
            audio=audio,
            visual="NO_VISUAL_TRACK" if n == 2 else "SAMPLED",
            audioDigest=digest(["audio", n]),
            visualDigest=digest(["visual", n]),
            sampledAtMs=[] if n == 2 else [start, end - 1],
        )
        coverage["units"].append(unit)
        modality = "AUDIO" if n == 2 else "VISUAL"
        ref = dict(
            unitId=unit["id"], modality=modality, range=span, sourceDigest=unit[modality.lower() + "Digest"]
        )
        block = dict(kind="PARAGRAPH", text=modality, items=[], rows=[], citations=[ref])
        doc["sections"].append(
            dict(id=f"section-{n}", title=f"节{n}", range=span, blocks=[block], uncertainties=[])
        )
    return request, envelope


async def test_mixed_legacy_publication_migrates_reconciles_and_reads_as_original(tmp_path, monkeypatch):
    request, envelope = mixed()
    # Original Java 21 NotesDocument.requirePublishable() and contentDigest().
    assert java_notes.document_digest(envelope["document"]) == (
        "354a5dbf8935fe9d86ff760cde67b91d93b06a4d92744d0d1af1dc28eb3991a9"
    )
    root = java_notes._hash(
        (
            "demo",
            "alice",
            "1001",
            legacy.SOURCE,
            "public",
            1,
            31000,
            "zh",
            "1",
            "analysis",
            "generation",
            15000,
            5000,
            100000,
        )
    )
    monkeypatch.setattr(legacy, "ROOT", root)
    monkeypatch.setattr(legacy, "PLAN", envelope["planDigest"])
    data = legacy.tables(tmp_path, envelope)
    data["video_notes_job"][0]["request_json"]["policy"].update(request["policy"])
    url = "sqlite+aiosqlite:///" + (tmp_path / "notes.db").as_posix()
    report = await legacy.transfer(tmp_path, data, url)
    assert report == await legacy.transfer(tmp_path, data, url, False)
    app = build_app(Settings(database=url, storage_normalized=True))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            base_url="http://local/api/agent/", transport=httpx.ASGITransport(app=app)
        ) as client,
    ):
        response = await client.get(legacy.DOC, headers={"Authorization": "Bearer demo-alice"})
        assert response.json() == envelope["document"]
        assert (await client.get(legacy.DOC, headers={"Authorization": "Bearer demo-bob"})).status_code == 403


@pytest.mark.parametrize(
    "problem",
    [
        "absent-audio",
        "silent",
        "absent-visual",
        "nothing",
        "unexpected-sample",
        "overlap-only",
        "unsorted",
        "duplicate",
        "gap",
        "wrong-dependency",
        "unit",
        "digest",
        "skipped",
        "order",
        "failed",
    ],
)
def test_reject_unsupported_units_and_invented_legacy_references(problem):
    req, envelope = mixed()
    doc = envelope["document"]
    units = doc["coverage"]["units"]
    sections = doc["sections"]
    refs = [section["blocks"][0]["citations"][0] for section in sections]
    if problem in ("absent-audio", "silent", "absent-visual"):
        n = {"absent-audio": 0, "silent": 2, "absent-visual": 1}[problem]
        mode = "VISUAL" if n == 1 else "AUDIO"
        refs[n].update(modality=mode, sourceDigest=units[n][mode.lower() + "Digest"])
    elif problem == "nothing":
        units[1]["audio"] = "NO_SPEECH"
    elif problem == "unexpected-sample":
        units[1]["sampledAtMs"] = [15000]
    elif problem == "overlap-only":
        units[2]["sampledAtMs"] = [29999]
    elif problem == "unsorted":
        units[0]["sampledAtMs"].reverse()
    elif problem == "duplicate":
        units[0]["sampledAtMs"] = [1, 1]
    elif problem == "gap":
        units[1]["owned"]["startMs"] += 1
    elif problem == "wrong-dependency":
        units[1]["dependency"]["startMs"] += 1
    elif problem == "unit":
        refs[2]["unitId"] = units[0]["id"]
    elif problem == "digest":
        refs[2]["sourceDigest"] = refs[0]["sourceDigest"]
    elif problem == "skipped":
        sections.pop()
    elif problem == "order":
        sections.reverse()
    else:
        units[0]["audio"] = "FAILED"
    with pytest.raises(AgentError) as err:
        java_notes._coverage(req, doc)
    assert err.value.status == 409


def sound(count, offset=None, rate=16000):
    raw = io.BytesIO()
    pcm = bytearray(count * 2)
    if offset is not None:
        pcm[2 * offset] = 1
    with wave.open(raw, "wb") as f:
        f.setparams((1, 2, rate, count, "NONE", ""))
        f.writeframes(pcm)
    return raw.getvalue()


def media(identity, start, end, raw):
    asset = identity["asset"]
    return dict(
        source=dict(
            videoId=int(asset["videoId"]),
            sourceVersion=asset["sourceVersion"],
            durationMs=identity["durationMs"],
        ),
        startMs=start,
        endMs=end,
        frames=[],
        audioBase64=base64.b64encode(raw).decode(),
    )


@pytest.mark.parametrize("sample,silent", [(None, True), (15, True), (16, False), (47, False), (48, True)])
def test_silence_is_exact_and_half_open(sample, silent):
    identity = dict(asset=dict(videoId="1", sourceVersion="a" * 64), durationMs=4)
    unit = dict(id="u-1", owned=window(1, 3), dependency=window(0, 4))
    result = notes_audio.silence(identity, unit, media(identity, 0, 4, sound(64, sample)))
    assert bool(result) == silent
    if result:
        assert result["sampleCount"] == 32 and result["state"] == "NO_SPEECH"


@pytest.mark.parametrize(
    "invalid",
    [
        "empty",
        "short",
        "long",
        "rate",
        "depth",
        "alignment",
        "byte-rate",
        "truncated",
        "extra",
        "second-data",
        "odd",
        "version",
        "range",
    ],
)
def test_missing_partial_or_ambiguous_media_never_proves_silence(invalid):
    identity = dict(asset=dict(videoId="1", sourceVersion="a" * 64), durationMs=4)
    unit = next(notes.plan(4))
    raw = sound(64)
    if invalid == "empty":
        raw = b""
    elif invalid == "short":
        raw = sound(63)
    elif invalid == "long":
        raw = sound(65)
    elif invalid == "rate":
        raw = sound(64, rate=8000)
    elif invalid in ("depth", "alignment", "byte-rate"):
        offset = {"depth": 34, "alignment": 32, "byte-rate": 28}[invalid]
        raw = raw[:offset] + b"\x0f" + raw[offset + 1 :]
    elif invalid == "truncated":
        raw = raw[:-1]
    elif invalid in ("extra", "second-data", "odd"):
        if invalid == "odd":
            raw = raw[:40] + (129).to_bytes(4, "little") + raw[44:] + b"\x00\x00"
        else:
            raw += b"data\x00\x00\x00\x00" if invalid == "second-data" else b"?"
        raw = raw[:4] + (len(raw) - 8).to_bytes(4, "little") + raw[8:]
    payload = media(identity, 0, 4, raw)
    if invalid == "version":
        payload["source"]["sourceVersion"] = "b" * 64
    if invalid == "range":
        payload["endMs"] = 3
    with pytest.raises(AgentError) as err:
        notes_audio.silence(identity, unit, payload)
    if invalid == "version":
        assert err.value.status == 409


async def setup_worker(env, monkeypatch, case="silent"):
    svc, v, p = env
    job = await fresh(env)
    identity = job["identity"]
    grant = await v.grant(identity, context=job["context"])
    first = "audio:u-0"
    if case == "legacy":
        job.pop("localAudioPolicy")
    if case == "retry":
        job["calls"][first] = dict(state="UNKNOWN_CHARGED", attempts=1)
        job["used"] = notes.RESERVATION
    await svc.store.put(p.owner, "notes_job", job["id"], job)
    monkeypatch.setattr(v, "demo", False)
    monkeypatch.setattr(v, "identity", AsyncMock(return_value=identity))
    monkeypatch.setattr(v, "require_owner", AsyncMock())
    monkeypatch.setattr(v, "grant", AsyncMock(return_value=grant))

    async def service(path, body):
        if path == "/content-processing/check":
            if case == "revoked" and body["checkpoint"] == "COMMIT":
                raise AgentError("FORBIDDEN", 403)
            return {}
        assert path == "/content-processing/media"
        start, end = body["startMs"], body["endMs"]
        if body["audioOnly"]:
            if case == "missing":
                raise AgentError("CONTENT_AUDIO_UNAVAILABLE", 422)
            audible = case == "blank" or (case == "mixed" and start == 0)
            return media(identity, start, end, sound((end - start) * 16, 0 if audible else None))
        return {
            **media(identity, start, end, b""),
            "frames": [dict(atMs=(start + end) // 2, jpegBase64="/9g=")],
        }

    async def speech(_, payload):
        assert case in ("mixed", "blank", "legacy")
        return timed({"text": "对白"} if case == "mixed" else {}, payload["startMs"], payload["endMs"])

    async def vision(_, payload):
        return dict(sampledAtMs=[payload["frames"][0]["atMs"]], moments=[], summary="可见帧")

    async def complete(instruction, payload):
        assert "NO_SPEECH" in instruction
        data = json.loads(payload)
        if "document" in data:
            return json.dumps(dict(passed=True, majorIssues=[]))
        sections = []
        for unit in data["coverage"]["units"]:
            mode = "AUDIO" if unit["audio"] == "TRANSCRIBED" or case == "forged" else "VISUAL"
            block = dict(
                kind="PARAGRAPH",
                text="片段",
                items=[],
                rows=[],
                citations=[dict(unitId=unit["id"], modality=mode)],
            )
            sections.append(dict(title="采样", blocks=[block], uncertainties=[]))
        return json.dumps(
            dict(title="笔记", overview="概览", sections=sections, keyPoints=[], conclusions=[])
        )

    monkeypatch.setattr(v, "service", AsyncMock(side_effect=service))
    monkeypatch.setattr(notes, "processing_transcript", AsyncMock(side_effect=speech))
    monkeypatch.setattr(notes, "visual", AsyncMock(side_effect=vision))
    worker = notes.NotesWorker(v, p.owner, job)
    worker.model = AsyncMock()
    worker.model.complete.side_effect = complete
    return worker


@pytest.mark.parametrize("env", [dict(objects=False), dict(normalized=True, leases=True)], indirect=True)
@pytest.mark.parametrize("case", ["silent", "mixed", "retry"])
async def test_zero_pcm_skips_asr_and_persists_a_bound_receipt(env, monkeypatch, case):
    worker = await setup_worker(env, monkeypatch, case)
    await worker.run()
    job = await worker.store.get(*worker.key)
    assert job["status"] == "READY"
    doc = await document(env, job)
    units = doc["coverage"]["units"]
    assert len(units) > 1
    assert notes.processing_transcript.await_count == int(case == "mixed")
    assert (
        job["reserved"] == 0 and job["used"] == (len(units) + 2 + int(case != "silent")) * notes.RESERVATION
    )
    for i, (unit, section) in enumerate(zip(units, doc["sections"], strict=True)):
        spoken = case == "mixed" and i == 0
        entry = job["calls"]["audio:" + unit["id"]]
        assert entry["attempts"] == int(case in ("mixed", "retry") and i == 0)
        if case == "retry" and i == 0:
            assert entry["prior"] == "UNKNOWN_CHARGED"
        assert unit["audio"] == ("TRANSCRIBED" if spoken else "NO_SPEECH")
        assert section["blocks"][0]["citations"][0]["modality"] == ("AUDIO" if spoken else "VISUAL")
        if not spoken:
            assert entry["localEvidence"] == notes_audio.POLICY and entry["state"] == "COMMITTED"
    last = job["calls"]["audio:" + units[-1]["id"]]
    last.pop("localEvidence")
    units[-1]["audio"] = "TRANSCRIBED"
    with pytest.raises(AgentError):
        notes.verify_document(job, doc)
    last["localEvidence"] = notes_audio.POLICY
    units[-1]["audio"] = "NO_SPEECH"
    last["digest"] = "f" * 64
    units[-1]["audioDigest"] = "f" * 64
    with pytest.raises(AgentError):
        notes.verify_document(job, doc)


@pytest.mark.parametrize(
    "case,status,attempts",
    [
        ("legacy", "FAILED", 1),
        ("blank", "FAILED", 1),
        ("missing", "FAILED", 0),
        ("revoked", "REVOKED", 0),
        ("forged", "PARTIAL", 0),
    ],
)
async def test_silence_never_follows_from_a_blank_transcript_error_or_missing_grant(
    env, monkeypatch, case, status, attempts
):
    worker = await setup_worker(env, monkeypatch, case)
    await worker.run()
    job = await worker.store.get(*worker.key)
    assert job["status"] == status
    assert notes.processing_transcript.await_count == attempts
    if case != "forged":
        assert job["used"] == attempts * notes.RESERVATION and job["reserved"] == 0
        notes.visual.assert_not_awaited()
    if case in ("missing", "revoked"):
        assert not job["calls"]
    assert await worker.store.get(worker.owner, "notes_document", job["id"]) is None


async def test_committed_local_result_is_reused_after_restart_without_rebilling(env, monkeypatch):
    worker = await setup_worker(env, monkeypatch)
    await worker.save(status="RUNNING", leaseUntil=(now() + timedelta(seconds=120)).isoformat())
    unit = next(notes.plan(worker.job["identity"]["durationMs"]))
    first = await worker.source(unit, True)
    worker.v.service.reset_mock()
    resumed = notes.NotesWorker(worker.v, worker.owner, await worker.store.get(*worker.key))
    assert await resumed.source(unit, True) == first
    assert resumed.job["used"] == resumed.job["reserved"] == 0
    worker.v.service.assert_not_awaited()
    notes.processing_transcript.assert_not_awaited()
