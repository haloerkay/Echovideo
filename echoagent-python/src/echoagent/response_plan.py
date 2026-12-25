"""Classify ordinary follow-ups and derive bounded output guidance without storing user text."""

import re
from dataclasses import dataclass

from .feedback.scope import unquoted

_INHERIT = re.compile(r"同样的?要求|按刚才的格式|还按这个格式")
_CODE = re.compile(r"[\x60][^\x60]*[\x60]")
_NEGATED = re.compile(r"(?:不要|不用|无需|不必|别再?|并非|不是|不能只|不需要)[^，,。；;！？!?\n]*")
_NUM = r"([一二两三四五六七八九十]|[1-9][0-9]?)"
_SENTENCES = re.compile(
    r"(?<!至少)(?<!不少于|超过了|不低于)(?<![0-9一二两三四五六七八九十])"
    + _NUM
    + r"\s*句(?:话)?(?!话|以[上]|左右|台词|诗)"
)
_ITEMS = re.compile(r"(?:列出|给出|分成|给我|分|列)" + _NUM + r"\s*(?:条|点|项|组)")
_CHARS = re.compile(
    r"(?:不超过|最多|限制在|控制在)\s*([1-9][0-9]{0,3})\s*个?字|(?<![0-9])([1-9][0-9]{0,3})\s*字(?:以内|之内)"
)
_LIMIT = re.compile(r"(?:不超过|最多|至多|限制在|控制在)\s*[一二两三四五六七八九十0-9]+\s*句|句话?以内")


def instructions(text):
    return _NEGATED.sub(" ", _CODE.sub(" ", unquoted(text))).strip()


def inherits(text):
    return bool(_INHERIT.search(instructions(text)))


def number(regex, text):
    matches = list(regex.finditer(text))
    if len(matches) != 1:
        return 0
    raw = next(v for v in matches[0].groups() if v)
    return int(raw) if raw.isascii() else "一二三四五六七八九十".index(raw.replace("两", "二")) + 1


@dataclass(frozen=True)
class Plan:
    need: str
    source: str
    characters: int
    sentences: int
    items: int
    at_most: bool

    def directive(self):
        parts = []
        if self.characters:
            parts.append(f"正文不超过{self.characters}字。")
        if self.sentences:
            parts.append(f"全文{'最多' if self.at_most else '恰好'}{self.sentences}句。")
        if self.items:
            parts.append(f"分成{self.items}项回答。")
        if self.need == "EXAMPLE":
            parts.append("请给出与上轮不同的新例子。")
        return "".join(parts)

    def outcome(self, text):
        # Like ResponsePlan.outcome, formatting is observational. Never truncate or rebill.
        visible = re.sub(r"\[([^\]\n]+)\]\([^)]+\)", r"\1", text)
        visible = re.sub(r"(?m)^#{1,6}\s+|\*\*|__|~~~|\x60+|\s+", "", visible)
        sentences = sum(
            bool(piece.strip("”’」』")) for piece in re.split(r"[。！？!?]+|(?<!\d)\.(?!\d)", visible)
        )
        exceeds = (
            self.characters
            and len(visible) > self.characters
            or self.sentences
            and (sentences > self.sentences if self.at_most else sentences != self.sentences)
        )
        result = (
            "MISMATCH"
            if exceeds
            else "REVIEW"
            if self.items
            else "MATCH"
            if self.sentences or self.characters
            else "UNSPECIFIED"
        )
        return dict(
            need=self.need,
            source=self.source,
            characters=self.characters,
            sentences=self.sentences,
            items=self.items,
            atMost=self.at_most,
            visibleCharacters=len(visible),
            visibleSentences=sentences,
            constraintResult=result,
        )


def build(query, need, previous=None):
    def limits(text):
        return number(_CHARS, text), number(_SENTENCES, text), number(_ITEMS, text)

    text = instructions(query)
    values = limits(text)
    source = "USER" if any(values) else "DEFAULT"
    if previous and not any(values) and _INHERIT.search(text):
        text = instructions(previous)
        values = limits(text)
        if any(values):
            source = "CONTINUATION"
    return Plan(need, source, *values, bool(values[1] and _LIMIT.search(text)))
