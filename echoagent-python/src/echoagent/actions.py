"""Disambiguate requested deliverables separately from feedback material."""

import re

from . import interaction, query
from .feedback.scope import PROHIBIT, restore_quotes, unquoted

_DENY = (
    rf"(?:不要|不用|无需|不需要|不想要?|不希望|不必|不许|不准|禁止|请勿|取消|{PROHIBIT}|不)"
    r"(?:再|去|自动|花钱|费时|专门|额外|给我|为我|帮我|替我|帮忙){0,3}"
)
_REPORT_ACTION = r"(?:生成|制作|输出|导出|做|写|出)"
_REPORT = r"(?:HTML|完整|大)?(?:评论|弹幕|观众反馈|反馈)?(?:报告|简报|报表|网页|复盘)"
_NO_REPORT = re.compile(
    rf"{_DENY}{_REPORT_ACTION}?(?:一?份|任何)?{_REPORT}"
    rf"|(?:^|(?<=[，,。;；])){_REPORT}(?:也|就)?{_DENY}{_REPORT_ACTION}了?",
    re.I,
)
_OUTPUT = r"(?:评论|弹幕)(?!分析|报告|反馈|总结|数)(?:草稿)?"
_NO_WRITE = re.compile(
    rf"{_DENY}(发送?|发布|写|起草|生成|准备|拟)(?:一条|几条|一个|任何)?"
    rf"({_OUTPUT}(?:(?:和|与|或|、|以及){_OUTPUT})?)"
)
_DELETE = r"(?:删(?:除|掉)?|清空)"
_POST = r"(?:评论|弹幕|差评|留言)"
_UNSUPPORTED = re.compile(
    rf"{_DELETE}(?:这条|那条|这些|那些|全部|所有)?(?:违规|恶意|负面)?的?{_POST}"
    rf"|{_POST}(?:全部|全都|都|一并)?{_DELETE}"
    r"|拉黑|批量发布|发私信|私信(?:他|她|用户)"
)
_QUESTION = "请说明希望执行的一项操作，以及是否需要报告或草稿。"
_AMBIGUOUS = re.compile(r"(?:并非|不是|不要说)" + _DENY)
_CANCEL = re.compile(
    r"[，。；！？,;!?](?:请|先|还是)?(?:算了|取消(?:生成|制作|准备)?|算了不用|不用|不要)"
    r"(?:了|吧)?[。！!]*$"
)
_FORBIDDEN = re.compile(
    _DENY
    + r"(?:[给为]?视频[0-9]+的?)?(?:"
    + r"(?:写|起草|生成|发送|发布|准备|拟|导出|出|做)[^，。；！？,;]{0,24}(?:评论|弹幕|草稿|报告)"
    + r"|(?:任何)?(?:评论|弹幕)?草稿)"
)
_COUNT = r"(?:弹幕(?:总?数|量|有多少|有几条)|(?:多少|几)条?弹幕)"
_NO_COUNT = re.compile(
    rf"{_DENY}(?:统计|查询|查|知道)(?:视频\d+[，,]?)?[^，,。；;]{{0,16}}{_COUNT}"
    rf"|{_COUNT}(?:也|就)?{_DENY}(?:统计|查询|查)"
)


def reduce_actions(text: str):
    """Return an execution-only phrase or a host clarification. Never edit the admitted request."""
    marker = "\ufffc"
    masked = unquoted(text, marker)
    if marker in text or _AMBIGUOUS.search(masked):
        return query.clarify(_QUESTION)
    if _UNSUPPORTED.search(masked):
        return query.clarify("不能执行删除、拉黑、私信或批量发布。请单独说明只读任务或草稿需求。")
    without_reports = _NO_REPORT.sub("", masked)
    remaining = _NO_WRITE.sub("", without_reports)
    # Only compact for refusal checks. Rewriting spaces in the execution text
    # could combine separate identifiers or distort timestamps.
    compact = re.sub(r"[\s\u200b-\u200f\ufeff]", "", remaining)
    if (
        _FORBIDDEN.search(compact)
        or _NO_COUNT.search(compact)
        or (_CANCEL.search(compact) and re.search("草稿|报告|评论|弹幕|反馈|画面", compact))
    ):
        return query.clarify(_QUESTION)
    if remaining == masked:
        return text
    # Refusing publication still permits draft preview. Refusing preparation
    # itself cannot be resolved by preferring the first positive clause.
    if without_reports != masked and re.search("报告|简报|报表", remaining):
        return query.clarify(_QUESTION)
    if interaction.matches(remaining) and any(
        action not in {"发", "发送", "发布"} and kind in remaining
        for action, outputs in _NO_WRITE.findall(without_reports)
        for kind in re.findall("评论|弹幕", outputs)
    ):
        return query.clarify(_QUESTION)
    remaining = re.sub(r"[，,。；;！!?？ ]+(?:也|但|并且|同时|然后|顺便)?[。！？! ]*$", "", remaining)
    remaining = remaining.strip(" ，,。；;！!?？")
    if not re.search("弹幕|评论|反馈|热评|留言|内容|画面|镜头|剧情|转写|概括|草稿", remaining):
        return query.clarify(_QUESTION)
    return restore_quotes(text, remaining, marker) or query.clarify(_QUESTION)
