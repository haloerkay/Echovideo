"""Resolve written sources and visual requests before any feedback snapshot is read."""

import re
from dataclasses import dataclass

_TEXT = ("COMMENT", "DANMAKU")
_QUOTED = re.compile(r'“[^”]*”|「[^」]*」|『[^』]*』|‘[^’]*’|《[^》]*》|"[^"]*"')
_SOURCE = re.compile(
    r"(?P<COMMENT>评论区?|热评|留言)|(?P<DANMAKU>弹幕)"
    r"|(?P<VIDEO>视频(?:\d+)?的?(?:画面|内容)|画面|镜头|原片|原视频|片子"
    r"|视频(?=$|[，,。；;！？!?、和与及]|也看|不看|不要看|\d*第\d))"
)
_BREAK = re.compile(r"[，,。；;！？!?\n]|但是?|而是")
_JOIN = re.compile(r"(?:和|与|及|以及|、|或|跟|/|加上)?")
_VERB = r"(?:查看|读取|分析|使用|统计|参考|结合|对照|考虑|纳入|包含|采集|查询|看|查|管|读|用|算)"
_NEGATIVE = (
    rf"(?:(?:不是|不要|不用|不能|不必|不想|不需要|不准|无需|禁止|别|不)(?:再|去|额外|专门)*{_VERB}"
    r"|不要|不用|无需|排除|去掉|剔除|跳过|略过|忽略|排掉)"
)
_EXCLUDE = re.compile(
    _NEGATIVE + r"(?:任何|这段|这条|这期|本期|该|当前|视频\d*|所有|全部|的|昨天|今天|前天)*$"
)
_TRAILING = re.compile(r"(?:也|全?都)?(?:先|暂时|就)?" + _NEGATIVE + r"[了吧啊]?(?=$|[，,。；;！？!?\n])")
_ONLY = re.compile(r"(?:只|仅|单)(?:想?看|要|用|读取|分析|依据|根据|参考|使用|查|读|统计|从)|仅限|限于")
_REQUEST = re.compile(_VERB + r"|加上|连同|带上|看着|讲讲|描述|根据|依据")
_ADD_VIDEO = re.compile(r"(?:参考|结合|连同|加上|带上|对照|看看)(?:该|这期|这条|当前|本期|这段|原)?$")
_MENTION = re.compile(r"(?:提到|提及|吐槽|抱怨|说|反映|讨论|认为|觉得)[^，。！？]{0,10}$")
_AMBIGUOUS = re.compile(r"(?:不是|并非|不要|不能|不需要)(?:不|别)|(?:别|不要|不用)只看")
_NO_FEEDBACK = re.compile(r"没(?:有)?(?:评论|弹幕|留言)(?:了)?(?:帮我|请)?(?:看|分析|讲讲)(?:视频)?画面")


@dataclass(frozen=True)
class Scope:
    sources: tuple[str, ...]
    visual: bool | None
    conflict: bool
    explicit: bool
    excluded: tuple[str, ...] = ()
    exclusion_only: bool = False


def unquoted(message: str) -> str:
    """Titles and quoted audience text cannot select sources or collection dates."""
    return _QUOTED.sub(" ", message)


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


def parse(message: str) -> Scope:
    text = re.sub(r"\s+", "", unquoted(message))
    # "没评论帮我看画面" requests video. "是不是没人评论" still asks about comments.
    text = _NO_FEEDBACK.sub("只看画面", text)
    text = re.sub(r"不(?:只|仅|光)(?:是)?", "", text)
    positive, excluded, requested = set(), set(), set()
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
        if _ONLY.search(prefix):
            conflict |= bool(only and members != only)
            only.update(members)
            requested.update(members)
        elif _REQUEST.search(prefix):
            requested.update(members)
        positive.update(members)

    conflict |= bool(requested & excluded or (only and requested - only))
    selected = only or positive
    if "VIDEO" in excluded or (only and "VIDEO" not in only):
        visual = False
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
    )
