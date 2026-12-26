"""Bind only receipt-backed JPEGs to sampled events and in-window danmaku."""

import base64
import binascii
from html import escape


def _valid(frame, expected):
    if not isinstance(frame, dict) or type(frame.get("atMs")) is not int or frame["atMs"] not in expected:
        return False
    text = frame.get("jpegBase64")
    if not isinstance(text, str) or len(text) > 24000:
        return False
    try:
        raw = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        return False
    return raw.startswith(b"\xff\xd8\xff") and raw.endswith(b"\xff\xd9")


async def attach_pictures(svc, principal, report):
    from ..video import report_pictures

    video = report["videoDetails"]
    start, end = video["startMs"], video["endMs"]
    samples = {at for at in video["sampledAtMs"] if start <= at < end}
    anchors = {}
    for topic in report["topics"][:5]:
        if topic.get("kind") == "INTERACTION_NOISE":
            continue
        selected = next((at for at in topic["selectedFrameMs"] if at in samples), None)
        positions = [
            r["playbackMs"]
            for r in topic["representatives"]
            if r["source"] == "DANMAKU" and type(r["playbackMs"]) is int and start <= r["playbackMs"] < end
        ]
        if selected is not None or positions:
            anchors[topic["id"]] = (selected, positions[0] if positions else None)
    desired = list(dict.fromkeys(at for sel, at in anchors.values() if sel is None))[:4]
    pictures = await report_pictures(svc, principal, video, positions=desired)
    sampled = {f["atMs"]: f for f in pictures["thumbnails"] if _valid(f, samples)}
    exact = pictures["exactFrames"]
    used = set()
    for topic in report["topics"][:5]:
        if topic["id"] not in anchors:
            continue
        selected, at = anchors[topic["id"]]
        frame = sampled.get(selected)
        if not frame and at in desired and _valid(exact.get(str(at)), {at}):
            frame = exact[str(at)]
        if not frame and at is not None and sampled:
            nearest = min(sampled, key=lambda t: (abs(t - at), t))
            if abs(nearest - at) <= 3000:
                frame = sampled[nearest]
        if frame:
            topic["picture"] = frame
            topic["pictureCaption"] = (
                "采样画面" if selected is not None else "弹幕邻近画面，无法据此判断留言原因"
            )
            used.add(frame["atMs"])
    peak = []
    trend = report.get("playback")
    if trend and trend["counts"]:
        counts, step = trend["counts"], trend["bucketMs"]
        origin = trend.get("startMs", 0)
        for i in sorted(range(len(counts)), key=lambda i: -counts[i]):
            left = origin + i * step
            right = min(left + step, trend.get("endMs", end))
            options = [t for t in sampled if t not in used and left <= t < right]
            if options and counts[i]:
                peak.append(sampled[min(options, key=lambda t: (abs(2 * t - left - right), t))])
            if len(peak) == 3:
                break
    report["videoDetails"] = {**video, "peakFrames": peak}


def picture_html(frame, caption):
    if (
        not isinstance(frame, dict)
        or type(frame.get("atMs")) is not int
        or not _valid(frame, {frame["atMs"]})
    ):
        return ""
    label = f"{frame['atMs'] / 1000:g} 秒 · {escape(caption)}"
    return (
        f'<figure><img alt="{label}" style="max-width:100%" src="data:image/jpeg;base64,{frame["jpegBase64"]}">'
        f"<figcaption>{label}</figcaption></figure>"
    )
