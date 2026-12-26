"""Identify an author's named work, keeping publication and audience clocks separate."""

import re
from dataclasses import dataclass, replace
from datetime import datetime

from . import query, read_bindings, targets, windows
from .business import SHANGHAI, instant, java_length
from .contracts import AgentError
from .feedback.scope import unquoted


@dataclass(frozen=True)
class Spoken:
    title: str
    publication: str | None
    remaining: str


# A work marker is mandatory. Do not extract arbitrary subjects from a request.
_OBJECT = re.compile(
    r"^(?:(?:帮我|请你?|麻烦|给我|顺手|顺道|把|对|看看|看一下|看下|"
    r"查看|查找|查一下|查询|查|找一下|找|搜一下|搜索|总结|分析|复盘|统计|倒推|回推)\s*)*+"
    r"(?P<work>(?:我(?:的)?)?(?:(?P<pub>上周|本周|昨天|前天)(?:发布的|发的|上传的|投稿的)?)?"
    r"(?:那条|那个|那期|那部|这期)?"
    r"(?P<title>[\w \-·&]{2,60}?)(?P<marker>这期|那期|那条|这条|这个|那个|的)?(?:视频|作品|短片))"
)
_EPISODE = re.compile(r"第[0-9零〇一二两三四五六七八九十百千万亿]{1,8}[集期话回章篇季]")
_GENERIC = {"我发的", "所有", "全部", "我的", "现在", "现在的", "就是现在", "上传", "我发", "以前"}
_AMBIGUOUS = re.compile(
    r"当前|上轮|上次|刚才|刚刚|同一|这[条期部个]|那[条期部个]|视频|作品|评论|留言|"
    r"弹幕|反馈|报告|不是|不要|排除|仅看|生成|发布|草稿|查找|查询|统计|画面|昨天|前天|今天|"
    r"每周|上周|本周|最近|[天月日号秒分]前|[0-9一二两三四五六七八九十]+[天月日号秒分]"
)


def spoken_scope(text):
    """Return only the title span, never remove a collection date or a second action."""
    text = text.strip()
    if (
        not text
        or query._SEARCH.search(text)
        or targets.explicit_ids(read_bindings.normalize_target(text))
        or targets.unresolved_id(text)
        or text != unquoted(text)
        or read_bindings.history_selector(text)
        or re.search(
            r"《|》|同一条|同一个|上一轮|刚才|上轮|刚刚|另外一|换一个|第[一二两三四五六七八九十0-9]+部", text
        )
    ):
        return None
    if match := _OBJECT.match(text):
        title = match["title"].strip()
        if (
            len(title) < 2
            or not (
                match["marker"] or match.start("title") > match.start("work") or _EPISODE.fullmatch(title)
            )
            or title in _GENERIC
            or _AMBIGUOUS.search(title)
        ):
            return None
        title = re.sub(
            r"^([\u4e00-\u9fff]{1,12}[0-9一二两三四五六七八九十百千万亿]{1,12}次)(?:测试|测|讲|拍|做)",
            r"\1 ",
            title,
        )
        title = re.sub(r"^(?:测试|测|讲|拍|做)(?=.{2})", "", title)
        return Spoken(title, match["pub"], text[: match.start("work")] + " " + text[match.end() :])
    episodes = list(_EPISODE.finditer(text))
    if len(episodes) == 1:
        episode = episodes[0]
        before = text[: episode.start()]
        if re.fullmatch(
            r"(?:帮我|请|顺手|顺道|把|对|看看|看下|查找|查询|查|找|分析|统计|总结|复盘|同系列的?)*+", before
        ):
            return Spoken(episode[0], None, before + " " + text[episode.end() :])
    return None


async def context(bridge, principal, vid):
    """Author-only use. A readable video page alone cannot authorize audience data."""
    await targets.VideoAccess(vid).require(bridge, principal)
    if bridge.base_url is None:
        page = await bridge.search(principal)
        row = next((item for item in page["items"] if item["videoId"] == vid), None)
    else:
        row = await bridge.request(principal, "/video-context", params={"videoId": vid})
    if not isinstance(row, dict) or row.get("videoId") != vid:
        raise AgentError("INVALID_EVIDENCE")
    title = row.get("title")
    if not isinstance(title, str) or java_length(title) > 300:
        raise AgentError("INVALID_EVIDENCE")
    published = row.get("publishedAt")
    return {"title": title, "publishedAt": instant(published) if published is not None else None}


def series_queries(title, episode):
    stem = _EPISODE.split(title, maxsplit=1)[0].rstrip("，、·:：；;|｜-—– ")
    if stem == title:
        stem = re.split("[|｜]", stem, maxsplit=1)[0].strip()
    plain = re.sub(r"^(?:【[^】]{1,40}】|\[[^]]{1,40}\])\s*", "", stem)
    for keyword in dict.fromkeys((stem, plain)):
        value = keyword + " " + episode
        if len(keyword) >= 2 and java_length(value) <= 120:
            yield value


def confirmed(title, row):
    """A fuzzy directory suggestion still needs confirmation before any dependent read."""
    compact = re.sub(r"[\W_]+", "", row["title"]).casefold()
    tokens = [re.sub(r"[\W_]+", "", word).casefold() for word in title.split()]
    return any(tokens) and all(word in compact for word in tokens)


def within_publication_week(row, start, end):
    published = datetime.fromisoformat(instant(row.get("publishedAt"))).astimezone(SHANGHAI)
    return start <= published.date() < end


async def search(bridge, task, title, start, end):
    if _EPISODE.fullmatch(title) and (vid := query.previous_video(task)):
        prior = await context(bridge, task.principal, vid)
        for term in series_queries(prior["title"], title):
            page = await bridge.search(task.principal, query=term, start=start, end=end)
            if page["items"]:
                return page
    return await bridge.search(task.principal, query=title, start=start, end=end)


async def with_publication(bridge, task):
    if not windows.publication_requested(unquoted(task.message)) or task.published_at:
        return task
    if not re.search("报告|反馈|评论|留言|弹幕", unquoted(task.message)):
        return task
    target = targets.resolve(unquoted(task.message), task.context.get("videoId"))
    if target.video_id:
        row = await context(bridge, task.principal, target.video_id)
        return replace(task, published_at=row["publishedAt"])
    return task
