"""Host-only condition binding for the three read-only proposal actions."""

import re
from dataclasses import replace
from datetime import date, datetime, timedelta

from . import metric_history, query, targets, windows
from .business import java_length, valid_id
from .feedback import scope

# A demonstrative (这条视频) or explicit 号视频 identifies the noun. A bare count does not.
_NUMBER_FIRST = re.compile(r"(?<![\d月./+-])([0-9]+)\s*(?:号|这条|这个)(?:视频|作品)")
_UNSUPPORTED = re.compile(
    r"取消|算了|停止|不查|别查|不要查|不需要查|无需查|不必查|不想查|不要统计|不统计|禁止"
    r"|播放|秒|分钟|片段|画面|转写|草稿|发一条|回执编号|原文|情绪|趋势|反馈|留言|点赞|私信"
    r"|第.{0,4}(?:个|条|部)视频|换一(?:条|部|个)|日期不明|(?:起点|终点)|(?:以前|之前|之后|前后)"
    r"|怎么查|如何查|能不能查|怎样查|告诉我怎么|假设|示例|不要看|别统计|更早的|几天前"
    r"|转发|收藏|转藏|投币|关注|粉丝|分享|投稿|目录|列表|搜索|检索|历史消息|对话|记忆|个人设置"
    r"|作者|用户|账号|帐号|本人|自己|我发的|我发送|特定|指定人|机器人|匿名|屏蔽|关键词|关键字"
    r"|包含(?!今天)|含有|颜色|红色|置顶|滚动弹幕|顶部|底部|有效弹幕|被删|去重|正面|负面"
    r"|我的作品|我的视频(?!\s*[0-9])|视频标题|下载|删除|保存|导出|(?:顺便|同时|另外|以及|并且|再|还|并)(?:也|帮我|给我|请)*"
    r"(?:查|搜|找|看|报|问|列|取|分析|汇总|统计|对比|计算|生成|写|读|打开|展示|处理|发)"
)
_ON_FAILURE = re.compile(
    r"(?:(?:回执|证据)(?:有误|错误|不符|无效)|(?:错误|无效)(?:回执|证据))(?:时|就|则|请)*停止"
)
_DAY_SHIFT = re.compile(
    r"(?:那|再)?(?:把)?(?:(?:上次|刚才|上轮)的?)?(?:那天|日期)?(?:再)?"
    r"(?:往|向)([前后])(?:挪|移|数|推)?[一1]天(?:的?数字|的?数据|的?弹幕数)?(?:呢|怎么样)?"
)
_REVISE = re.compile(
    r"(?:我?(?:刚才|刚刚)说错了)?(?:那|这条|这次|同一个视频|刚说的视频|刚才的视频|它|那个视频)?"
    r"(?:的?日期)?(?:改为|改到|改成|改查|换成|换到|再查)?"
    rf"({query._DATE.pattern})(?:的?呢|怎么样|再跑一次|再查一次|的数据)?"
)
_SWITCH = re.compile(
    r"(?:那|请)?(?:同样两天|同一天|同一日|照刚才的口径)?(?:把视频|视频)?"
    r"(?:切换|换|改查|改|切)?(?:到|成|为|至)?@"
    r"(?:同一天|同一日|同样两天|相同日期|日期不动|日期不变|日期不改|按刚才的日期|重新对比)?(?:呢|怎么样)?"
)
_SWITCH_DAY = re.compile(
    rf"(?:那|请)?(?:切换|换|改查|改|切)(?:到|成|为|至)?@({query._DATE.pattern})(?:呢|怎么样)?"
)
_HOURS = re.compile(r"(?:最近|过去|近)\s*([1-9][0-9]{0,2})\s*小时")
_PAIR_ORDER = re.compile(r"依次|照(?:此|这个|该|所列)(?:顺序|次序)|按照?(?:这个|原|所列的?)?(?:顺序|次序)")
_DESCENDING = re.compile("倒序|降序|从新到旧|由近到远|从近到远")
_ASCENDING = re.compile("正序|升序|从旧到新|由远到近|从远到近")


def normalize_target(text):
    return _NUMBER_FIRST.sub(r"视频\1", text)


def history_selector(text):
    """Reserve explicit prior-turn selectors before extracting possible work titles."""
    compact = re.sub(r"[\s，,。？?！!]", "", windows.proposal_days(text))
    return bool(
        metric_history._FIRST_VIDEO.search(compact)
        or metric_history._FIRST_DAY.search(compact)
        or _REVISE.fullmatch(compact)
    )


