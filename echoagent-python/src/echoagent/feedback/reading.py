"""Bounded literal searches and quote projections over the caller's authorized snapshot."""

import re
from collections import Counter

from ..business import java_length
from ..contracts import AgentError
from .snapshot import Unit


def original(unit: Unit) -> dict:
    return {
        "id": unit.id,
        "text": unit.text,
        "source": unit.source,
        "playbackMs": unit.playbackMs,
        "likes": unit.likeCount,
        "createdAt": unit.createdAt.isoformat(),
        "authorNickname": unit.authorNickname,
        "reply": unit.reply or bool(unit.replyContext),
    }


def ranked(rows: list[Unit]) -> list[Unit]:
    return sorted(rows, key=lambda u: (u.likeCount is None, -(u.likeCount or 0), int(u.originalId)))


def original_text(rows: list[Unit], original_id: str, offset=0, limit=2048, *, members=None) -> dict:
    if type(limit) is not int or type(offset) is not int or not 1 <= limit <= 4096 or offset < 0:
        raise AgentError("INVALID_ARGUMENTS")
    unit = next((u for u in rows if u.id == original_id), None)
    if not unit or members is not None and original_id not in members:
        raise AgentError("RESULT_NOT_FOUND", 404)
    end = min(len(unit.text), offset + limit)
    return {
        "id": unit.id,
        "text": unit.text[offset:end],
        "next_offset": end,
        "complete": end == len(unit.text),
    }


def search_feedback(
    rows: list[Unit],
    query: str,
    offset=0,
    limit=10,
    *,
    include_context=True,
    exact_likes=None,
    top_liked=None,
    facts=None,
    members=None,
) -> dict:
    if (
        not isinstance(query, str)
        or not query.strip()
        or java_length(query) > 120
        or type(limit) is not int
        or not 1 <= limit <= 10
        or type(offset) is not int
        or not 0 <= offset <= 100000
        or exact_likes is not None
        and (type(exact_likes) is not int or not 0 <= exact_likes <= 2**63 - 1)
        or top_liked is not None
        and (type(top_liked) is not int or not 1 <= top_liked <= 10 or exact_likes is not None)
    ):
        raise AgentError("INVALID_ARGUMENTS")
    direct, context, matches, exact = [], [], [], []
    children, descendants = Counter(), Counter()
    lookup = {u.id: u for u in rows}
    literal = re.compile(re.escape(query.strip()), re.IGNORECASE)
    facts = facts or {}
    topics = {}
    for topic in facts.get("topics", []):
        for key in topic["members"]:
            topics.setdefault(key, topic["id"])
    if exact_likes is not None or top_liked is not None:
        include_context = False
    for unit in rows:
        chain = unit.ancestors
        if chain:
            children[chain[0]["id"]] += 1
            descendants.update(p["id"] for p in chain)
        if members is not None and unit.id not in members:
            continue
        if exact_likes is not None or top_liked is not None:
            if unit.source != "COMMENT" or unit.likeCount is None:
                continue
            if exact_likes is not None:
                if unit.likeCount != exact_likes:
                    continue
                exact.append(unit)
        if literal.search(unit.text):
            direct.append(unit)
        elif include_context and any(
            literal.search(p["text"]) for p in chain if not p.get("parentUnavailable")
        ):
            context.append(unit)
        else:
            continue
        matches.append(unit)
    fallback = not matches and len(exact) == 1
    if fallback:
        matches = exact
    if top_liked is not None:
        matches = direct = sorted(direct, key=lambda u: (-u.likeCount, u.id))[:top_liked]

    def preview(unit):
        is_comment = unit.source == "COMMENT"
        chain = unit.ancestors
        body = literal.search(unit.text)
        hit = body or next(
            (m for p in chain if not p.get("parentUnavailable") and (m := literal.search(p["text"]))), None
        )
        data = {
            **original(unit),
            "text": unit.text[:300],
            "truncated": len(unit.text) > 300,
            "match_source": "EXACT_LIKES_ONLY" if fallback else "TEXT" if body else "REPLY_CONTEXT_ONLY",
            "direct_reply_count": children[unit.originalId] if is_comment else 0,
            "thread_reply_count": descendants[unit.originalId] if is_comment else 0,
            "topic_id": topics.get(unit.id, "(未归入主题)"),
        }
        if "request" in facts:
            data["video_id"] = str(facts["request"]["videoId"])
        if hit and not fallback:
            data["match_excerpt"] = hit.string[max(0, hit.start() - 60) : hit.end() + 60]
        if not include_context and chain and not chain[0].get("parentUnavailable"):
            parent = lookup.get("C:" + chain[0]["id"])
            if parent:
                data["parent_id"] = parent.id
                data["parent_text"] = parent.text[:300]
                data["parent_truncated"] = len(parent.text) > 300
        return data

    end = min(len(matches), offset + limit)
    result = {
        "query": query,
        "matched_records": len(matches),
        "direct_text_matches": len(direct),
        "context_only_matches": len(context),
        "matches": [preview(u) for u in matches[offset:end]],
        "next_offset": end,
        "complete": end == len(matches),
        "coverage": "MATCHED_RECORDS_ONLY",
        "match_method": "LITERAL_TEXT_OR_REPLY_CONTEXT" if include_context else "LITERAL_TEXT",
        "reply_context_scope": "PARENT_CHAIN_ONLY" if include_context else "NOT_SEARCHED",
        "child_reply_presence": "NOT_QUERIED",
        "reply_counts_scope": "SNAPSHOT_ANCESTOR_CHAINS_ONLY",
        "exact_likes_fallback": fallback,
    }
    if fallback:
        result["match_method"] = "EXACT_LIKES_ONLY"
    if facts:
        result.update(snapshot_counts=facts["counts"], request=facts["request"], data_as_of=facts["dataAsOf"])
    if offset == 0:
        result["top_direct_matches"] = [preview(u) for u in (direct if top_liked else ranked(direct))[:limit]]
        result["top_context_only_matches"] = [preview(u) for u in ranked(context)[:limit]]
    return result
