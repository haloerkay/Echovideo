"""Typed playback and collection references. No media or snapshot reads in shadow."""

import re
from datetime import datetime, timedelta

from . import actions, query, windows
from .contracts import AgentError
from .feedback import scope
from .video.materials import valid_facts
from .video.playback import _PAIRS

FULL = re.compile("全片|整部|完整视频|整(?:段|条)视频")
FULL_SPEECH = re.compile("整段的?(?:语音|音频)?(?:转写|字幕|逐字稿|对白)")
_NO_VISUAL = re.compile(rf"{scope._NEGATIVE}(?:视频)?(?:画面|镜头|图像)(?!的?(?:字幕|转写|文字))")
SAME_INTERVAL = re.compile(r"(?:同一(?:个)?|相同|刚(?:才)?那个|上一个)(?:区间|片段)")
SAME_DAY = re.compile(r"同(?:一)?(?:天|日期)")
POSITION = re.compile(r"片[头尾段]|开[头场]|结尾|末尾|画面|镜头|场景|播放|位置")
UNBOUND_DURATION = re.compile(r"小时|钟头|分钟|[0-9一二两三四五六七八九十半]刻钟|点\s*(?:之|以)?[前后]")
_DENIAL = re.compile(actions._DENY)
_NEGATIVE = re.compile(rf"(?:{actions._DENY}(?:看|分析|用|参考|结合|读取)?|排除|跳过)(?:从|播放区间)?$")
_OUTSIDE = re.compile(r"^(?:的)?(?:片段|画面)?(?:以外|之外|除外|不要|不看|跳过)")
_SECONDS = re.compile(r"(?<![零〇一二两三四五六七八九十百千万点负\d])([零一二两三四五六七八九十]+)(?=秒)")


def spoken_seconds(text):
    """Normalize only complete Chinese integer tokens immediately before 秒."""

    def convert(match):
        raw = match[1]
        # Do not coerce malformed amounts or mixed numerals to zero.
        # Calendar fields cap their Chinese tens digit at 三. Playback
        # positions have a separate duration limit applied after conversion.
        if re.fullmatch("[一二三四五六七八九]十[一二三四五六七八九]?", raw):
            value = windows._number(raw[0]) * 10 + windows._number(raw[2:])
        else:
            value = windows._number(raw)
        return str(value) if value or raw == "零" else raw

    return _SECONDS.sub(convert, text)


def speech_only(text):
    """An explicit opt-out of frames permits only speech, never the reverse."""
    remaining = _NO_VISUAL.sub("", re.sub(r"\s+", "", text))
    return not (_DENIAL.search(remaining) or re.search("排除|忽略|跳过|画面|镜头|屏幕|图像", remaining))


def excluded_position(text):
    """An excluded interval cannot be rebound as an inclusive request."""
    compact = re.sub(r"\s+", "", text)
    return any(
        _NEGATIVE.search(compact[: m.start()]) or _OUTSIDE.search(compact[m.end() :])
        for expression in (*_PAIRS, FULL, SAME_INTERVAL)
        for m in expression.finditer(compact)
    )


def unresolved_exclusion(text):
    """A negative source clause must be accounted for by the source parser."""
    compact = re.sub(r"\s+", "", scope.unquoted(text))
    selected = scope.parse(compact)
    previous = 0
    for group, start, end in scope._groups(compact):
        clause = scope._BREAK.split(compact[previous:start])[-1]
        previous = end
        if _DENIAL.search(clause) and not group.issubset(selected.excluded):
            # Time exclusions are applied by the independently checked wall clock.
            if not re.fullmatch(r".*不包?含今天的?", clause):
                return True
    return False


def previous_interval(task):
    vid = query.previous_video(task)
    if not vid:
        return None
    prior = task.previous
    media = [e["videoContent"] for e in prior["evidence"] if "videoContent" in e]
    if len(media) != 1 or not isinstance(media[0], dict):
        return None
    facts = media[0]
    start, end = facts.get("startMs"), facts.get("endMs")
    version = facts.get("sourceVersion")
    if (
        type(start) is not int
        or type(end) is not int
        or not 0 <= start < end <= min(3_600_000, start + 120_000)
        or (prior.get("draftPreviewHash") and (start, end) == (0, 1))
        or not isinstance(version, str)
        or not re.fullmatch("[a-f0-9]{64}", version)
        or prior.get("videoEvidence") != {"videoId": vid, "sourceVersion": version}
        or not valid_facts(
            facts, {"videoId": int(vid), "sourceVersion": version}, start, end, facts.get("model")
        )
    ):
        return None
    return start, end


def previous_day(task, vid):
    """An explicit same-day follow-up may change sources, never inherit a rolling span."""
    prior = task.previous
    if query.previous_video(task) != vid or len(prior["evidence"]) != 1:
        return None
    item = prior["evidence"][0]
    facts = item.get("feedback") or {}
    request = facts.get("request") or {}
    if (
        item["owner"].get("videoIds") != [int(vid)]
        or facts.get("jobId") != prior["runId"]
        or request.get("videoId") != int(vid)
        or request.get("sources") not in (["COMMENT"], ["DANMAKU"], ["COMMENT", "DANMAKU"])
    ):
        return None
    try:
        start, end = (datetime.fromisoformat(request[key]) for key in ("start", "end"))
        if (
            start.tzinfo
            or end.tzinfo
            or start.time() != datetime.min.time()
            or end - start != timedelta(days=1)
        ):
            return None
        windows.validate(start, end, windows.anchor(task))
    except (KeyError, TypeError, ValueError, AgentError):
        return None
    return start.date().isoformat()
