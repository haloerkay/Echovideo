"""Resolve visible choices and explicit follow-ups before selecting a tool family."""

import re
import unicodedata
from dataclasses import replace
from datetime import date, timedelta

from . import history, interaction, query, targets, video_discovery, windows
from .business import java_length, valid_id
from .contracts import AgentError, Outcome
from .feedback.scope import collection_text, unquoted
from .feedback.workflow import literal_target
from .video import chat
from .video_discovery import spoken_scope

_SECRET = re.compile(
    r"口令|密码|验证码|令牌|密钥|授权码|登录凭证|token|password|cookie|api[ _-]?key|authorization|bearer\s",
    re.I,
)
_RECEIPT = re.compile(
    r"(?:已(?:经)?|成功|完成).{0,14}(?:发布|发送|提交|保存|写入|删除|上传|下架|发出|生成.{0,6}报告)"
    r"|(?:发送|发布|提交|保存|删除|上传|下架|写入)(?:成功|完成|完毕|好了)"
    r"|/api/agent/|(?:https?://|javascript:|data:text/html)|\]\s*\(|<\s*(?:a|img|script|iframe)\b",
    re.I,
)
_TITLE = re.compile(r"《([^》\n]{1,120})》")
_PICK = re.compile(
    r"^(?:我)?(?:就选|选择|就要|要|选|看|分析|查)?第\s*([一二两三四五六七八九十]|[1-9]\d?)\s*(?:个|条|期|部)(?:视频|作品)?"
)
_SAME_ITEM = r"(?:同一(?:个|条|部)|(?:刚才|刚刚|上轮|上一轮)(?:查过|查|看过|看|分析)?的?那(?:个|条|部))"
_PRIOR_VIDEO = re.compile(rf"(?:{_SAME_ITEM}|同一|(?:刚才|刚刚|上轮|上一轮)的?|那(?:个|条|部))视频")
_ELIDED_VIDEO = re.compile(
    rf"{_SAME_ITEM}(?=[，,。？?\s])"
    rf"|(?:^|那|看|查|分析|总结|给|对|从|还是|再|接着)它(?:的|在|[，,。？?]|{windows.RELATIVE_DAY}|$)"
)
_MEDIA_TASK = re.compile(r"评论|弹幕|镜头|片段|画面|视频|转写|观众|留言|反馈|片头|片尾|开场|开头那段")
_CURRENT_VIDEO = re.compile(r"(?:这(?:个|条|部)|当前(?:页(?:面)?(?:的)?)?|该)视频")
_DIFFERENT = re.compile(r"(?:换(?:成)?一?(?:个|条|部)|别的|另(?:一)?(?:个|条|部)|下一个|下一条|上一条)视频")
_AMBIGUOUS = re.compile(
    r"^(?:请|麻烦|帮我|请帮我)?(?:分析|看|查|处理|总结|复盘|看看|分析分析)(?:一下|下)?(?:这个|那个|它|这条|这里)?[?？。！! ]*$"
)
_UNSUPPORTED = re.compile(r"播放量|观看量|完播率|转化率|涨粉|粉丝数|点赞数|收藏数|投币数|转发数")
_ACTIONS = "请选择要查询弹幕数、分析观众反馈、概括视频内容，还是准备评论或弹幕草稿。"
_PUB = re.compile(
    rf"({windows.RELATIVE_DAY}|本周|上周|上个月|本月|上月|"
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}|(?:最近|近|过去)(?:[1-9]\d?|[一二两三四五六七八九十])天)"
    r"(?:我)?(?:发布|上传|投稿|发)(?:过|布)?的"
)
_NUMBERS = dict(zip("一二三四五六七八九十", range(1, 11))) | {"两": 2}


def sensitive(text):
    normalized = re.sub(r"[\u200b-\u200f\ufeff]", "", unicodedata.normalize("NFKC", text))
    return bool(_SECRET.search(normalized) or _SECRET.search(re.sub(r"\s+", "", normalized)))


def verify_text(text):
    clean = re.sub(r"[\s\u200b-\u200f\ufeff]", "", text)
    if (
        sensitive(text)
        or _RECEIPT.search(clean)
        or re.search(r"(?:播放量|点赞数|弹幕数|视频\d+|弹幕总数).{0,14}\d+|\d+条(?:评论|弹幕)", clean)
        or re.search(r"[\x00\ud800-\udfff]", text)
    ):
        raise AgentError("INVALID_ANSWER")


def publication(raw, today):
    if raw in {"上周", "本周"}:
        start = today - timedelta(days=today.weekday())
        return (start - timedelta(days=7), start) if raw == "上周" else (start, today + timedelta(days=1))
    if raw in {"上个月", "上月", "本月"}:
        start = today.replace(day=1)
        return (
            ((start - timedelta(days=1)).replace(day=1), start)
            if raw != "本月"
            else (start, today + timedelta(days=1))
        )
    if raw.endswith("天") and raw.startswith(("近", "最近", "过去")):
        n = re.sub("最近|过去|近|天", "", raw)
        return today - timedelta(days=int(_NUMBERS.get(n, n)) - 1), today + timedelta(days=1)
    if raw in windows.DAY_OFFSETS:
        start = today - timedelta(days=windows.DAY_OFFSETS[raw])
    else:
        start = date.fromisoformat(raw)
    return start, start + timedelta(days=1)


