"""Separate what the creator wants to write from the material it should be based on."""

import re
from dataclasses import dataclass

from .contracts import AgentError, Task
from .feedback import scope
from .feedback.workflow import _range

_KINDS = {"评论": "COMMENT", "弹幕": "DANMAKU"}
_KIND = r"(?:智能)?(?:评论|弹幕)"
_DIGITS = r"[0-9０-９零一二两三四五六七八九十百千万负点+＋\-−－.．~～至到/]+"
_AMOUNT = rf"{_DIGITS}(?:\s+{_DIGITS})*"
_LIST = (
    rf"{_KIND}(?:\s*(?:草稿\s*)?(?:(?:和|与|及|、|/|以及|还是|或)\s*(?:{_AMOUNT}\s*条\s*)?"
    rf"|[，,]\s*{_AMOUNT}\s*条\s*){_KIND})*"
)
_OUTPUT = re.compile(
    rf"(?P<target>{_LIST})(?=\s*草稿)|"
    rf"(?:生成|写|拟|起草|发送|准备|发布|发[一两几0-9]+条)[^，,。；;！？!?]{{0,24}}?(?P<action>{_LIST})|"
    rf"(?P<smart>智能(?:评论|弹幕))"
)
# A count can modify the output across a video label ("两条视频1002的评论").
# Never skip arbitrary text here: it can name a counted feedback source.
_VIDEO = r"视频\s*(?:(?:ID|编号|序号|号)\s*)?(?:[:：=#为]\s*)?[0-9]+\s*(?:的\s*)?"
# Capture alternatives as a single invalid amount, never just the first or last number.
_EITHER = r"(?:(?:条\s*)?(?:或者?|还是)|条\s*[、~～至到-])"
_REQUESTED = rf"({_AMOUNT}(?:\s*{_EITHER}\s*{_AMOUNT})?)\s*条"
_COUNT = re.compile(rf"{_REQUESTED}\s*(?:{_VIDEO})?$", re.IGNORECASE)
_AFTER = re.compile(rf"\s*(?:草稿\s*)?(?:[，,]\s*)?{_REQUESTED}")
_NUMBERS = dict(zip("一二三四五六七八九十", range(1, 11))) | {"两": 2}
_FEEDBACK = re.compile(r"反馈|吐槽|意见|观众(?:问题|提问)")
_NO_FEEDBACK = re.compile(
    rf"(?:不(?:用|要)?|{scope.PROHIBIT}|排除|忽略)(?:看|参考|结合|分析|读取|使用|根据|用)?(?:观众)?(?:反馈|吐槽|意见)"
)
_NO_DRAFT = re.compile(
    rf"(?:不(?:要|用|必)?|无需|{scope.PROHIBIT})(?:再)?(?:[给为]视频\d+|帮我)?(?:写|生成|准备|拟|起草)"
)
_SOURCES = {"COMMENT": re.compile("评论|热评|留言"), "DANMAKU": re.compile("弹幕")}


def _quantity(raw: str) -> int:
    # A malformed number must never fall through to a suffix or the default.
    if re.fullmatch(r"[1-9]|10", raw):
        return int(raw)
    return _NUMBERS.get(raw, 0)


@dataclass(frozen=True)
class Draft:
    kind: str | None
    material: str
    count: int | None

    def conditions(self, task: Task, vid: str) -> dict | None:
        """Freeze the permitted export before any media or model call."""
        if not self.kind or _NO_DRAFT.search(self.material):
            return None
        selection = scope.parse(self.material)
        if selection.conflict or "VIDEO" in selection.excluded:
            return None
        # Video is required for every draft. A bare exclusion like “不要读评论”
        # does not grant a request to fetch the other source by default.
        material = _NO_FEEDBACK.sub("", self.material)
        driven = bool(_FEEDBACK.search(material)) or any(
            _SOURCES[source].search(material) for source in selection.sources
        )
        if driven and material != self.material:
            return None
        result = {"kind": self.kind, "feedback": driven}
        if self.count is not None:
            if not 1 <= self.count <= 10:
                return None
            result["item_count"] = self.count
        if driven:
            try:
                result["feedback_request"] = _range(task, self.material, vid, selection=selection)
            except AgentError as exc:
                if exc.code not in {"INVALID_REQUEST", "INVALID_ANALYSIS_RANGE"}:
                    raise
                return None
        return result


def parse(message: str) -> Draft:
    """Mask quoted examples and remove only output nouns, preserving dates and exclusions."""
    text = scope.unquoted(message)
    kinds, counts = set(), set()
    pieces = []
    previous = 0
    for match in _OUTPUT.finditer(text):
        start, end = match.span(match.lastgroup)
        kinds.update(re.findall("评论|弹幕", text[start:end]))
        # A count on either side of the video label must agree with any suffix.
        left = start
        while count := _COUNT.search(text, 0, left):
            counts.add(_quantity(count[1]))
            left = count.start()
        if count := _AFTER.match(text, end):
            counts.add(_quantity(count[1]))
        pieces.append(text[previous:start])
        previous = end
    pieces.append(text[previous:])
    kind = _KINDS[kinds.pop()] if len(kinds) == 1 else None
    count = counts.pop() if len(counts) == 1 else 0 if counts else None
    return Draft(kind, " ".join(pieces), count)


def draft_conditions(task: Task, message: str, vid: str) -> dict | None:
    return parse(message).conditions(task, vid)
