"""Offline boundary tests. ECHO_TEST_FFMPEG opts in to a local Windows TTS/codec run."""

import base64
import io
import json
import os
import re
import subprocess
import wave
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from PIL import Image
from test_feedback_workflow import LIVE, Bridge, client, run

from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.feedback.snapshot import compact
from echoagent.video import analyze, prepare_transcript
from echoagent.video.analysis import processing_transcript
from echoagent.video.bridge import wav
from echoagent.video.production import WORK

VERSION = "a" * 64
CLOCK = (1500, 2500, 3500, 4500)
CLIP = {"startMs": 1000, "endMs": 5000}
WORDS = [
    {"startMs": 1200, "endMs": 2600, "text": "Red."},
    {"startMs": 3200, "endMs": 4600, "text": "Blue."},
]
SITE = Settings(bridge_url="https://web.example")


def encoded(data):
    return base64.b64encode(data).decode("ascii")


def codec_fixture(path, ffmpeg):
    """Produce an independent silent video and a voiced mux. Only local installed voices."""
    subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            """
         $ErrorActionPreference='Stop'
         Add-Type -AssemblyName System.Speech
         foreach ($word in 'Red','Blue') {
            $voice=New-Object System.Speech.Synthesis.SpeechSynthesizer
            $voice.SelectVoice('Microsoft Zira Desktop')
            $voice.Rate=2
            $voice.SetOutputToWaveFile([IO.Path]::Combine((Get-Location).Path, $word+'.wav'))
            $voice.Speak($word+'.')
            $voice.Dispose()
         }
         """,
        ],
        cwd=path,
        check=True,
        timeout=15,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )

    def ff(*args):
        return subprocess.run(
            [ffmpeg, "-nostdin", "-v", "error", *args],
            cwd=path,
            stdout=subprocess.PIPE,
            check=True,
            timeout=20,
        ).stdout

    ff(
        "-f",
        "lavfi",
        "-i",
        "color=red:s=640x360:r=10:d=6,drawbox=color=blue:t=fill:enable='between(t,3,3.99)'",
        "-an",
        "-c:v",
        "mpeg4",
        "silent.mkv",
    )
    ff(
        "-i",
        "silent.mkv",
        "-i",
        "Red.wav",
        "-i",
        "Blue.wav",
        "-filter_complex",
        "[1:a]adelay=1200:all=1[a];[2:a]adelay=3200:all=1[b];[a][b]amix=inputs=2,apad=whole_dur=6[m]",
        "-map",
        "0:v",
        "-map",
        "[m]",
        "-c:v",
        "copy",
        "-c:a",
        "pcm_s16le",
        "-ar",
        "16000",
        "-ac",
        "1",
        "-t",
        "6",
        "spoken.mkv",
    )
    ff("-ss", "1", "-i", "spoken.mkv", "-t", "4", "-map", "0:a", "clip.wav")
    frames = [
        ff(
            "-ss",
            str(t / 1000),
            "-i",
            "silent.mkv",
            "-frames:v",
            "1",
            "-c:v",
            "mjpeg",
            "-f",
            "image2pipe",
            "-",
        )
        for t in CLOCK
    ]
    return frames, (path / "clip.wav").read_bytes()


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    if executable := os.getenv("ECHO_TEST_FFMPEG"):
        return codec_fixture(tmp_path_factory.mktemp("clip"), executable)
    # No codec dependency in CI. PCM markers exercise transport, not speech recognition.
    frames = []
    for color in ("red", "red", "blue", "red"):
        image = io.BytesIO()
        Image.new("RGB", (640, 360), color).save(image, "JPEG")
        frames.append(image.getvalue())
    audio = io.BytesIO()
    with wave.open(audio, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes((bytes(6400) + b"\x01\x00" * 16000 + bytes(25600)) * 2)
    return frames, audio.getvalue()


def reply(output, **extra):
    message = {"role": "assistant", "content": json.dumps(output), **extra}
    return httpx.Response(200, json={"choices": [{"message": message}], "usage": {"total_tokens": 45}})


class Media(Bridge):
    version = VERSION
    duration = 6000
    mode = "speech"
    output = None
    asr = 0
    visual = 0

    def __init__(self, clips):
        super().__init__()
        self.frames, self.audio = clips
        self.checkpoints = []

    def __call__(self, req):
        path = req.url.path
        if req.url.host == "video.example":
            assert req.headers["authorization"] == "Bearer video-stub"
            assert "X-Content-Processing-Token" not in req.headers
            if path == "/v1/audio/transcriptions":
                self.asr += 1
                assert b"verbose_json" in req.content and self.audio in req.content
                with wave.open(io.BytesIO(self.audio)) as stream:
                    assert stream.getnframes() == 64000
                    assert all(any(stream.readframes(32000)) for _ in range(2))
                if self.mode == "lost":
                    raise httpx.ReadTimeout("response lost after dispatch")
                if self.mode == "empty":
                    return httpx.Response(200, json={"text": "  ", "segments": []})
                return httpx.Response(
                    200,
                    json={
                        "text": "Red.Blue.Unverified.",
                        "segments": [
                            {"start": 0.2, "end": 1.6, "text": "Red."},
                            {"start": 2.2, "end": 3.6, "text": "Blue."},
                        ],
                    },
                )
            assert path == "/v1/chat/completions"
            self.visual += 1
            body = json.loads(req.content)
            system, user = body["messages"]
            content = user["content"]
            speech = content[0]["text"].removeprefix("转写资料：")
            assert "Unverified" not in speech
            if self.mode in ("silent", "empty"):
                assert not speech and "不推测对白" in system["content"]
            points = []
            for label, asset in zip(content[1::2], content[2::2], strict=True):
                t = int(label["text"].removeprefix("atMs="))
                jpeg = base64.b64decode(asset["image_url"]["url"].split(",")[1], validate=True)
                with Image.open(io.BytesIO(jpeg)) as frame:
                    assert frame.size == (640, 360)
                    red, _, blue = frame.getpixel((320, 180))
                points.append({"atMs": t, "observation": "红" if red > blue else "蓝"})
            if self.mode == "bad_time":
                points[-1]["atMs"] = CLIP["endMs"]
            if self.mode == "swapped":
                self.version = "b" * 64
            extra = {}
            if self.mode == "duplicate":
                extra["content"] = '{"summary":"a","summary":"b","moments":[]}'
            if self.mode == "tool":
                extra["tool_calls"] = [{"id": "illegal"}]
            if self.mode == "refusal":
                extra["refusal"] = "refused"
            response = reply(self.output or {"summary": "两次切换", "moments": points}, **extra)
            if self.mode == "multiple":
                return httpx.Response(200, json={"choices": response.json()["choices"] * 2})
            return response
        source = {"durationMs": self.duration, "videoId": 1001, "sourceVersion": self.version}
        asset = {
            "videoId": "1001",
            "tenantId": "one",
            "sourceVersion": self.version,
            "authorizationDomain": "public",
            "revocationEpoch": 1,
        }
        if path.endswith("/authorize-readable"):
            return httpx.Response(200, json={"videoIds": ["1001"]})
        if path.endswith("/video-source"):
            return httpx.Response(200, json=source)
        if path.endswith("/content-identity"):
            return httpx.Response(200, json={"asset": asset, "durationMs": self.duration})
        if "/content-processing/" in path:
            assert "Authorization" not in req.headers
            assert req.headers["X-Content-Processing-Token"] == "x" * 32
            body = json.loads(req.content)
            if path.endswith("/grants"):
                expiry = (datetime.now(UTC) + timedelta(minutes=10)).isoformat()
                return httpx.Response(
                    200, json={"id": body["requestId"], "asset": asset, "expiresAt": expiry}
                )
            if path.endswith("/check"):
                self.checkpoints.append(body["checkpoint"])
                return httpx.Response(200, json={})
            assert path.endswith("/media") and body["audioOnly"] is True
            frames = []
        elif path.endswith("/video-content-media"):
            body = req.url.params
            assert body["version"] == self.version
            frames = [{"atMs": t, "jpegBase64": encoded(j)} for t, j in zip(CLOCK, self.frames, strict=True)]
        else:
            return super().__call__(req)
        assert all(int(body[k]) == v for k, v in CLIP.items())
        return httpx.Response(
            200,
            json={
                "source": source,
                **CLIP,
                "frames": frames,
                "audioBase64": "" if self.mode == "silent" else encoded(self.audio),
            },
        )


@pytest.fixture
def media(clips, monkeypatch, tmp_path):
    token = tmp_path / "process"
    token.write_text("x" * 32, encoding="ascii")
    monkeypatch.setenv("ECHO_CONTENT_PROCESSING_TOKEN_FILE", str(token))
    for k, v in dict(
        MODEL="vision",
        ASR_MODEL="asr",
        BASE_URL="https://video.example/v1",
        API_KEY="video-stub",
        TRANSCRIPT_QUERY="1",
        PARALLEL="0",
        BAILIAN_REGION="",
    ).items():
        monkeypatch.setenv("ECHO_VIDEO_" + k, v)
    return Media(clips)


async def test_repository_media_clock_and_wav_contract(media, tmp_path):
    root = Path(__file__).resolve().parents[2] / "EchoVideo"
    fixture = (root / "contracts/video-content/pcm-16k-1000ms.wav").read_bytes()
    assert wav({"audioBase64": encoded(fixture), "startMs": 0, "endMs": 1000}, exact=True) == fixture
    if not (ffmpeg := os.getenv("ECHO_TEST_FFMPEG")):
        return
    for name, duration, has_audio, nonzero in [
        ("2114367464170196992.mp4", 6670, False, False),
        ("2114367721939537920.mp4", 16450, True, False),
        ("2114367516783546368.mp4", 62530, True, True),
    ]:
        source = root / "materials/videos" / name
        command = [ffmpeg, "-hide_banner", "-nostdin", "-i", str(source)]
        # Read presentation timestamps before rescaling. Do not infer time from output order.
        result = subprocess.run(
            [
                *command,
                "-an",
                "-vf",
                "select='eq(n,45)+eq(n,75)+eq(n,105)+eq(n,135)',showinfo,scale=640:360",
                "-fps_mode",
                "passthrough",
                "-frames:v",
                "4",
                "-q:v",
                "4",
                name + "-%d.jpg",
            ],
            cwd=tmp_path,
            check=True,
            capture_output=True,
            timeout=30,
        )
        times = re.findall(rb"pts_time:\s*([\d.]+)", result.stderr)
        assert tuple(round(float(t) * 1000) for t in times) == CLOCK
        assert (b"Audio:" in result.stderr) is has_audio
        media.frames = [(tmp_path / f"{name}-{n}.jpg").read_bytes() for n in range(1, 5)]
        media.duration = duration
        media.mode = "empty" if has_audio else "silent"
        if has_audio:
            subprocess.run(
                [
                    *command,
                    "-v",
                    "error",
                    "-ss",
                    "1",
                    "-t",
                    "4",
                    "-map",
                    "0:a:0",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-c:a",
                    "pcm_s16le",
                    name + ".wav",
                ],
                cwd=tmp_path,
                check=True,
                timeout=30,
            )
            media.audio = (tmp_path / (name + ".wav")).read_bytes()
            assert wav({**CLIP, "audioBase64": encoded(media.audio)}, exact=True) == media.audio
            with wave.open(io.BytesIO(media.audio)) as stream:
                assert any(stream.readframes(64000)) is nonzero
        async with client(SITE, media) as (_, svc):
            p = await svc.bridge.principal("demo")
            facts = await analyze(svc, p, "1001", 1000, 5000, VERSION)
            assert facts["sampledAtMs"] == list(CLOCK)
            assert facts["transcript"] == "" and facts["coverage"] == "SAMPLED_FRAMES"
    assert media.asr == 1 and media.visual == 3


async def test_zero_pcm_is_not_sent_for_transcription(media):
    audio = io.BytesIO()
    with wave.open(audio, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(bytes(128000))
    media.audio = audio.getvalue()
    async with client(SITE, media) as (_, svc):
        p = await svc.bridge.principal("demo")
        facts = await analyze(svc, p, "1001", 1000, 5000, VERSION)
        assert facts["transcript"] == "" and media.asr == 0 and media.visual == 1
        video = SimpleNamespace(svc=svc, asr_region="beijing", asr_key="offline")
        clip = await processing_transcript(video, {**CLIP, "audioBase64": encoded(media.audio)})
        assert clip["state"] == "NO_TRANSCRIPT" and not clip["segments"]


@pytest.mark.parametrize("mode", ["word", "empty", "out_of_bounds"])
async def test_bailian_protocol_only_uses_verified_final_words(clips, mode):
    audio = encoded(clips[1])
    calls = []

    def handle(request):
        data = json.loads(request.content)
        assert data["parameters"] == {"format": "wav", "sample_rate": 16000}
        assert (
            data["input"]["messages"][0]["content"][0]["input_audio"]["data"]
            == "data:audio/wav;base64," + audio
        )
        calls.append(request.url.path)
        sentence = dict(
            sentence_end=True,
            text="" if mode == "empty" else "Red.",
            begin_time=200,
            end_time=1600,
            words=[dict(text="Red", begin_time=200, end_time=1601 if mode == "out_of_bounds" else 1000)],
        )
        return httpx.Response(200, json={"output": {"sentence": sentence}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        video = SimpleNamespace(svc=SimpleNamespace(client=http), asr_region="beijing", asr_key="offline")
        task = processing_transcript(video, {**CLIP, "audioBase64": audio})
        if mode == "out_of_bounds":
            with pytest.raises(AgentError, match="INVALID_TRANSCRIPT_TIMING"):
                await task
        else:
            clip = await task
            assert clip["segments"] == ([] if mode == "empty" else [WORDS[0]])
        assert len(calls) == 1


@pytest.mark.parametrize("mode", ["speech", "silent", "empty"])
@pytest.mark.parametrize("parallel", ["0", "1"])
async def test_av_evidence_and_report(media, monkeypatch, mode, parallel):
    media.mode = mode
    monkeypatch.setenv("ECHO_VIDEO_PARALLEL", parallel)
    async with client(SITE, media) as (http, svc):
        snap = await run(http, svc, "给视频1001生成第1秒到第5秒的视频内容报告")
        assert snap["status"] == "SUCCEEDED", snap
        url = "/api/agent/runs/" + snap["runId"]
        ev = url + "/evidence/" + snap["answer"]["evidenceIds"][0]
        facts = (await http.get(ev)).json()["videoContent"]
        assert facts["sourceVersion"] == VERSION
        assert facts["sampledAtMs"] == list(CLOCK)
        assert facts["moments"] == [
            {"atMs": t, "observation": s} for t, s in zip(CLOCK, "红红蓝红", strict=True)
        ]
        aid = (await http.get(url + "/artifacts")).json()[0]["id"]
        report = url + "/reports/" + aid
        page = await http.get(report)
        assert page.status_code == 200 and "Unverified" not in page.text
        assert media.visual == 1 and media.asr == int(mode != "silent")
        if mode == "speech":
            assert facts["transcriptSegments"] == WORDS
            assert facts["transcript"] == "Red.Blue."
            assert "Red." in page.text and "Blue." in page.text
        else:
            assert facts["transcript"] == "" and facts["transcriptSegments"] == []
            assert facts["coverage"] == "SAMPLED_FRAMES"
            assert "未获得可靠音频转写" in page.text
        media.version = "b" * 64
        assert (await http.get(ev)).status_code == 409
        assert (await http.get(report)).status_code == 409


@pytest.mark.parametrize("mode", ["swapped", "bad_time", "tool", "duplicate", "refusal", "multiple"])
async def test_no_cache_on_bad_vision_or_replaced_source(media, mode):
    media.mode = mode
    async with client(SITE, media) as (_, svc):
        p = await svc.bridge.principal("demo")
        with pytest.raises(AgentError) as e:
            await analyze(svc, p, "1001", 1000, 5000, VERSION)
        assert e.value.code == ("VIDEO_VERSION_CHANGED" if mode == "swapped" else "INVALID_VIDEO_ANALYSIS")
        if mode == "swapped":
            assert e.value.status == 409
        assert not await svc.store.scan(p.owner, "video_cache")


@pytest.mark.parametrize("mode", ["silent", "empty"])
@pytest.mark.parametrize(
    "output",
    [
        {"summary": "旁白说：欢迎回来", "moments": []},
        {"summary": "特写", "moments": [{"atMs": 1500, "observation": "听见男声"}]},
        {"summary": "特写", "moments": [], "transcript": "欢迎回来"},
        {"summary": "特写", "moments": [{"atMs": 1500, "observation": "红", "dialogue": "欢迎回来"}]},
    ],
)
async def test_visual_model_cannot_supply_missing_audio(media, mode, output):
    media.mode, media.output = mode, output
    async with client(SITE, media) as (http, svc):
        snap = await run(http, svc, "给视频1001生成第1秒到第5秒的视频内容报告")
        assert snap["status"] == "FAILED" and snap["errorCode"] == "INVALID_VIDEO_ANALYSIS"
        assert (await http.get(f"/api/agent/runs/{snap['runId']}/artifacts")).json() == []
        assert not await svc.store.scan((await svc.bridge.principal("demo")).owner, "video_cache")
        assert media.asr == int(mode == "empty")


async def test_visible_caption_is_not_audio(media):
    media.mode = "silent"
    media.output = {"moments": [{"atMs": 1500, "subtitle": "旁白说：欢迎回来"}]}
    async with client(SITE, media) as (_, svc):
        p = await svc.bridge.principal("demo")
        facts = await analyze(svc, p, "1001", 1000, 5000, VERSION, screen=True)
        assert facts["moments"][0]["observation"] == "画面字幕 · 旁白说：欢迎回来"
        media.output = {"summary": "字幕显示“旁白说：欢迎回来”", "moments": []}
        facts = await analyze(svc, p, "1001", 1000, 5000, VERSION)
        assert facts["transcript"] == "" and media.asr == 0
        assert await analyze(svc, p, "1001", 1000, 5000, VERSION) == facts and media.visual == 2


TURL = "/api/agent/videos/1001/transcript"
QUERY = {"sourceVersion": VERSION, "mode": "INTERVAL", **CLIP}


async def produce(svc, rid):
    p = await svc.bridge.principal("demo")
    return await prepare_transcript(
        svc, p, "1001", request_id=rid, source_version=VERSION, start=1000, end=5000, anchor=5000
    )


async def test_timestamped_citations_recheck_entire_clip(media):
    async with client(SITE, media) as (http, svc):
        await produce(svc, uuid4())
        assert media.checkpoints == ["ADMISSION", "CLAIM", "DISPATCH", "COMMIT"]
        data = (await http.post(TURL + "/query", json=QUERY)).json()
        assert data["status"] == "READY"
        for item, word in zip(data["excerpts"], WORDS, strict=True):
            assert item == {**word, "citationId": item["citationId"], "precision": "SEGMENT"}
            body = {"citationId": item["citationId"], "context": QUERY}
            assert (await http.post(TURL + "/citation", json=body)).json() == item
            partial = {**body, "context": {**QUERY, "startMs": 1100}}
            assert (await http.post(TURL + "/citation", json=partial)).status_code == 404
        media.version = "b" * 64
        assert (await http.post(TURL + "/citation", json=body)).status_code == 409
        assert media.asr == 1


async def test_unknown_asr_after_dispatch_blocks_duplicates_on_restart(media, tmp_path):
    media.mode = "lost"
    settings = Settings(
        bridge_url=SITE.bridge_url, database="sqlite+aiosqlite:///" + (tmp_path / "agent.db").as_posix()
    )
    first = uuid4()
    for rid in (first, first, uuid4()):
        async with client(settings, media) as (http, svc):
            with pytest.raises(AgentError, match="OPERATION_RESULT_UNKNOWN") as e:
                await produce(svc, rid)
            assert e.value.status == 409
            assert (await svc.store.get(*WORK, str(first)))["status"] == "UNKNOWN"
            assert (await http.post(TURL + "/query", json=QUERY)).json()["status"] == "NOT_READY"
    assert media.checkpoints == ["ADMISSION", "CLAIM", "DISPATCH"]
    assert media.asr == 1


class Feedback(Bridge):
    """A fixed site snapshot. Neighbors are suggestions, never the source of citations."""

    def __init__(self):
        super().__init__()
        self.mode = "ok"
        self.rows = {}
        self.vectors = {}
        self.batches = []
        self.selections = []
        self.at = datetime.now(UTC)
        for n in range(1, 261):
            for source, text in (("COMMENT", "字幕希望放大一些"), ("DANMAKU", "声音有点低")):
                key = f"{source[0]}:{n}"
                self.rows[key] = {
                    "id": key,
                    "source": source,
                    "originalId": str(n),
                    "text": f"{text}第{n}次",
                    "replyContext": "",
                    "author": False,
                    "userId": str(1000 + n),
                    "createdAt": (self.at - timedelta(minutes=20, seconds=n)).isoformat(),
                    "playbackMs": 1000 + n if source == "DANMAKU" else None,
                    "likeCount": n if source == "COMMENT" else 0,
                }

    def snapshot(self, req):
        assert set(json.loads(req.content)["sources"]) == {"COMMENT", "DANMAKU"}
        counts = dict(comments=260, danmaku=260, authorComments=0, authorDanmaku=0, uniqueAudience=260)
        receipt = {"counts": counts, "dataAsOf": self.at.isoformat()}
        data = [compact({"unit": row}) for row in self.rows.values()]
        data.append(compact({"receipt": receipt}))
        return httpx.Response(200, headers={"content-type": "application/x-ndjson"}, content=b"\n".join(data))

    def milvus(self, req, body):
        from echoagent.feedback.index import framed

        assert req.headers["authorization"] == "Bearer index-stub"
        assert req.url.path.startswith("/v2/vectordb/entities/")
        action = req.url.path.rsplit("/", 1)[1]
        assert body["collectionName"] == "feedback"
        if action == "get":
            assert body["consistencyLevel"] == "Strong"
            if self.mode == "unavailable":
                return httpx.Response(503)
            data = [self.vectors[key] for key in body["id"] if key in self.vectors]
            if self.mode == "bad_cache":
                data[0] = {**data[0], "content_version": "b" * 64}
        elif action == "upsert":
            for row in body["data"]:
                assert set(row) == {"scope_key", "id", "record_id", "content_version", "vector"}
                self.vectors[row["id"]] = row
            if self.mode == "lost_upsert":
                raise httpx.ReadTimeout("upsert acknowledgement lost")
            data = {"upsertCount": len(body["data"])}
        else:
            assert action == "search"
            assert body["consistencyLevel"] == "Strong" and body["limit"] == 32
            assert body["searchParams"]["metricType"] == "COSINE"
            if self.mode == "timeout":
                raise httpx.ReadTimeout("index search timed out")
            data = [
                {**{k: row[k] for k in body["outputFields"]}, "distance": 1.0}
                for row in self.vectors.values()
                if body["filter"] == f'scope_key == "{row["scope_key"]}"'
            ]
            assert data
            if self.mode in ("corrupt", "superseded"):
                for hit in data:
                    hit["content_version"] = "c" * 64
                    if self.mode == "superseded":
                        # A valid index key from an earlier snapshot must not be treated as current.
                        hit["id"] = framed(hit["scope_key"], hit["record_id"], hit["content_version"])
        return httpx.Response(200, json={"code": 0, "data": data})

    def __call__(self, req):
        path = req.url.path
        if path.endswith("/feedback-snapshot"):
            return self.snapshot(req)
        if req.url.host == "web.example":
            return super().__call__(req)
        body = json.loads(req.content)
        assert b"userId" not in req.content and b"replyContext" not in req.content
        if req.url.host == "index.example":
            return self.milvus(req, body)
        if path.endswith("/embeddings"):
            assert req.headers["authorization"] == "Bearer embed-stub"
            assert body["dimensions"] == 2
            self.batches.append(len(body["input"]))
            data = [
                {"index": i, "embedding": [1, 0] if "字幕" in text else [0, 1]}
                for i, text in enumerate(body["input"])
            ]
            return httpx.Response(200, json={"model": body["model"], "data": data[::-1]})
        if path.endswith("/rerank"):
            assert req.headers["authorization"] == "Bearer rank-stub"
            if self.mode == "rank_error":
                return httpx.Response(503)
            results = [{"index": i, "relevance_score": i / 20} for i in range(len(body["documents"]))]
            return httpx.Response(200, json={"results": results})
        assert path.endswith("/chat/completions")
        items = json.loads(body["messages"][1]["content"])
        ids = [item["id"] for item in items]
        self.selections.append(ids)
        assert len(set(ids)) == len(ids) == 10
        assert all(item["text"] == self.rows[item["id"]]["text"] for item in items)
        topics = []
        for prefix, title in (("C", "字幕"), ("D", "声音")):
            members = [key for key in ids if key.startswith(prefix + ":")]
            assert len(members) == 5
            topics.append(dict(members=members, title=title, observation="需要改善", recommendation="复查"))
        if self.mode == "forged":
            topics[0]["members"][0] = next(key for key in self.rows if key not in ids)
        return reply({"topics": topics})


@pytest.fixture
def feedback(monkeypatch):
    for key, value in dict(
        VECTOR_STORE="milvus",
        MILVUS_URL="https://index.example",
        MILVUS_TOKEN="index-stub",
        MILVUS_COLLECTION="feedback",
        NEIGHBORS="1",
        EMBEDDING_URL="https://embed.example/v1/embeddings",
        EMBEDDING_MODEL="embed",
        EMBEDDING_API_KEY="embed-stub",
        EMBEDDING_DIMENSIONS="2",
        EMBEDDING_REVISION="revision1",
        MAX_EMBEDDING_CALLS="2",
        SCREEN_LIMIT="100",
        RERANK_URL="https://rank.example/rerank",
        RERANK_MODEL="rank",
        RERANK_API_KEY="rank-stub",
        ANALYSIS="single",
        REUSE="0",
    ).items():
        monkeypatch.setenv("ECHO_FEEDBACK_" + key, value)
    return Feedback()


async def report_snapshot(http, svc, site):
    snap = await run(http, svc)
    assert snap["status"] == "SUCCEEDED", snap.get("errorCode")
    url = "/api/agent/runs/" + snap["runId"]
    artifact = (await http.get(url + "/artifacts")).json()[0]["id"]
    report = url + "/reports/" + artifact
    data = (await http.get(report + "/json")).json()
    page = (await http.get(report)).text
    method = data["method"]
    stats = method["selection"]
    assert method["raw"] == method["eligible"] == len(data["originalSearchPool"]) == 520
    assert {row["id"]: row["text"] for row in data["originalSearchPool"]} == {
        key: row["text"] for key, row in site.rows.items()
    }
    assert stats["groups"] == 520 and stats["screened"] == 32 and stats["embedding_call_limit"] == 2
    assert stats["embedding_calls"] <= 2
    citations = []
    assert len(data["topics"]) == 2
    for topic in data["topics"]:
        citations.extend(topic["members"])
        assert len(topic["representatives"]) == 3
        for quote in topic["representatives"]:
            assert quote["id"] in topic["members"]
            source = site.rows[quote["id"]]
            assert all(quote[field] == source[field] for field in ("text", "playbackMs", "source"))
            assert quote["text"] in page and quote["id"] in page
    assert len(citations) == len(set(citations)) == method["confirmed_records"]
    if method["analysis_mode"] == "REPRESENTATIVE_LLM":
        assert set(citations) == set(site.selections[-1])
        assert stats["buckets"] == 2 and stats["representatives"] == 10
        assert "样本偏差" in method["interpretation"] and "样本偏差" in page
        assert "不能据此推断全量占比" in snap["answer"]["text"]
        assert {"C:260", "C:259", "C:258"} <= set(citations)
    else:
        assert method["analysis_mode"] == "KEYWORDS" and set(citations) == set(site.rows)
        assert method["degraded_reason"] == "VECTOR_INDEX_UNAVAILABLE"
        assert "向量索引不可用" in page and "向量索引不可用" in snap["answer"]["text"]
    return stats


@pytest.mark.parametrize("mode", ["ok", "timeout", "corrupt", "superseded", "rank_error"])
async def test_large_snapshot_bounded_selection_and_deterministic_fallback(feedback, mode):
    feedback.mode = mode
    async with client(LIVE, feedback) as (http, svc):
        first = await report_snapshot(http, svc, feedback)
        second = await report_snapshot(http, svc, feedback)
        assert feedback.batches == [16, 16]
        assert first["vector_generated"] == second["vector_cache_hits"] == 32
        assert second["vector_generated"] == first["vector_cache_hits"] == 0
        assert feedback.selections[0] == feedback.selections[1]
        for stats in (first, second):
            degraded = mode in ("timeout", "corrupt", "superseded")
            assert stats["neighbor_calls"] == (1 if degraded else 2)
            assert stats["neighbor_degraded"] is degraded
            assert stats["rerank_calls"] == 2 and stats["rerank_degraded"] is (mode == "rank_error")
            if mode == "superseded":
                assert stats["neighbor_outside_snapshot"] > 0


@pytest.mark.parametrize("mode", ["unavailable", "lost_upsert", "bad_cache"])
async def test_failed_index_read_or_write_keeps_only_verified_keyword_members(feedback, mode):
    async with client(LIVE, feedback) as (http, svc):
        if mode == "bad_cache":
            await report_snapshot(http, svc, feedback)
        prior = len(feedback.selections)
        feedback.mode = mode
        stats = await report_snapshot(http, svc, feedback)
        assert len(feedback.selections) == prior
        assert stats["embedding_calls"] == int(mode == "lost_upsert")
        assert stats["neighbor_calls"] == stats["rerank_calls"] == 0


async def test_embedding_revision_forces_new_scope_and_forged_member_yields_no_report(feedback, monkeypatch):
    async with client(LIVE, feedback) as (http, svc):
        await report_snapshot(http, svc, feedback)
        original = set(feedback.vectors)
        monkeypatch.setenv("ECHO_FEEDBACK_EMBEDDING_REVISION", "revision2")
        second = await report_snapshot(http, svc, feedback)
        assert second["revision"] == "revision2" and second["vector_cache_hits"] == 0
        assert len(feedback.vectors.keys() - original) == 32
        assert feedback.batches == [16, 16, 16, 16]
        feedback.mode = "forged"
        snap = await run(http, svc)
        assert snap["status"] == "FAILED" and snap["errorCode"] == "INVALID_ANALYSIS"
        assert (await http.get(f"/api/agent/runs/{snap['runId']}/artifacts")).json() == []