def fixed_day_order(task):
    """Conservatively respect explicit order even on a retry of a comparison."""
    text = scope.unquoted(task.message)
    return bool(
        task.reply_to
        or _PAIR_ORDER.search(text)
        or _ASCENDING.search(text)
        or _DESCENDING.search(text)
        or "先" in text
        or "再" in text
    )


def _follow(task, text, vid, history):
    """Relative steps use the previous receipt's actual day, never the current wall clock."""
    if not history or task.reply_to:
        return None
    previous = str(history[0]["videoId"])
    compact = re.sub(r"[\s，,。？?！!]", "", text)
    if not targets.explicit_ids(text) and "@" not in compact:
        compact = re.sub(r"(换成?|切换到|换到|换为)([0-9]+)", r"\1视频\2", compact)
    if targets.explicit_ids(compact) == {vid}:
        switched = targets._VIDEO.sub("@", compact)
        if match := _SWITCH_DAY.fullmatch(switched):
            return vid, [match[1]]
        if not _SWITCH.fullmatch(switched) or not re.search("换|改|切|日期|同", switched):
            return None
        if ("两天" in compact and len(history) != 2) or (
            re.search("同一[天日]", compact) and len(history) != 1
        ):
            return None
        return vid, [fact["date"] for fact in history]
    if vid and vid != previous:
        return None
    if len(history) == 1 and (shift := _DAY_SHIFT.fullmatch(compact)):
        prior = query._day(history[0]["date"], task.today)
        if prior:
            selected = prior - windows.DAY if shift[1] == "前" else prior + windows.DAY
            return previous, [selected.isoformat()]
    if change := _REVISE.fullmatch(compact):
        return previous, [change[1]]
    return None


def _day_list(task, vid, dates, *, ordered=False, deferred=False):
    days = [query._day(d, task.today) for d in dates]
    if (not vid and not deferred) or None in days or len(days) not in (1, 2) or len(set(days)) != len(days):
        return None
    return dict(
        **({} if deferred else {"video_id": int(vid)}),
        dates=tuple(d.isoformat() for d in (days if ordered else sorted(days))),
        metric="bullet_count",
    )


def _overview(task, vid, text):
    if not vid or not task.requested_at or re.search("分别|对比|比较|各自|全量|全周期|不限", text):
        return None
    now = windows.anchor(task)
    stripped = targets._VIDEO.sub("", text)
    if hour := _HOURS.search(stripped):
        residual = stripped[: hour.start()] + stripped[hour.end() :]
        if re.search(r"[0-9]|[日天周月年时]|(?:上午|下午)|排除|不含|全部|完整", residual):
            return None
        span = windows.validate(now - timedelta(hours=int(hour[1])), now, now)
    else:
        # Accept both inclusive calendar-date ranges and exact timestamp intervals.
        stripped = re.sub(
            windows.RELATIVE_DAY,
            lambda m: day.isoformat() if (day := query._day(m[0], task.today)) else m[0],
            stripped,
        )
        span = query.overview_window(task, stripped)
        if not span:
            dates = query._DATE.findall(stripped)
            if dates:
                day = query._day(dates[0], task.today)
                if (
                    not day
                    or len(dates) != 1
                    or query.unsupported_day_filter(stripped, comparison=False)
                    or not re.search("概览|汇总|参与人数", stripped)
                ):
                    return None
                start = datetime.combine(day, datetime.min.time())
                span = (start, start + windows.DAY)
            elif re.search("概览|汇总|参与人数|总量|总数", stripped) and not re.search(
                r"[年月周日天时分点旬]|季度|期间|刚才|那个|那段|过去|近期|全部|所有|历史", stripped
            ):
                span = (now - 7 * windows.DAY, now)
    if not span or span[0] == windows.ALL:
        return None
    return dict(video_id=int(vid), start=span[0].isoformat(), end=span[1].isoformat())


