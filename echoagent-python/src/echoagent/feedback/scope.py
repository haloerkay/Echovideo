"""Resolve written sources and visual requests before any feedback snapshot is read."""

import re
from dataclasses import dataclass

from ..windows import SOURCE_TIME

_TEXT = ("COMMENT", "DANMAKU")
_QUOTED = re.compile(r"""“[^”]*”|「[^」]*」|『[^』]*』|‘[^’]*’|《[^》]*》|"[^"]*"|'[^'\n]*'""")
_SOURCE = re.compile(
    r"(?P<COMMENT>评论区?|热评|留言)|(?P<DANMAKU>弹幕)"
    r"|(?P<VIDEO>视频(?:\d+)?的?(?:画面|内容)|画面|镜头|原片|原视频|片子"
    r"|视频(?=$|[，,。；;！？!?、和与及]|也看|不看|不要看|\d*第\d))"
)
_BREAK = re.compile(r"[，,。；;！？!?\n]|但是?|而是")
_JOIN = re.compile(r"(?:和|与|及|以及|、|或|跟|/|加上)?")
_VERB = (
    r"(?:查看|读取|分析|使用|统计|参考|根据|依据|结合|对照|考虑|纳入|计入|列入|包含|含|采集|查询|看|查|管|读|用"
    r"|算(?:进去|在内|上)?)"
)
# A lexical ending as in “分别分析” is not the command “别分析”.
PROHIBIT = r"(?<![分特区识类个差级性告辨])别"
_NEGATIVE = (
    rf"(?:(?:不是|不要|不用|不能|不必|不想|不需要|不准|无需|禁止|{PROHIBIT}|不)(?:再|去|额外|专门)*{_VERB}"
    r"|不要|不用|无需|排除掉?|去掉|剔除|跳过|略过|忽略|排掉)"
)
_TIME = (
    rf"(?:{SOURCE_TIME}|所有|全部|本周|这周|"
    r"(?:最近|过去|近)(?:这)?[0-9零一二两三四五六七八九十半]+个?[天周月]|\d{1,2}点)"
)
_MODIFIERS = rf"(?:任何|这段|这条|这期|本期|该|当前|视频\d*|的|{_TIME})*"
_EXCLUDE = re.compile(_NEGATIVE + _MODIFIERS + "$")
_TRAILING = re.compile(
    rf"(?:也|全部|全|都|一概|一律|统统|均|先|暂时|就){{0,3}}(?:{_NEGATIVE}|除外)[了吧啊]?(?=$|[，,。；;！？!?\n])"
)
_VISUAL_QUESTION = re.compile(
    r"(?:片头|片尾|镜头|画面|剧情).{0,24}(?:长啥样|长什么样|什么样|什么颜色|什么形状)"
)
_ONLY = re.compile(r"(?:只|仅|单)(?:想?看|要|用|读取|分析|依据|根据|参考|使用|查|读|统计|从)|仅限|限于")
_REQUEST = re.compile(_VERB + r"|加上|连同|带上|看着|讲讲|描述|根据|依据")
_ADD_VIDEO = re.compile(r"(?:参考|结合|连同|加上|带上|对照|看看)(?:该|这期|这条|当前|本期|这段|原)?$")
_SUPPLEMENT = re.compile(r"参考|结合|连同|加上|带上|对照")
_TEXT_ONLY = re.compile(r"(?:只|仅|限于|纯)(?:限|看|用|读|要|分析|参考|根据|使用)?(?:纯)?(?:文字|文本)")
_MENTION = re.compile(r"(?:提到|提及|吐槽|抱怨|说|反映|讨论|认为|觉得)[^，。！？]{0,10}$")
_AMBIGUOUS = re.compile(rf"(?:不是|并非|不要|不能|不需要)(?:不|别)|(?:{PROHIBIT}|不要|不用)只看")
_NO_FEEDBACK = re.compile(r"没(?:有)?(?:评论|弹幕|留言)(?:了)?(?:帮我|请)?(?:看|分析|讲讲)(?:视频)?画面")


@dataclass(frozen=True)
class Scope:
    sources: tuple[str, ...]
    visual: bool | None
    conflict: bool
    explicit: bool
    excluded: tuple[str, ...] = ()
    exclusion_only: bool = False
    visual_supplement: bool = False


def unquoted(message: str, marker=" ") -> str:
    """Titles and quoted audience text cannot select sources or collection dates."""
    return _QUOTED.sub(lambda _: marker, message)


def restore_quotes(original: str, masked: str, marker: str) -> str | None:
    """Reinsert literal spans only if the rewrite preserved every placeholder."""
    matches = list(_QUOTED.finditer(original))
    if not marker or marker in original or masked.count(marker) != len(matches):
        return None
    literals = iter(matches)
    return re.sub(re.escape(marker), lambda _: next(literals)[0], masked)


