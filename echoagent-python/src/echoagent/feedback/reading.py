"""Bounded literal searches and quote projections over the caller's authorized snapshot."""

from collections import Counter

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
    if not 1 <= limit <= 4096 or offset < 0:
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


def search_feedback(rows: list[Unit], query: str, offset=0, limit=10, *, include_context=True) -> dict:
    if not query.strip() or len(query) > 120 or not 1 <= limit <= 10 or not 0 <= offset <= 100000:
        raise AgentError("INVALID_ARGUMENTS")
    direct, context, matches = [], [], []
    children, descendants = Counter(), Counter()
    needle = query.casefold()
    for unit in rows:
        chain = unit.ancestors
        if chain:
            children[chain[0]["id"]] += 1
            descendants.update(p["id"] for p in chain)
        if needle in unit.text.casefold():
            direct.append(unit)
        elif include_context and any(needle in p.get("text", "").casefold() for p in chain):
            context.append(unit)
        else:
            continue
        matches.append(unit)

    def preview(unit):
        is_comment = unit.source == "COMMENT"
        return {
            **original(unit),
            "text": unit.text[:300],
            "truncated": len(unit.text) > 300,
            "match_source": "TEXT" if needle in unit.text.casefold() else "REPLY_CONTEXT_ONLY",
            "direct_reply_count": children[unit.originalId] if is_comment else 0,
            "thread_reply_count": descendants[unit.originalId] if is_comment else 0,
        }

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
    }
    if offset == 0:
        result["top_direct_matches"] = [preview(u) for u in ranked(direct)[:limit]]
        result["top_context_only_matches"] = [preview(u) for u in ranked(context)[:limit]]
    return result
