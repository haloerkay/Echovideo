"""Host-only historical quotes. Tool receipts and conversation history contain no quotes."""

from datetime import datetime, timedelta

from ..business import SHANGHAI, java_length
from ..contracts import AgentError


def _quote(text):
    lines = text[:700].replace("\r\n", "\n").replace("\r", "\n")
    return (
        "    " + lines.replace("\n", "\n    ") + ("\n\n（原话较长，仅显示开头。）" if len(text) > 700 else "")
    )


def present(rows, data, generated, request, *, demo, offset=0, show_likes=False):
    """Return the display text separately from the small, safe search receipt."""
    stamp = datetime.fromisoformat(generated)
    if stamp.tzinfo is None:
        raise AgentError("INVALID_EVIDENCE")
    end = datetime.fromisoformat(request["end"])
    if end.tzinfo:
        end = end.astimezone(SHANGHAI)
    cutoff = (end - timedelta(microseconds=1)).date()
    prefix = "【模拟数据】" if demo else ""
    text = (
        f"{prefix}报告生成时间（北京时间）：{stamp.astimezone(SHANGHAI):%Y-%m-%d %H:%M:%S}"
        f"\n\n反馈数据截止日（北京时间）：{cutoff}"
        f"\n\n历史快照正文命中 {data['direct_text_matches']} 条。"
    )
    if data["exact_likes_fallback"]:
        text += "仅有一条评论的赞数符合，正文未命中关键词。"
    lookup = {unit.id: unit for unit in rows}
    displayed = 0
    for match in data["matches"]:
        unit = lookup.get(match["id"])
        if not unit or unit.text[:300] != match["text"]:
            raise AgentError("INVALID_EVIDENCE")
        kind = "弹幕" if unit.source == "DANMAKU" else "评论"
        likes = f"（{unit.likeCount} 赞）" if show_likes and unit.likeCount is not None else ""
        item = f"\n\n{offset + displayed + 1}．{unit.id} · {kind}原话{likes}\n\n{_quote(unit.text)}"
        # An ancestor embedded in replyContext is not itself proof of a visible parent.
        chain = unit.ancestors
        parent = None
        if chain and not chain[0].get("parentUnavailable"):
            parent = lookup.get("C:" + chain[0]["id"])
        if parent:
            item += f"\n\n回复上文 {parent.id}\n\n{_quote(parent.text)}"
        elif kind == "弹幕":
            item += "\n\n这条弹幕没有父评论。"
        elif unit.reply or chain:
            item += "\n\n这条回复的父评论未在该报告快照中核实。"
        else:
            item += "\n\n这条评论没有回复其他评论。"
        if java_length(text + item) > 7200:
            break
        text += item
        displayed += 1
    total = data["matched_records"]
    cursor = min(total, offset + displayed)
    if cursor < total:
        text += f"\n\n还有 {total - cursor} 条。可在原问题后加「偏移 {cursor}」继续。"
    return text, dict(
        matched_records=total,
        direct_text_matches=data["direct_text_matches"],
        next_offset=cursor,
        complete=cursor == total,
    )
