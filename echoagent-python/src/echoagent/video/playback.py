"""Recognize a single playback range, or ask before reading any media.

Wall-clock dates from the feedback form are not video timestamps. Never match the
suffix of a malformed time (e.g. the last two fields of 01:02:03).
"""

import re
from dataclasses import dataclass

_JOIN = r"\s*(?:至|到|–|—|-|~|～)\s*"
_NUMBER = r"[0-9]{1,6}(?:\.[0-9]{1,3})?"
_MINUTE = r"[0-9]{1,3}\s*分\s*[0-5]?[0-9](?:\.[0-9]{1,3})?\s*秒"
_CLOCK = r"[0-9]{1,3}:[0-5][0-9](?:\.[0-9]{1,3})?"
_START = r"(?<![0-9.:：+−-])(?:第\s*)?"
_END = r"(?![0-9:：]|\.[0-9])"
_CLOCK_PAIR = re.compile(_START + f"({_CLOCK})" + _JOIN + f"({_CLOCK})" + _END)
_PAIRS = (
    re.compile(_START + f"({_MINUTE})" + _JOIN + f"第?({_MINUTE})" + _END),
    _CLOCK_PAIR,
    re.compile(_START + f"({_NUMBER})" + r"\s*(?:秒|s)?" + _JOIN + f"第?({_NUMBER})" + r"\s*(?:秒|s)" + _END),
)
# “视频1001分析画面” includes an ID followed by a verb, not a minute offset.
_HINT = re.compile(
    r"秒|分钟|[0-9]\s*(?:分(?!析)|s\b)|[0-9]\s*[:：]\s*[0-9]|[0-9]\s*(?:到|至|~|～|—|–|-)\s*第?[0-9]"
)
_DATE = re.compile(r"(?<![0-9])[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[ T][0-9]{2}:[0-9]{2}(?::[0-9]{2})?)?(?![0-9])")
CURRENT = re.compile(
    # A previous video is not a playback position in the current video.
    r"(?:刚才|刚刚)(?!(?:查过|查|看过|看|分析)?的?那(?:个|条|部)(?:视频|[，,。？?\s]))"
    r"|此时|这一段|这段|这个片段|当前片段|当前播放|播放到|这一刻|现在|当前画面|解释(?:一下)?这里"
)


class InvalidRange(ValueError):
    """An explicit playback hint was incomplete, ambiguous or out of policy."""


def without_ranges(text):
    """Exclude one explicitly labelled playback interval from residual wall-clock checks."""
    pairs = [pair for pattern in _PAIRS for pair in pattern.finditer(text)]
    if len(pairs) != 1:
        return text
    before, after = text[: pairs[0].start()], text[pairs[0].end() :]
    if re.search(
        r"(?:播放(?:区间|范围|位置|进度)?|视频内容|片段|画面|镜头)(?:的|从|在|为|[:：])?\s*$", before
    ) or re.match(r"\s*的?(?:片段|画面|镜头|视频内容)", after):
        return before + " " + after
    return text


def _ms(token):
    whole, _, fraction = token.removesuffix("秒").strip().partition(".")
    minutes, seconds = re.split("[:分]", whole) if re.search("[:分]", whole) else (0, whole)
    return (int(minutes) * 60 + int(seconds)) * 1000 + int(fraction.ljust(3, "0"))


def bounds(message, *, transcript=False, feedback=False):
    """Return one half-open interval in ms, or None only if no interval was specified."""
    if feedback:
        message = _DATE.sub(" ", message)
    ranges = [match for pattern in _PAIRS for match in pattern.finditer(message)]
    if not ranges:
        if (
            _HINT.search(message)
            or re.search("播放区间|播放范围", message)
            or (not feedback and re.search("时段|时间范围", message))
        ):
            raise InvalidRange
        return None
    if len(ranges) > 1:
        raise InvalidRange
    match = ranges[0]
    if re.search(r"[−-]\s*$", message[: match.start()]) or _HINT.search(
        message[: match.start()] + " " + message[match.end() :]
    ):
        raise InvalidRange
    start, end = map(_ms, match.groups())
    if not 0 <= start < end <= min(3_600_000, start + (300_000 if transcript else 120_000)):
        raise InvalidRange
    return start, end


@dataclass(frozen=True, slots=True)
class Playback:
    """Explicit milliseconds take precedence. A cursor is local to a video page."""

    interval: tuple[int, int] | None = None
    anchor_ms: int | None = None

    @classmethod
    def parse(cls, message, context, vid, *, transcript=False, feedback=False, current=None, required=False):
        interval = bounds(message, transcript=transcript, feedback=feedback)
        if interval:
            return cls(interval=interval)
        if current is None:
            current = CURRENT.search(message)
        if current:
            anchor = context.get("playbackMs")
            if context.get("videoId") != vid or not anchor:
                raise MissingCursor
            return cls(anchor_ms=anchor)
        if required:
            raise InvalidRange
        return cls()

    async def resolve(self, svc, principal, vid, version):
        if self.anchor_ms is not None:
            from .analysis import current_window

            return await current_window(svc, principal, vid, self.anchor_ms, version)
        start, end = self.interval or (None, None)
        return start, end, version


class MissingCursor(InvalidRange):
    """The page has no usable cursor for this video."""
