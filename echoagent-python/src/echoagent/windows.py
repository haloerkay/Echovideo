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
_FULL = re.compile(
    r"(?:全部|所有)\s*(?:历史|时期|时间|周期|过程|范围)|不限(?:制)?(?:天数|日期|时间|日子)|全量|全周期|历史以来|从头到现在"
)
# “评论弹幕全部一起带着” quantifies sources. Only an unqualified “全部”
# or a direct request for retained history can remove the collection bound.
_ALL_RETAINED = re.compile(r"在(?:全部|所有)的|(?:全部|所有)(?=\s*(?:留存|[，,。！？!?]|$))")
PERIOD = re.compile(
    r"(?:最近|近|过去)\s*(?:这\s*)?(\d+|[一二两三四五六七八九十]{1,3}|半)\s*(?:个)?(天|周|月)"
)
_MEASURE = r"[个条次份篇期支遍点分秒位名类项种组批版段句则百千万亿十两]"
_WEEK = re.compile(rf"(?:这|本)(?:周|礼拜)(?!\s*(?:末|[0-9一二三四五六日天](?!\s*(?:共|{_MEASURE}))))")
_PUBLICATION = re.compile(
    r"(?:刚刚?)?(?:发(?:布|出(?:来)?)?|上线|上传|投稿)(?:视频)?(?:之后|以后|后|起)?[的\s]*"
    r"(?:头|最初|前|首)\s*([0-9零〇一二两三四五六七八九十百千万几多半]+)\s*天"
)
_VAGUE_PUBLICATION = re.compile(
    r"(?:刚刚?发|发布|发出(?:来)?|上线|上传|投稿)(?:之后|以后|以来|后)?[的\s]*"
    r"(?:那(?:几天|段时间|会儿?|阵子?|个时候)|起初|早期)"
)
_NUMBERS = {k: i for i, k in enumerate("零一二三四五六七八九")}
_NUMBERS["两"] = 2
# Consume the whole day expression. An unsupported prefix such as 大大前天
# must not leave an otherwise valid 前天 or 大前天 suffix to query.
RELATIVE_DAY = r"(?<![大前])(?:[大前]\s*)*(?:昨天|前天|今天)"
DAY_OFFSETS = {"今天": 0, "昨天": 1, "前天": 2, "大前天": 3}
# Collection windows are positive intervals. Never interpret an excluded
# endpoint as the requested day, or a negated "全部历史" as an opt-in.
_TIME_BOUND = (
    rf"(?:{_DATE}|{RELATIVE_DAY}|{PERIOD.pattern}|{_WEEK.pattern}|{_FULL.pattern}|{_ALL_RETAINED.pattern})"
)
EXCLUDED_TIME = re.compile(
    r"(?:排除掉?|除去|除了?|去掉|剔除|跳过|忽略|扣除|"
    r"(?:不要|不用|无需|不必|不需要|(?<!分)别|不)(?:再)?(?:包?含|包括|算上?|统计|计入|查(?:询)?|看|选|用|是|在)?)"
    rf"\s*{_TIME_BOUND}|{_TIME_BOUND}\s*(?:除外|[之以][外前后]|不算|不计入|不要|排除)"
)
# Shared by time binding and source exclusions. A playback timestamp,
# video id or score must not be reinterpreted as a short business date.
_NUM = r"(?:[0-9]{1,2}|[零〇一二两三四五六七八九十]{1,3})"
_MONTH_DAY = rf"{_NUM}\s*月\s*{_NUM}"
_WEEK_DAY = (
    rf"(?:本|这)(?:周|礼拜)\s*(?:(?:周|星期|礼拜)\s*)?"
    rf"([一二三四五六日天])(?!\s*(?:[共一二三四五六日天末]|{_MEASURE}))"
)
_WEEKDAY = re.compile(_WEEK_DAY)
# The yearless spellings are admitted only in calendar contexts. ISO dates
# and numeric version strings must stay intact across repeated normalization.
_SHORT = r"(?<![0-9a-zA-Z./-])([0-9]{1,2})(?:/([0-9]{1,2})|-([0-9]{2}))(?![0-9a-zA-Z./%元分秒倍万亿-])"
_DAY = re.compile(
    rf"(?<![0-9零〇一二两三四五六七八九十年])(?:([0-9]{{4}})\s*年\s*)?({_NUM})\s*月\s*({_NUM})\s*[日号]"
)
_SPOKEN_RANGE = re.compile(
    rf"(?<![0-9零〇一二两三四五六七八九十年])({_NUM})\s*月\s*({_NUM})\s*[号日]?{_TO}"
    rf"(?:({_NUM})\s*月\s*({_NUM})\s*[号日]?|({_NUM})\s*[号日])(?![0-9零〇一二两三四五六七八九十])"
)
_DOT_RANGE = re.compile(
    rf"(?<![0-9a-zA-Z./-])([0-9]{{1,2}})\.([0-9]{{1,2}}){_TO}"
    r"([0-9]{1,2})\.([0-9]{1,2})(?![0-9a-zA-Z./%元分秒倍万亿-])"
)
SHORT_DAY = rf"(?:{_MONTH_DAY}\s*[日号]|{_WEEK_DAY}|{_SHORT})"
# Source exclusions operate on whitespace-compacted text. Recognize a whole
# interval before consuming a single endpoint, including YYYY-MM-DD HH:MM.
_SOURCE_DAY = (
    rf"(?:[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}(?:T?[0-9]{{2}}:[0-9]{{2}}(?::[0-9]{{2}})?)?"
    rf"|{_DAY.pattern}|{RELATIVE_DAY}|{_WEEK_DAY}|{_SHORT})"
)
SOURCE_TIME = (
    rf"(?>{_FULL.pattern}|{_SPOKEN_RANGE.pattern}|{_DOT_RANGE.pattern}|{_SOURCE_DAY}(?:{_TO}{_SOURCE_DAY})?)"
)
UNRESOLVED = re.compile(
    r"明天|后天|本月|这个月|上月|下月|下周|上周|这周|本周|近几天|前几天|最近|过去|上个?月|(?:周|星期|礼拜)[一二三四五六日天末]"
    r"|[零〇一二两三四五六七八九十0-9]+\s*[年月日号]|\d{1,4}[/.]\d{1,2}[/.]\d{1,2}"
    r"|昨晚|前晚|昨夜|今早|今晚|昨晨|早晨|凌晨|上午|中午|下午|傍晚|晚上|早上|今年|去年|前年|明年|上礼拜|下礼拜|周末"
    r"|午后|清晨|半夜|深夜|午夜|正午|夜里|夜间|夜晚|白天|晚间|早间|[上下]半天|[早晚]高峰|[0-9一二两三四五六七八九十]\s*时"
    r"|这几天|这些天|前些天|早些时候|近期|近来|前一?阵子|(?:前|前一|这|近)段时间|月底|月初"
    r"|(?:前|这|头|首|最初)\s*[0-9一二两三四五六七八九十几]+\s*天|[0-9一二两三四五六七八九十]+\s*天前"
)
_PARTIAL_DATE = re.compile(r"(?<![0-9])(?:[0-9]{4}\s*[-/.]\s*[0-9]|[0-9]{1,2}[./-][0-9]{1,2}(?![0-9秒分]))")


