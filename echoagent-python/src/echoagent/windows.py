"""Bound Shanghai collection times independently from video playback positions."""

import re
from datetime import UTC, datetime, timedelta

from .business import SHANGHAI
from .contracts import AgentError

DAY = timedelta(days=1)
ALL = datetime(1970, 1, 1)
_DATE = r"(?<![0-9])\d{4}-\d{2}-\d{2}(?![0-9])"
_INSTANT = _DATE + r"[ T]\d{2}:\d{2}(?::\d{2})?"
_TO = r"\s*(?:到|至|~|～|〜|—|--|-)\s*"
_SPAN = re.compile(rf"({_INSTANT}){_TO}({_INSTANT})(?![:0-9.+-])")
_DAYS = re.compile(rf"({_DATE}){_TO}({_DATE})")
_FULL = re.compile(r"全部时间|不限时间|所有时间|全量|历史以来|从头到现在")
_RECENT = re.compile(
    r"(?:最近|近|过去)\s*(?:这\s*)?(\d+|[一二两三四五六七八九十]{1,3}|半)\s*(?:个)?(天|周|月)"
)
_WEEK = re.compile(r"(?:这|本)(?:周|礼拜)(?![一二三四五六日天末0-9])")
_NUMBERS = {k: i for i, k in enumerate("零一二三四五六七八九")}
_NUMBERS["两"] = 2
_RELATIVE = r"昨天|前天|今天"
_UNKNOWN = re.compile(
    r"明天|后天|本月|上月|下月|下周|上周|这周|本周|近几天|前几天|最近|过去|上个?月|(?:周|星期)[一二三四五六日天末]|[0-9]+[年月日号]|\d{1,4}[/.]\d{1,2}[/.]\d{1,2}"
)


def anchor(task):
    return (task.requested_at or datetime.now(UTC)).astimezone(SHANGHAI).replace(microsecond=0, tzinfo=None)


def normalize(text, today):
    """Resolve written Chinese dates, including a year boundary, before dispatch."""

    def replace(m):
        year, month, day = m.groups()
        y = int(year or today.year)
        if not year and (int(month), int(day)) > (today.month, today.day):
            y -= 1
        return f"{y:04d}-{int(month):02d}-{int(day):02d}"

    return re.sub(r"(?<![\d年])(?:(\d{4})\s*年\s*)?(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]", replace, text)


def _number(raw):
    if raw.isdecimal():
        return int(raw)
    if raw in _NUMBERS:
        return _NUMBERS[raw]
    if re.fullmatch("[一二三]?十[一二三四五六七八九]?", raw):
        left, right = raw.split("十")
        return _NUMBERS.get(left, 1) * 10 + _NUMBERS.get(right, 0)
    return 0


def validate(start, end, now, *, all_time=False):
    if not start < end <= now or (
        not all_time and (start.date() < now.date() - 30 * DAY or end - start > 30 * DAY)
    ):
        raise AgentError("INVALID_ANALYSIS_RANGE")
    return start, end


def parse(text, now):
    """Return a concrete range, or None for a simple single-day or unqualified request."""
    try:
        return _parse(text, now)
    except (OverflowError, ValueError) as exc:
        raise AgentError("INVALID_ANALYSIS_RANGE") from exc


def _parse(text, now):
    today = now.replace(hour=0, minute=0, second=0)
    dates = re.findall(_DATE, text)
    relative = re.findall(_RELATIVE, re.sub(r"不包?含今天", "", text))
    recent = list(_RECENT.finditer(text))
    week = _WEEK.search(text)
    full = _FULL.search(text)
    unparsed = _RECENT.sub("", text)
    unparsed = _WEEK.sub("", unparsed)
    if _UNKNOWN.search(re.sub(_DATE, "", unparsed)) or re.search(
        r"(?<![0-9])[0-9]{4}-[0-9]", re.sub(_DATE, "", text)
    ):
        raise ValueError
    if len(recent) + bool(week) + bool(full) + bool(dates or relative) > 1:
        raise ValueError
    if len(relative) > 1 or (relative and dates):
        raise ValueError
    if full:
        return ALL, now
    if recent:
        raw, unit = recent[0].groups()
        n = _number(raw)
        if unit == "月":
            n = 15 if raw == "半" else 30 if n == 1 else 0
        elif unit == "周":
            n *= 7
        if not 1 <= n <= 30:
            raise ValueError
        # TaskTimeText.completeSevenDays distinguishes “七天” from a rolling “一周”.
        complete = unit == "天" and raw in {"7", "七"}
        end = today if complete or re.search(r"完整(?:的)?(?:自然日|天)|不含今天|不包含今天", text) else now
        return validate(end - n * DAY, end, now)
    if week:
        return validate(today - today.weekday() * DAY, now, now)
    if dates:
        if m := _SPAN.search(text):
            from .video.playback import without_ranges

            if len(dates) != 2 or re.search(r"\d+:\d+", without_ranges(_SPAN.sub(" ", text))):
                raise ValueError
            start, end = (datetime.fromisoformat(x) for x in m.groups())
            return validate(start, end, now)
        if re.search(_DATE + r"[ T]\d+:", text):
            raise ValueError
        if len(dates) == 2 and _DAYS.search(text):
            start, last = (datetime.fromisoformat(x) for x in dates)
            return validate(start, last + DAY, now)
        if len(dates) != 1:
            raise ValueError
        if re.search(rf"{_DATE}\s*(?:以来|起至今|到现在|至今)", text):
            return validate(datetime.fromisoformat(dates[0]), now, now)
        if re.search(rf"(?:从|自|截至|截止到?|到|至)\s*{_DATE}|{_DATE}\s*(?:之后|之前|以前|以后|起)", text):
            raise ValueError
    if not (dates or relative) and re.search("全部|所有", text):
        return ALL, now
    return None