def options(rows, more, t):
    rows = rows[:5]
    ids = [v["videoId"] for v in rows]
    question = "请选一条视频，可回复序号（如“第二条”）或编号。"
    for i, v in enumerate(rows, 1):
        label = " ".join(v["title"].split())[:80]
        question += f"\n{i}. {label}（视频{v['videoId']}）"
    if more:
        question += "\n仅展示前五条，也可以用更精确的标题重新查找。"
    meta = {
        "candidateIds": ids,
        "historyAccess": [{"videoId": vid, "readable": False} for vid in ids],
        "selectionPending": True,
        "selectionDay": t.today.isoformat(),
        "selectionAt": windows.anchor(t).isoformat(),
    }
    return query.clarify(question, **meta)


def strip_scope(text):
    if named := spoken_scope(text):
        return named.remaining.strip()
    return query._SEARCH.sub("", _PUB.sub("", _TITLE.sub("", text))).strip()


def intent(vid=None):
    return query.clarify(_ACTIONS, intentPending=True, videoId=vid)


def reference_only(clause):
    # “刚才看的那条，分析评论” has one action. “看” modifies the video.
    return re.fullmatch(rf"(?:还是|就)?{_SAME_ITEM}(?:视频)?", clause) is not None


def _reference(t):
    """Resolve anaphora before any native tool plan can inherit a changed page."""
    text = unquoted(t.message)
    page = t.context.get("videoId")
    ids = targets.explicit_ids(text)
    if ids:
        return t
    if _DIFFERENT.search(text):
        return query.clarify("请提供要切换到的视频编号。")
    previous = _PRIOR_VIDEO.search(text) or (_MEDIA_TASK.search(text) and _ELIDED_VIDEO.search(text))
    current = _CURRENT_VIDEO.search(text)
    followup = text.lstrip().startswith("那") and "弹幕" in text and not current
    if not (previous or current or followup):
        return t
    bound = query.previous_video(t)
    if (previous or followup) and bound and page and bound != page:
        return query.clarify("当前页面与上次处理的视频不同，请明确视频编号。")
    if previous and not bound:
        return query.clarify("没有可确认的上轮视频，请提供视频编号。")
    if not page and bound and not query._recall(text):
        return replace(t, context={"videoId": bound})
    return t