def anchor(task):
    return (task.requested_at or datetime.now(UTC)).astimezone(SHANGHAI).replace(microsecond=0, tzinfo=None)


def proposal_days(text):
    """Normalize whole spoken days for plan-v1 only. Legacy date policy stays frozen."""
    text = re.sub(r"昨(?:日|儿个?)", "昨天", text)
    # Avoid suffix matches in incomplete expressions such as “大大前日” or “目前日期”.
    return re.sub(r"(?<![前大目当提])(大?)前日(?!期)", r"\1前天", text)


def normalize(text, today):
    """Normalize before admission into both the native and deterministic paths."""

    def day(month, number, year=None):
        m, d = _number(month), _number(number)
        y = int(year) if year else today.year - int((m, d) > (today.month, today.day))
        # Keep invalid dates invalid. The range or metric validator rejects
        # the resulting ISO spelling, including non-leap February 29.
        return f"{y:04d}-{m:02d}-{d:02d}"

    def span(m):
        start_month, start_day, month, number, last_day = m.groups()
        return day(start_month, start_day) + "到" + day(month or start_month, number or last_day)

    def weekday(m):
        offset = today.weekday() - min(6, "一二三四五六日天".index(m[1]))
        return (today - offset * DAY).isoformat() if offset > 0 else m[0]

    text = _SPOKEN_RANGE.sub(span, text)
    text = _DAY.sub(lambda m: day(m[2], m[3], m[1]), text)
    text = _DOT_RANGE.sub(lambda m: day(m[1], m[2]) + "到" + day(m[3], m[4]), text)
    text = re.sub(_SHORT, lambda m: day(m[1], m[2] or m[3]), text)
    return _WEEKDAY.sub(weekday, text)