def collection_text(message: str) -> str:
    """An excluded source's qualifiers cannot widen or move the collection window."""
    text = unquoted(message)
    # Keep whitespace in datetime pairs. Mark excluded modifiers in the compact
    # string and map back to the source offsets for the wall-clock parser.
    positions = [i for i, c in enumerate(text) if not c.isspace()]
    simple = "".join(text[i] for i in positions)
    positions.append(len(text))
    spans = []
    last = 0
    for _, start, end in _groups(simple):
        prefix = _BREAK.split(simple[last:start])[-1]
        last = end
        neg = _EXCLUDE.search(prefix)
        if neg and not re.fullmatch(r"不包?含今天的?", neg[0]):
            spans.append((start - len(neg[0]), start))
        if suffix := _TRAILING.match(simple, end):
            if not neg and (qualifier := re.search(rf"{_TIME}的?$", prefix)):
                spans.append((start - len(qualifier[0]), start))
            # “全部” in “弹幕全部排除” quantifies the excluded source, not the date range.
            spans.append(suffix.span())
    for start, end in reversed(spans):
        text = text[: positions[start]] + " " + text[positions[end] :]
    return text


def _groups(text):
    """Group lists before applying prefixes or suffixes such as 评论和弹幕都不看."""
    start = end = 0
    members = set()
    for match in _SOURCE.finditer(text):
        gap = text[end : match.start()]
        if match[0] in ("视频", "片子") and not (
            _ADD_VIDEO.search(gap)
            or _ONLY.search(gap)
            or _EXCLUDE.search(gap)
            or _TRAILING.match(text, match.end())
            or (end and _JOIN.fullmatch(gap))
        ):
            # Identifying the video alone does not request frame analysis.
            continue
        if members and not _JOIN.fullmatch(gap):
            yield members, start, end
            members = set()
        if not members:
            start = match.start()
        members.add(match.lastgroup)
        end = match.end()
    if members:
        yield members, start, end


def parse(message: str, *, orthogonal=False) -> Scope:
    text = re.sub(r"\s+", "", unquoted(message))
    # "没评论帮我看画面" requests video. "是不是没人评论" still asks about comments.
    text = _NO_FEEDBACK.sub("只看画面", text)
    text = re.sub(r"(?<=天)不包?含今天", "", text)
    text = re.sub(r"不(?:只|仅|光)(?:是)?", "", text)
    positive, excluded, requested = set(), set(), set()
    if orthogonal and _TEXT_ONLY.search(text):
        excluded.add("VIDEO")
    supplement = False
    only = set()
    conflict = False
    previous = 0
    for members, start, end in _groups(text):
        prefix = _BREAK.split(text[previous:start])[-1]
        previous = end
        conflict |= bool(_AMBIGUOUS.search(prefix))
        if _EXCLUDE.search(prefix) or _TRAILING.match(text, end):
            excluded.update(members)
            continue
        if members == {"VIDEO"} and _MENTION.search(prefix):
            continue
        if orthogonal and members == {"VIDEO"} and _SUPPLEMENT.search(prefix):
            supplement = True
        if _ONLY.search(prefix):
            conflict |= bool(only and members != only)
            only.update(members)
            requested.update(members)
        elif _REQUEST.search(prefix):
            requested.update(members)
        positive.update(members)

    # A separate, explicit visual supplement does not widen a text source
    # restriction. Explicit prohibitions and competing text selections still win.
    if supplement and only and only.issubset(_TEXT):
        only.add("VIDEO")
    conflict |= bool(requested & excluded or (only and requested - only))
    selected = only or positive
    if "VIDEO" in excluded or (only and "VIDEO" not in only):
        visual = False
        conflict |= bool(_VISUAL_QUESTION.search(text) or (orthogonal and "VIDEO" in positive))
    elif "VIDEO" in selected:
        visual = True
    else:
        visual = None
    # A supplementary "参考画面" keeps both default text sources. A visual-only
    # instruction must never turn into a feedback request with default sources.
    written = selected.intersection(_TEXT)
    if not written and not only:
        if not visual or re.search("报告|反馈|观众|吐槽|建议", text) or excluded:
            written.update(_TEXT)
    sources = tuple(name for name in _TEXT if name in written and name not in excluded)
    conflict |= not sources and not visual
    return Scope(
        sources,
        visual,
        conflict,
        bool(only or excluded or visual),
        tuple(sorted(excluded)),
        bool(excluded and not positive),
        supplement and visual is True,
    )
