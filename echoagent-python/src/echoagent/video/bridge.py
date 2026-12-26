"""Two separate trust boundaries: viewer requests and platform processing grants."""

import asyncio
import base64
import hashlib
import io
import itertools
import json
import os
import re
import wave
from collections import OrderedDict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from ..business import demo_video
from ..contracts import AgentError
from .flights import VideoAnalysisFlights


def digest(value) -> str:
    return hashlib.sha256(encode(value)).hexdigest()


def encode(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def check(ok, code="INVALID_EVIDENCE", status=400):
    if not ok:
        raise AgentError(code, status)


def number(value) -> int:
    # The website's JsonConfig serializes long fields as strings.
    check(type(value) in (int, str) and re.fullmatch("[0-9]{1,19}", str(value)))
    return int(value)


def video_id(value) -> str:
    check(re.fullmatch("[1-9][0-9]{0,18}", str(value)) and int(value) < 2**63, "INVALID_REQUEST")
    return str(value)


def window(start, end):
    return {"startMs": start, "endMs": end}


def changed(ok):
    check(ok, "VIDEO_VERSION_CHANGED", 409)


def now():
    return datetime.now(UTC)


class Video:
    """App-scoped policies, credentials and bounded in-process work. Never serialize this object."""

    def __init__(self, svc):
        self.svc = svc
        self.demo = svc.bridge.base_url is None
        self.model = "demo-vision" if self.demo else os.getenv("ECHO_VIDEO_MODEL", "")
        self.asr = "demo-asr" if self.demo else os.getenv("ECHO_VIDEO_ASR_MODEL", "")
        from .bailian import STAGE

        self.asr_region = "" if self.demo else os.getenv("ECHO_VIDEO_BAILIAN_REGION", "")
        self.asr_key = os.getenv("ECHO_VIDEO_BAILIAN_KEY", "")
        self.endpoint = os.getenv("ECHO_VIDEO_BASE_URL", "").rstrip("/")
        self.key = os.getenv("ECHO_VIDEO_API_KEY", "")
        self.token_file = os.getenv("ECHO_CONTENT_PROCESSING_TOKEN_FILE", "")
        self.transcripts = self.enabled("TRANSCRIPT_QUERY")
        self.transcript_chat = self.enabled("TRANSCRIPT_CHAT")
        self.notes = self.enabled("NOTES")
        self.stage = os.getenv("ECHO_TRANSCRIPT_STAGE", STAGE if self.asr_region else "transcribe-v1")
        self.transcript_worker = self.enabled("TRANSCRIPT_WORKER")
        self.parallel = os.getenv("ECHO_VIDEO_PARALLEL", "0").lower() in ("1", "true")
        self.reuse = os.getenv("ECHO_VIDEO_REUSE", "0").lower() in ("1", "true")
        self.recent = OrderedDict()
        self.av_pairs = asyncio.Semaphore(2)
        self.transcriber = asyncio.Lock()
        self.wake_transcriber = asyncio.Event()
        self.pollers = []
        self.index_tasks = {}
        self.index_admission = asyncio.Lock()
        self.queries = asyncio.Semaphore(4)
        self.workers = asyncio.Semaphore(2)
        self.note_workers = asyncio.Semaphore(2)
        self.index_users = {}
        self.analysis_flights = VideoAnalysisFlights(svc)
        self.flights = self.analysis_flights.active
        self.flight_readers = self.analysis_flights.readers
        self.pending_notes = set()

    def enabled(self, name):
        return os.getenv(f"ECHO_VIDEO_{name}", "true" if self.demo else "false").lower() in ("true", "1")

    def require_models(self, *, vision=True, audio=False, processing=False):
        if self.demo:
            return
        if processing and audio and self.asr_region:
            from .bailian import HOST

            check(
                self.asr_region in HOST and re.fullmatch(r"[!-~]+", self.asr_key),
                "VIDEO_MODEL_UNAVAILABLE",
                503,
            )
            self._service_token()
            if not vision:
                return
            audio = False
        url = urlsplit(self.endpoint)
        check(
            url.scheme in ("http", "https")
            and url.hostname
            and not (url.username or url.password or url.fragment or url.query)
            and self.key
            and (not vision or self.model)
            and (not audio or self.asr),
            "VIDEO_MODEL_UNAVAILABLE",
            503,
        )
        if processing:
            self._service_token()

    def _service_token(self):
        try:
            path = Path(self.token_file)
            check(path.is_file() and path.stat().st_size <= 4096, "VIDEO_CONTENT_UNAVAILABLE", 503)
            raw = path.read_text("ascii").strip()
            check(re.fullmatch(r"[!-~]{32,256}", raw), "VIDEO_CONTENT_UNAVAILABLE", 503)
            return raw
        except (OSError, UnicodeError):
            raise AgentError("VIDEO_CONTENT_UNAVAILABLE", 503) from None

    def _demo_source(self, p, vid):
        check(vid in ("1001", "1002", "2001"), "FORBIDDEN", 403)
        duration = demo_video(p, vid)[1]
        version = "demo-video-short-v1" if duration == 31000 and vid == "1001" else "demo-video-v1"
        return {
            "videoId": int(vid),
            "sourceVersion": digest([version, vid]),
            "durationMs": duration,
        }

    async def source(self, p, vid):
        await self.svc.bridge.require(p, video_id(vid), readable=True)
        if self.demo:
            return self._demo_source(p, vid)
        data = await self.svc.bridge.request(p, "/video-source", params={"videoId": vid})
        return normalize_source(data, vid)

    async def identity(self, p, vid):
        await self.svc.bridge.require(p, video_id(vid), readable=True)
        if self.demo:
            check(vid in ("1001", "2001"), "FORBIDDEN", 403)
            source = self._demo_source(p, vid)
            return {
                "durationMs": source["durationMs"],
                "asset": {
                    "tenantId": p.tenant,
                    "videoId": vid,
                    "sourceVersion": source["sourceVersion"],
                    "authorizationDomain": "public",
                    "revocationEpoch": 1,
                },
            }
        data = await self.svc.bridge.request(p, "/content-identity", params={"videoId": vid})
        asset = data.get("asset")
        check(
            isinstance(asset, dict)
            and asset.get("tenantId") == p.tenant
            and asset.get("authorizationDomain") == "public",
            "FORBIDDEN",
            403,
        )
        src = normalize_source({**asset, "durationMs": data.get("durationMs")}, vid)
        return {
            "durationMs": src["durationMs"],
            "asset": {
                "tenantId": p.tenant,
                "videoId": vid,
                "sourceVersion": src["sourceVersion"],
                "authorizationDomain": "public",
                "revocationEpoch": number(asset.get("revocationEpoch")),
            },
        }

    async def sample(self, p, source, start, end, maximum):
        if self.demo:
            return demo_sample(source, start, end, maximum)
        params = {
            "videoId": source["videoId"],
            "version": source["sourceVersion"],
            **window(start, end),
            "maxFrames": maximum,
        }
        data = await self.svc.bridge.request(
            p, "/video-content-media", params=params, max_bytes=8_000_000, timeout=55
        )
        return validate_media(data, source, start, end, maximum)

    async def frame(self, p, source, at):
        check(0 <= at < source["durationMs"], "INVALID_PLAYBACK_RANGE")
        if self.demo:
            raise AgentError("VIDEO_CONTENT_UNAVAILABLE", 503)
        params = {"videoId": source["videoId"], "version": source["sourceVersion"], "atMs": at}
        data = await self.svc.bridge.request(
            p, "/video-content-frame", params=params, max_bytes=160_000, timeout=55
        )
        return validate_frame(data, at, at + 1)

    async def service(self, path, body):
        """No Principal or Authorization header is accepted here."""
        check(not self.demo, "VIDEO_CONTENT_UNAVAILABLE", 503)
        url = self.svc.bridge.base_url.rstrip("/") + path
        try:
            async with (
                asyncio.timeout(55),
                self.svc.client.stream(
                    "POST",
                    url,
                    headers={"X-Content-Processing-Token": self._service_token()},
                    json=body,
                    timeout=55,
                    follow_redirects=False,
                ) as response,
            ):
                if response.status_code == 422 and path == "/content-processing/media":
                    raise AgentError("CONTENT_MEDIA_UNSUPPORTED")
                if response.status_code == 409:
                    raise AgentError("VIDEO_VERSION_CHANGED", 409)
                if response.status_code == 403:
                    raise AgentError("FORBIDDEN", 403)
                check(response.is_success, "VIDEO_CONTENT_UNAVAILABLE", 503)
                buf = bytearray()
                bound = 8_000_000 if path == "/content-processing/media" else 65536
                async for chunk in response.aiter_bytes():
                    check(len(buf) + len(chunk) <= bound, "VIDEO_CONTENT_UNAVAILABLE", 503)
                    buf.extend(chunk)
            payload = json.loads(buf) if buf else {}
            check(isinstance(payload, dict), "VIDEO_CONTENT_UNAVAILABLE", 503)
            return payload
        except (TimeoutError, httpx.HTTPError, ValueError):
            raise AgentError("VIDEO_CONTENT_UNAVAILABLE", 503) from None

    async def require_owner(self, context):
        if not self.demo:
            await self.service("/notes-processing/check", context)

    async def grant(self, identity, *, context=None, request_id=None):
        request_id = request_id or str(uuid4())
        asset = identity["asset"]
        if self.demo:
            return {
                "id": request_id,
                "asset": asset,
                "expiresAt": (now() + timedelta(minutes=10)).isoformat(),
            }
        if context is None:
            grant = await self.service(
                "/content-processing/grants", {"videoId": asset["videoId"], "requestId": request_id}
            )
        else:
            grant = await self.service(
                "/notes-processing/grants", {"context": context, "requestId": request_id}
            )
        check(
            grant.get("id") == request_id
            and isinstance(grant.get("asset"), dict)
            and isinstance(grant.get("expiresAt"), str)
        )
        supplied = grant["asset"]
        supplied["videoId"] = str(supplied.get("videoId"))
        supplied["revocationEpoch"] = number(supplied.get("revocationEpoch"))
        changed(supplied == asset)
        return {k: grant[k] for k in ("id", "asset", "expiresAt")}

    async def checkpoint(self, grant, stage):
        try:
            check(now() < datetime.fromisoformat(grant["expiresAt"]), "FORBIDDEN", 403)
        except (TypeError, KeyError, ValueError):
            raise AgentError("INVALID_EVIDENCE") from None
        if not self.demo:
            await self.service("/content-processing/check", {"grant": grant, "checkpoint": stage})

    async def revoke(self, grant):
        if not self.demo:
            await self.service(f"/content-processing/grants/{grant['id']}/revoke", {})

    async def processing_media(self, grant, duration, start, end, audio):
        asset = grant["asset"]
        source = {
            "videoId": int(asset["videoId"]),
            "durationMs": duration,
            "sourceVersion": asset["sourceVersion"],
        }
        if self.demo:
            return demo_sample(source, start, end, 4)
        data = await self.service(
            "/content-processing/media", {"grant": grant, "audioOnly": audio, **window(start, end)}
        )
        media = validate_media(data, source, start, end, 12, audio)
        if audio:
            wav(media, exact=True)
        frames = media["frames"]
        if len(frames) > 4:
            media["frames"] = [frames[(2 * i + 1) * len(frames) // 8] for i in range(4)]
        return media


def video(svc) -> Video:
    if not hasattr(svc, "_video"):
        svc._video = Video(svc)
    return svc._video


def normalize_source(data, vid):
    check(isinstance(data, dict) and number(data.get("videoId")) == int(vid))
    duration = number(data.get("durationMs"))
    version = data.get("sourceVersion")
    check(1 <= duration <= 3_600_000 and isinstance(version, str) and re.fullmatch("[a-f0-9]{64}", version))
    return {"videoId": int(vid), "durationMs": duration, "sourceVersion": version}


def validate_frame(frame, start, end):
    check(isinstance(frame, dict))
    at = number(frame.get("atMs"))
    image = frame.get("jpegBase64")
    check(start <= at < end and isinstance(image, str) and 0 < len(image) <= 140_000)
    try:
        check(base64.b64decode(image, validate=True).startswith(b"\xff\xd8"))
    except ValueError:
        raise AgentError("INVALID_EVIDENCE") from None
    return {"atMs": at, "jpegBase64": image}


def validate_media(data, source, start, end, maximum, audio_only=False):
    changed(normalize_source(data.get("source"), source["videoId"]) == source)
    check((number(data.get("startMs")), number(data.get("endMs"))) == (start, end))
    frames = data.get("frames")
    check(isinstance(frames, list) and (audio_only or frames) and len(frames) <= maximum)
    frames = [validate_frame(f, start, end) for f in frames]
    check(all(a["atMs"] < b["atMs"] for a, b in itertools.pairwise(frames)))
    audio = data.get("audioBase64") or ""
    check(isinstance(audio, str) and len(audio) <= 5_333_336)
    if audio_only:
        check(audio, "CONTENT_AUDIO_UNAVAILABLE")
    return {"source": source, **window(start, end), "frames": frames, "audioBase64": audio}


def wav(media, *, exact=False, skip_silence=False):
    try:
        data = base64.b64decode(media["audioBase64"], validate=True)
        check(
            44 <= len(data) <= 4_000_000 and int.from_bytes(data[4:8], "little") + 8 == len(data),
            "CONTENT_AUDIO_UNAVAILABLE",
        )
        with wave.open(io.BytesIO(data), "rb") as stream:
            check((stream.getframerate(), stream.getsampwidth(), stream.getnchannels()) == (16_000, 2, 1))
            count = stream.getnframes()
            expected = (media["endMs"] - media["startMs"]) * 16
            check(0 < count <= expected and (not exact or count == expected), "CONTENT_AUDIO_UNAVAILABLE")
            pcm = stream.readframes(count)
            check(len(pcm) == count * 2)
            if skip_silence and not any(pcm):
                return b""
        return data
    except (ValueError, wave.Error, EOFError):
        raise AgentError("CONTENT_AUDIO_UNAVAILABLE") from None


def demo_has_audio(vid):
    """Simulation fact shared by the media adapter and transcript availability check."""
    return str(vid) != "1002"


def demo_sample(source, start, end, maximum):
    count = min(maximum, (end - start + 999) // 1000)
    return {
        "source": source,
        **window(start, end),
        "frames": [{"atMs": start + (end - start) * (2 * i + 1) // (2 * count)} for i in range(count)],
        "audioBase64": "demo" if end - start <= 120_000 and demo_has_audio(source["videoId"]) else "",
    }
