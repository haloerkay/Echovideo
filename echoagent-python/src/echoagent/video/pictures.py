"""Report-only JPEGs. No model calls, raw media or bearer tokens in analysis facts."""

import asyncio
import base64
from io import BytesIO

from PIL import Image

from ..contracts import AgentError
from .bridge import changed, digest, video, video_id
from .materials import cache_id, valid


def thumbnail(frame):
    if not isinstance(frame, dict) or type(frame.get("atMs")) is not int:
        return None
    encoded = frame.get("jpegBase64")
    if not isinstance(encoded, str) or not 0 < len(encoded) <= 140_000:
        return None
    try:
        raw = base64.b64decode(encoded, validate=True)
        with Image.open(BytesIO(raw), formats=["JPEG"]) as image:
            if max(image.size) > 4096 or image.width * image.height > 4_194_304:
                return None
            image.draft("RGB", (384, 384))
            rgb = image.convert("RGB")
        rgb.info.clear()
        for size in (384, 256, 128, 64):
            rgb.thumbnail((size, size), Image.Resampling.BILINEAR)
            out = BytesIO()
            rgb.save(out, "JPEG", quality=80)
            if out.tell() <= 18_000:
                return {"atMs": frame["atMs"], "jpegBase64": base64.b64encode(out.getvalue()).decode("ascii")}
    except (ValueError, OSError, SyntaxError, Image.DecompressionBombError):
        pass
    return None


def thumbnails(frames):
    return [picture for frame in frames if (picture := thumbnail(frame))]


async def report_pictures(svc, p, facts, positions=()):
    """Attach pictures only to an authorized, still-verifiable analysis receipt."""
    result = {"thumbnails": [], "exactFrames": {}}
    if not isinstance(facts, dict) or not facts.get("videoId"):
        return result
    v = video(svc)
    vid = video_id(facts["videoId"])
    source = await v.source(p, vid)
    changed(source["sourceVersion"] == facts.get("sourceVersion"))
    start, end = facts.get("startMs"), facts.get("endMs")
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= source["durationMs"]:
        return result
    key = cache_id(v, p, source, start, end)
    entry = await svc.store.get(p.owner, "video_cache", key)
    if not valid(entry, key, source, start, end, v.model):
        return result
    receipt = entry["facts"]
    if facts.get("sampledAtMs") != receipt["sampledAtMs"] or any(
        facts[field] != receipt[field] for field in facts.keys() & receipt.keys() - {"videoId"}
    ):
        return result
    images = entry.get("thumbnails")
    sampled = {}
    if (
        isinstance(images, list)
        and len(images) <= 12
        and digest([key, entry["digest"], images]) == entry.get("picturesDigest")
    ):
        sampled = {pic["atMs"]: pic for pic in images if pic["atMs"] in receipt["sampledAtMs"]}
        result["thumbnails"] = list(sampled.values())
    requested = dict.fromkeys(at for at in positions if type(at) is int and start <= at < end)
    for at in list(requested)[:4]:
        exact = result["exactFrames"]
        if at in sampled:
            exact[str(at)] = sampled[at]
            continue
        try:
            frame = await v.frame(p, source, at)
        except AgentError as exc:
            if exc.code in {"VIDEO_CONTENT_UNAVAILABLE", "BUSINESS_UNAVAILABLE", "INVALID_EVIDENCE"}:
                continue
            raise
        if frame.get("atMs") == at and (picture := await asyncio.to_thread(thumbnail, frame)):
            exact[str(at)] = picture
    changed(await v.source(p, vid) == source)
    return result