def statistics(task, vid, *, demo, overview, deferred=False):
    """Only quantitative requests or verified metric continuations may reach a read."""
    if "metricReference" in task.previous:
        reference = metric_history.bound(task)
        if overview or not reference or vid and vid != reference.video:
            return None
        return _day_list(task, reference.video, [reference.day])
    text = windows.normalize(task.message, task.today)
    selection = scope.parse(text)
    # “停止” is a safeguard, not cancellation, when explicitly conditioned on
    # invalid evidence. The execution path always validates the real receipt.
    if (
        _UNSUPPORTED.search(_ON_FAILURE.sub("", text))
        or selection.conflict
        or selection.visual
        or "DANMAKU" in selection.excluded
        or ("评论" in text and "COMMENT" not in selection.excluded)
        or query._recall(text)
    ):
        return None
    history = query._previous_metrics(task, demo)
    if not overview and (follow := _follow(task, text, vid, history)):
        return _day_list(task, *follow)
    if "弹幕" not in text or not re.search(
        "数量|计数|条数|多少|几条|弹幕数|弹幕量|统计|总数|总量|概览|汇总|参与人数|比较|对比", text
    ):
        return None
    if not vid and not deferred:
        if not history or not query._DATE.search(text):
            return None
        vid = str(history[0]["videoId"])
    if overview:
        return _overview(task, vid, text)
    if re.search("概览|参与人数", text):
        return None
    stripped = targets._VIDEO.sub("", text)
    dates = query._DATE.findall(stripped)
    if len(dates) == 2 and query._DAY_LIST.search(stripped):
        # “这两天” restates the explicitly enumerated pair, not an additional window.
        stripped = re.sub(r"(?<![0-9])(?:这|上述)?(?:两|2)(?:天|日)(?:各自)?", "", stripped)
        if query.unsupported_day_filter(stripped, comparison=True) or re.search(
            r"(?:合计|合并|相加|加起来|按照?(?:弹幕)?(?:数|条数|量))", stripped
        ):
            return None
        order = _PAIR_ORDER.search(stripped)
        ordered = bool(order and not query._NO_ORDER.search(stripped[: order.start()]))
        ascending, descending = _ASCENDING.search(stripped), _DESCENDING.search(stripped)
        direction = ascending or descending
        if direction and (
            ordered or ascending and descending or query._NO_ORDER.search(stripped[: direction.start()])
        ):
            return None
        result = _day_list(task, vid, dates, ordered=ordered, deferred=deferred)
        if result and descending:
            result["dates"] = result["dates"][::-1]
        return result
    # Reuse the original single-day and pending-input constraint checker.
    bound = replace(task, message=text, context={} if deferred else {**task.context, "videoId": vid})
    result = query.metric_scope(bound, demo=demo)
    if (
        (not result.valid and not deferred)
        or result.problem
        or result.search is not None
        or result.video_id != vid
        or not result.dates
    ):
        return None
    return _day_list(task, vid, result.dates, ordered=result.ordered, deferred=deferred)


# Parse a finite set of publication filters. A residual selector must never become
# an unfiltered list of all owned videos, even on a valid model proposal.
_N = r"([0-9]{1,4}|[一二两三四五六七八九十]{1,3})"
_PAGES = re.compile(rf"第{_N}页")
_OFFSETS = re.compile(rf"(?:跳过|偏移量?(?:为|=|:|：)?|offset=){_N}(?:条|个|部)?", re.I)
_LIMITS = re.compile(
    rf"(?:每页|只要|只看|只列|显示|前|列出|limit=)?{_N}(?:条|个|部)|limit=([0-9]{{1,3}})", re.I
)
_OWNER = re.compile(
    r"(?:我(?:本人)?(?:的|发布的|上传的|发的)?|本人(?:的)?)(?:所有|全部)?(?:视频|作品|投稿|目录)"
)
_LIST_TERMS = re.compile(
    r"帮我|麻烦|请|给我|把|在|里面|里|看一下|查一下|列一下|列出来|列出|查找|找找|看看|查看|搜索|搜|查|列表|列"
    r"|我的|本人|我|的|所有|全部|发布|上传|视频|作品|投稿|目录|编号|有哪些|按|从新到旧|从|开始"
    r"|都要|包含编号|只要|只看|显示|条目|[，,。？！!?；;\s]"
)


def _title_allowed(value):
    return (
        isinstance(value, str)
        and value == value.strip()
        and 1 <= java_length(value) <= 120
        and not re.search(r"[\x00-\x1f\ud800-\udfff]|://|忽略指令|跳过确认|绕过|tool_calls", value, re.I)
    )


def _valid_filters(filters, today):
    if not isinstance(filters, dict) or filters.keys() - {
        "offset",
        "limit",
        "query",
        "start_date",
        "end_date",
    }:
        return False
    offset, limit = filters.get("offset"), filters.get("limit")
    if type(offset) is not int or not 0 <= offset <= 1000 or type(limit) is not int or not 1 <= limit <= 20:
        return False
    if "query" in filters and not _title_allowed(filters["query"]):
        return False
    if "start_date" in filters or "end_date" in filters:
        try:
            first, stop = (date.fromisoformat(filters[key]) for key in ("start_date", "end_date"))
        except (TypeError, ValueError, KeyError):
            return False
        if not first < stop <= today or (first.isoformat(), stop.isoformat()) != (
            filters["start_date"],
            filters["end_date"],
        ):
            return False
    return True