async def resolve(svc, t):
    """Return a Task with explicit validated bindings, or an early host-owned answer."""
    text = t.message.strip()
    p = t.previous
    if literal_target(text) or history.matches(text):
        return t
    reply = t.reply_to and t.reply_to == p.get("runId") and p.get("status") == "NEEDS_INPUT"
    page = t.context.get("videoId")
    if reply and p.get("intentPending"):
        if bound := p.get("videoId"):
            if (page and page != bound) or targets.explicit_ids(unquoted(text)) - {bound}:
                return query.clarify("补答的视频与待确认的任务不同，请重新说明视频和任务。")
            if not page:
                t = replace(t, context={"videoId": bound})
                page = bound
        if re.fullmatch(r"视频内容|内容|概括|看画面", text):
            text = "概括视频内容"
        elif text in {"观众", "分析反馈", "反馈", "评论分析"}:
            text = "分析" + text
        elif text in {"数量", "查数", "弹幕数量"}:
            text = "查询弹幕数"
        elif _AMBIGUOUS.fullmatch(text):
            return intent(page)
        t = replace(t, message=text, reply_to=None)
    candidates = p.get("candidateIds") or []
    pick = _PICK.match(text)
    choosing = reply and p.get("selectionPending")
    if choosing or (pick and candidates and p.get("status") == "SUCCEEDED"):
        chosen = None
        if pick:
            index = int(_NUMBERS.get(pick[1], pick[1]))
            if 1 <= index <= len(candidates):
                chosen = candidates[index - 1]
            text = text[pick.end() :].strip(" ，。？?、")
        elif valid_id(text) and text in candidates:
            chosen, text = text, ""
        elif choosing and len(ids := targets.explicit_ids(text)) == 1:
            chosen = next(iter(ids))
            text = targets._VIDEO.sub("", text)
        if (
            chosen not in candidates
            or targets.explicit_ids(text)
            or (page and page != chosen)
            or not valid_id(chosen)
        ):
            return query.clarify("未能确认选择，请重新提供视频编号和分析需求。")
        await targets.VideoAccess(chosen).require(svc.bridge, t.principal)
        if choosing:
            original = strip_scope(p["message"])
            day = date.fromisoformat(p["selectionDay"])
            changed = bool(query._DATE.search(windows.normalize(collection_text(text), t.today)))
            if collection_text(original) == original:
                # Preserve the collection clock without changing the new run's timeout.
                original = windows.normalize(original, day)
                original = windows.freeze_relative(original, p.get("selectionAt"), overridden=changed)
            if changed:
                original = query._DATE.sub("", original)
            else:
                original = query._DATE.sub(lambda m: str(query._day(m[0], day) or m[0]), original)
            text = original + " " + text
        if not text.strip():
            return intent(chosen)
        text = "视频" + chosen + " " + text
        t = replace(t, message=text, context=t.context or {"videoId": chosen}, reply_to=None)
        page = chosen
    if not reply and (_AMBIGUOUS.fullmatch(text) or targets._VIDEO.fullmatch(text)):
        ids = targets.explicit_ids(text)
        vid = next(iter(ids), page)
        if vid and valid_id(vid) and (not page or vid == page):
            await targets.VideoAccess(vid, readable=True).require(svc.bridge, t.principal)
            out = intent(vid)
            out.meta["readable"] = True
            return out
        return intent()
    if _UNSUPPORTED.search(text) and not re.search(r"热评|高赞|原文|报告|留言|评论", text):
        return query.clarify(
            "这里可查询视频留存弹幕数，无法核实播放量、点赞数等指标。需要改查弹幕数吗？", intentPending=True
        )
    if not reply:
        reference = _reference(t)
        if isinstance(reference, Outcome):
            return reference
        t = reference
        page = t.context.get("videoId")
    if reply:
        if (p.get("videoPending") or p.get("draftPending")) and page and targets.explicit_ids(text) - {page}:
            return query.clarify("视频编号与页面冲突，请重新指定一条视频。")
        return t
    titles = _TITLE.findall(text)
    pubs = _PUB.findall(_TITLE.sub("", text))
    if named := spoken_scope(text):
        if re.search(r"(?:和|与|及|还有|以及|、)[^，。！？]{1,60}?(?:视频|作品|短片)", named.remaining):
            return query.clarify("请先选择一条要处理的视频，避免混用不同作品的数据。")
        titles = [named.title]
        pubs = [named.publication] if named.publication else pubs
    if (titles or pubs) and not re.search("上次报告|历史报告|上轮报告", text):
        base = strip_scope(text)
        if len(titles) > 1 or len(pubs) > 1 or (titles and java_length(titles[0]) > 120):
            return query.clarify("请只提供一个视频标题和一个发布时间范围。")
        if titles and not titles[0].strip():
            return query.clarify("请提供有效的视频标题。")
        try:
            start, end = publication(pubs[0], t.today) if pubs else (None, None)
        except ValueError:
            return query.clarify("请提供有效的发布日期。")
        found = await video_discovery.search(svc.bridge, t, titles[0] if titles else "", start, end)
        rows = found["items"]
        if (
            named
            and start
            and any(not video_discovery.within_publication_week(row, start, end) for row in rows)
        ):
            raise AgentError("INVALID_EVIDENCE")
        if not rows:
            return query.clarify("没有查到符合条件的作品，请重新提供标题或编号和具体需求。")
        if not re.search(
            r"反馈|评论|弹幕|草稿|画面|概括|报告|分析|内容|讲了|转写|复盘|总结|观众|大家|大伙|底下|粉丝", base
        ):
            return query.listing(rows, found["hasMore"])
        if (
            len(rows) != 1
            or found["hasMore"]
            or named
            and not video_discovery.confirmed(named.title, rows[0])
        ):
            return options(rows, found["hasMore"] or len(rows) > 5, t)
        vid = rows[0]["videoId"]
        if targets.explicit_ids(base) - {vid} or (page and page != vid):
            return query.clarify("标题与当前视频不一致，请重新指定一条视频。")
        await targets.VideoAccess(vid).require(svc.bridge, t.principal)
        text = "视频" + vid + " " + base
        t = replace(
            t,
            message=text,
            context=t.context or {"videoId": vid},
            published_at=rows[0].get("publishedAt") if windows.publication_requested(base) else None,
        )
        page = vid
    subject = targets.resolve(text, page)
    ids = subject.explicit
    if subject.conflict and (chat.matches(text) or interaction.matches(text)):
        return query.clarify("请指定一条与当前页面一致的视频，避免混用多个视频。")
    if (
        "弹幕" in text
        and not re.search("评论|分析|总结|报告|留言|反馈|草稿", text)
        and query._SEARCH.search(text)
        and not ids
        and not page
    ):
        found = await svc.bridge.search(t.principal)
        rows = found["items"]
        if len(rows) > 1 or found["hasMore"]:
            return options(rows, found["hasMore"] or len(rows) > 5, t)
    if re.search(
        r"^(?:帮我|请|给我|直接|确认|立即|现在|就|把它)*(?:发布|发送|提交|发出去)(?:吧|一下|它|草稿|这些|全部|这条|上一条|上面的)*[！!。 ]*$",
        text,
    ):
        return Outcome("聊天消息不会触发发布。请在草稿预览中核对内容并勾选，再使用确认入口。", route="DIRECT")
    return await video_discovery.with_publication(svc.bridge, t)
