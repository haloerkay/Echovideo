"""A single exact selector on a feedback report. Only the authorized snapshot can seal it."""

import re
from dataclasses import dataclass
from hashlib import sha256
from typing import NamedTuple

from . import history
from .business import java_length
from .contracts import AgentError
from .feedback.reading import search_feedback
from .feedback.snapshot import compact

_SUBJECT = re.compile(
    r"请?(?:打开|查看|回读|回看|读取|调出|看看|在)?(?:视频[1-9][0-9]{0,18}的?)?"
    r"(?:刚才|刚刚|上次|上轮|上一轮|之前|上份|上一份|历史|这份|那份)的?"
    r"(?:视频[1-9][0-9]{0,18}的?)?(?:(?:评论和弹幕|评论|弹幕|观众)的?)?(?:反馈|分析)?"
    r"报告"
)
_TOPIC = re.compile(
    r"(?:第([1-9][0-9]{0,4}|[一二三四五六七八九十])个?主题|(?:主题)?(T[1-9][0-9]{0,5}))"
    r"(?:(?:下|中)?的?(?:原文|原话)?[：:]?([CD]:[1-9][0-9]{0,18}))?",
    re.ASCII | re.I,
)
_LITERAL = re.compile(r"(?:搜索|查找|搜一下|检索)\s*(?:关键词)?[：:]?\s*(.+)")
_QUOTES = {"'": "'", '"': '"', "‘": "’", "“": "”", "「": "」"}


class Selection(NamedTuple):
    index: int | None = None
    topic: str | None = None
    original: str | None = None
    query: str | None = None

    def arguments(self, facts):
        if self.query is not None:
            return {"query": self.query}
        topics = facts.get("topics") or []
        if not isinstance(topics, list) or any(
            not isinstance(t, dict) or not isinstance(t.get("id"), str) for t in topics
        ):
            return None
        ids = [t["id"] for t in topics]
        if len(set(ids)) != len(ids) or not all(history._TOPIC.fullmatch(i) for i in ids):
            return None
        if self.index is not None:
            if self.index >= len(topics):
                return None
            ident = ids[self.index]
        elif self.topic in ids:
            ident = self.topic
        else:
            return None
        if self.original:
            members = topics[ids.index(ident)].get("members")
            source = {"C": "COMMENT", "D": "DANMAKU"}[self.original[0]]
            if (
                source not in facts["request"]["sources"]
                or not isinstance(members, list)
                or members.count(self.original) != 1
            ):
                return None
            return dict(section="original_text", topic_id=ident, original_id=self.original, limit=4096)
        if self.index is not None:
            return dict(section="topics", offset=self.index, limit=1)
        return dict(section="topics", topic_id=ident, limit=1)


def requested(text):
    return "报告" in text and (
        bool(text.split("报告", 1)[1].strip(" ，,。！？!?"))
        or bool(re.search("搜索|查找|检索|原文|主题|关键词|['‘’]", text))
    )


def parse(text):
    """Do not silently discard a second selector, a new goal or a source/time restriction."""
    if java_length(text) > 300:
        return None
    text = text.strip().rstrip("。！？!?")
    # Keep literal spaces exactly, but allow spaces around a topic or keyword.
    head, sep, tail = text.partition("报告")
    if not sep or re.search(r"[0-9]\s+[0-9]", head):
        return None
    stem = re.sub(r"\s+", "", head) + sep
    if not _SUBJECT.fullmatch(stem) or stem.count("视频") > 1:
        return None
    tail = re.sub(r"^(?:中|里)?的?[，,：:]?\s*", "", tail.strip())
    if match := _LITERAL.fullmatch(tail):
        literal = match[1]
        if _QUOTES.get(literal[0]) != literal[-1]:
            return None
        term = literal[1:-1]
        if (
            not term
            or term.strip() != term
            or java_length(term) > 120
            or re.search(r"[\x00-\x1f]", term)
            or any(c in _QUOTES or c in _QUOTES.values() for c in term)
        ):
            return None
        return Selection(query=term)
    if re.search(r"[0-9]\s+[0-9]", tail):
        return None
    if match := _TOPIC.fullmatch(re.sub(r"\s+", "", tail)):
        ordinal, ident, original = match.groups()
        index = None
        if ordinal:
            index = int(ordinal) - 1 if ordinal.isdecimal() else "一二三四五六七八九十".index(ordinal)
        return Selection(index, ident and ident.upper(), original and original.upper())
    return None


def search_page(result, summary, query):
    """Expose only the direct matches, never thread context, author fields or extra search tools."""
    if (
        not isinstance(result, dict)
        or result.get("query") != query
        or result.get("match_method") != "LITERAL_TEXT"
        or result.get("reply_context_scope") != "NOT_SEARCHED"
        or result.get("context_only_matches") != 0
        or result.get("direct_text_matches") != result.get("matched_records")
    ):
        raise AgentError("INVALID_EVIDENCE")
    try:
        matches = [
            {k: item[k] for k in ("id", "text", "truncated", "match_excerpt")} for item in result["matches"]
        ]
    except (KeyError, TypeError):
        raise AgentError("INVALID_EVIDENCE") from None
    return {
        **{k: v for k, v in summary.items() if k != "content"},
        "section": "search_feedback",
        "direct_text_matches": result["direct_text_matches"],
        "matches": matches,
        "complete": result["complete"],
        "next_offset": result["next_offset"],
    }


def render(page):
    if page["section"] != "search_feedback":
        return history._render(page)
    title = history._title(page)
    hits = [f"历史快照正文命中 {page['direct_text_matches']} 条。"]
    hits.extend(f"{item['id']} · {item['match_excerpt']}" for item in page["matches"])
    if not page["complete"]:
        hits.append(f"仅展示前 {len(page['matches'])} 条。")
    return "\n".join([title, *hits])


def _digest(page):
    return sha256(compact(page)).digest()


@dataclass(frozen=True, slots=True)
class Proof:
    tool: str
    arguments: tuple
    summary: bytes
    page: bytes

    def verify(self, page, *, summary=False):
        if _digest(page) != (self.summary if summary else self.page):
            raise AgentError("INVALID_EVIDENCE")


def freeze(selection, facts, rows, generated, rid, eid, aid):
    """Compute both expected projections before dispatch, independent of all tool receipts."""
    args = selection.arguments(facts)
    if not args:
        return None
    source = facts, rows, generated, rid, eid, aid
    summary = history.project_result(*source)
    if selection.query is not None:
        tool = "search_feedback"
        result = search_feedback(rows, **args, include_context=False)
        page = search_page(result, summary, selection.query)
    else:
        tool = "read_result"
        if selection.original:
            units = [r for r in rows if r.id == selection.original]
            if len(units) != 1 or len(units[0].text) > args["limit"]:
                return None
        page = history.project_result(*source, **args)
    return Proof(tool, tuple(args.items()), _digest(summary), _digest(page))