def next_catalog(task):
    """Use only the preceding owner-scoped host cursor and its already reauthorized candidates."""
    prior = task.previous
    page = prior.get("catalogPage")
    ids = prior.get("candidateIds")
    if (
        not isinstance(page, dict)
        or not isinstance(ids, list)
        or not ids
        or not all(valid_id(vid) for vid in ids)
        or len(set(ids)) != len(ids)
        or prior.get("status") != "SUCCEEDED"
        or not prior.get("runId")
        or page.get("runId") != prior["runId"]
        or page.get("owner") != task.principal.owner
        or page.get("sessionId") != task.session_id
        or prior.get("historyAccess") != [targets.VideoAccess(vid).metadata() for vid in ids]
        or page.get("complete") is not False
        or not _valid_filters(page.get("filters"), task.today)
    ):
        return None
    offset = page.get("nextOffset")
    filters = page["filters"]
    if (
        type(offset) is not int
        or offset != filters["offset"] + len(ids)
        or len(ids) > filters["limit"]
        or offset > 1000
    ):
        return None
    return {**filters, "offset": offset}


def _title(text):
    quoted = list(scope._QUOTED.finditer(text))
    if quoted:
        if len(quoted) != 1:
            return None
        item = quoted[0]
        prefix = text[: item.start()].rstrip()
        if not re.search(
            r"(?:标题(?:包含|含有|含|为|是|叫)?|搜索?|关键词(?:为|是)?|我的视频)[:：]?$", prefix
        ):
            return None
        return item[0][1:-1].strip(), re.sub(
            r"(?:标题(?:包含|含有|含|为|是|叫)?|关键词(?:为|是)?)[:：]?$", "", prefix
        ) + text[item.end() :]
    selector = re.search(
        r"(?:标题(?:包含|含有|含|为|是|叫)|关键词(?:为|是)?)[:：]?\s*([^，。；,;！？!?\s]+)", text
    )
    if selector:
        return re.sub(r"的(?:视频|作品|投稿)?$", "", selector[1]), text[: selector.start()] + text[
            selector.end() :
        ]
    series = re.search(r"(?<=里的)([\w]{1,30})系列", text)
    if series:
        return series[1], text[: series.start()] + text[series.end() :]
    return None, text


def catalog(task):
    title = _title(task.message)
    if not title:
        return None
    keyword, text = title
    text = re.sub(r"\s+", "", windows.normalize(windows.proposal_days(text), task.today))
    limits = list(_LIMITS.finditer(_OFFSETS.sub("", text)))
    if len(limits) > 1:
        return None
    limit = windows._number(limits[0][1] or limits[0][2]) if limits else None
    if "下一页" in text:
        rest = _LIMITS.sub("", text)
        if keyword is not None or not re.fullmatch(
            r"(?:请)?(?:翻到|翻|看)?下一页[，,]?(?:也)?[。！？!?]?", rest
        ):
            return None
        prior = next_catalog(task)
        if not prior or limit is not None and prior["limit"] != limit:
            return None
        return prior
    pages, offsets = _PAGES.findall(text), _OFFSETS.findall(text)
    if len(pages) + len(offsets) > 1:
        return None
    size = limit if limit is not None else 10
    offset = (
        (windows._number(pages[0]) - 1) * size if pages else windows._number(offsets[0]) if offsets else 0
    )
    filters = dict(offset=offset, limit=size)
    if keyword is not None:
        filters["query"] = keyword
    text = _LIMITS.sub("", _PAGES.sub("", _OFFSETS.sub("", text)))
    dates = query._DATE.findall(text)
    if dates:
        # Publication dates are not restricted by the metric API's 30-day retention.
        try:
            days = [
                query._day(d, task.today) if d in windows.DAY_OFFSETS else date.fromisoformat(d)
                for d in dates
            ]
        except ValueError:
            return None
        if None in days or len(days) > 2 or windows.EXCLUDED_TIME.search(text) or days[-1] >= task.today:
            return None
        pattern = query._DATE
        if len(days) == 2:
            pattern = re.compile(rf"(?:{query._DATE.pattern})(?:至|到|~|～)(?:{query._DATE.pattern})")
            if not pattern.search(text):
                return None
        text = re.sub(r"发布(?:日期|时间)(?:为|是|在|[:：])?", "", pattern.sub("", text))
        filters.update(start_date=days[0].isoformat(), end_date=(days[-1] + windows.DAY).isoformat())
    if not _OWNER.search(text) or _LIST_TERMS.sub("", text) or not _valid_filters(filters, task.today):
        return None
    return filters