def freeze_relative(text, selected_at, *, overridden):
    """Carry a single accepted rolling window across a title clarification."""
    if not selected_at:
        return text
    period = PERIOD.search(text) or _WEEK.search(text)
    if not period:
        return text
    try:
        span = parse(text, datetime.fromisoformat(selected_at))
    except AgentError:
        # Invalid and competing expressions still belong to the route validator.
        return text
    if not span:
        return text
    value = "" if overridden else "至".join(stamp.isoformat() for stamp in span)
    return text[: period.start()] + value + text[period.end() :]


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


def publication_requested(text):
    return bool(_PUBLICATION.search(text) or _VAGUE_PUBLICATION.search(text))


def publication_span(text, published_at, now):
    """Bind first N days to an authorized publication instant, never to local midnight."""
    if _VAGUE_PUBLICATION.search(text):
        raise AgentError("INVALID_ANALYSIS_RANGE")
    match = _PUBLICATION.search(text)
    if not match:
        return None
    rest = text[: match.start()] + " " + text[match.end() :]
    if (
        not published_at
        or _PUBLICATION.search(rest)
        or re.search(
            r"(?:不(?:要|用|是)?|别|无需|排除|跳过|去掉|忽略)(?:看|查|分析|包含|统计)?\s*$",
            text[: match.start()],
        )
        or re.match(r"\s*(?:除外|[以之][前后]|不要|排除)", text[match.end() :])
    ):
        raise AgentError("INVALID_ANALYSIS_RANGE")
    try:
        days = _number(match[1])
        stamp = datetime.fromisoformat(published_at) if isinstance(published_at, str) else published_at
        if not 1 <= days <= 30 or not isinstance(stamp, datetime) or stamp.tzinfo is None:
            raise ValueError
        start = stamp.astimezone(SHANGHAI).replace(tzinfo=None, microsecond=0)
        span = validate(start, start + days * DAY, now)
        rest = normalize(proposal_days(rest), now.date())
        other = parse(rest, now)
        if other is None and (re.search(RELATIVE_DAY, rest) or re.search(_DATE, rest)):
            raise ValueError
        if other is not None and other != span:
            raise ValueError
        return span
    except (ValueError, OverflowError) as exc:
        raise AgentError("INVALID_ANALYSIS_RANGE") from exc


def parse(text, now):
    """Return a concrete range, or None for a simple single-day or unqualified request."""
    try:
        return _parse(text, now)
    except (OverflowError, ValueError) as exc:
        raise AgentError("INVALID_ANALYSIS_RANGE") from exc


def _parse(text, now):
    today = now.replace(hour=0, minute=0, second=0)
    dates = re.findall(_DATE, text)
    recent = list(PERIOD.finditer(text))
    # The only supported subtraction is a rolling period ending at midnight.
    bounds = re.sub(r"不包?含今天", "", text) if recent else text
    if EXCLUDED_TIME.search(bounds):
        raise ValueError
    relative = re.findall(RELATIVE_DAY, bounds)
    if any(raw not in DAY_OFFSETS for raw in relative):
        raise ValueError
    week = _WEEK.search(text)
    full = _FULL.search(text)
    unparsed = PERIOD.sub("", text)
    unparsed = _WEEK.sub("", unparsed)
    residue = re.sub(_DATE, " ", unparsed)
    if UNRESOLVED.search(residue):
        raise ValueError
    if _PARTIAL_DATE.search(residue) or re.search(r"[0-9]\s*[:：]\s*[0-9]", text):
        from .video.playback import without_ranges

        rest = without_ranges(_SPAN.sub(" ", unparsed))
        if re.search(r"[0-9]\s*[:：]\s*[0-9]", rest) or _PARTIAL_DATE.search(re.sub(_DATE, " ", rest)):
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
            if len(dates) != 2:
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
    if not (dates or relative) and _ALL_RETAINED.search(text):
        return ALL, now
    return None
