"""Bind an authorized video to a day, a frozen collection range, or a prior receipt."""

import re
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from . import constraints, targets, windows
from .business import SHANGHAI, Business, count, instant, valid_id
from .contracts import AgentError, Outcome, Task
from .targets import _VIDEO as _VIDEO
from .targets import explicit_ids as explicit_ids
from .targets import unresolved_id as unresolved_id

_DATE = re.compile(windows.RELATIVE_DAY + r"|明天|(?<![0-9])[0-9]{4}-[0-9]{2}-[0-9]{2}(?![0-9])")
_DAY_LIST = re.compile(rf"(?:{_DATE.pattern})\s*(?:、|，|,|和|与|及)\s*(?:{_DATE.pattern})")
_ORDER = re.compile(r"依次|按(?:照)?\s*(?:这个|该|此|上述|原|所列的?)?\s*(?:顺序|次序)")
_NO_ORDER = re.compile(r"(?:不(?:要|用|必|需要|能|是)?|别|无需|禁止)(?:再)?\s*$")
_CHANGE = re.compile(
    r"(?:那\s*)?(?:改查|改为|改成|改到|换成|再查(?:一下)?|同一(?:个|条)?视频|那个视频|刚才的视频|它)?"
    r"\s*(?:" + _DATE.pattern + "|" + windows.SHORT_DAY + r")\s*(?:的?呢|怎么样)?[。？?]?"
)
_DAY_BACK = re.compile(r"(?:那\s*)?(?:再\s*)?(?:往前|向前)\s*[一1]\s*天\s*(?:的?呢|怎么样)?[。？?]?")
_SWITCH = re.compile(
    rf"(?:那\s*)?(?:换成|改查|换到|改成|再查|切换?到)?\s*{_VIDEO.pattern}"
    rf"\s*(?:{_DATE.pattern})?\s*(?:的?呢|怎么样)?[。？?]?",
    re.IGNORECASE,
)
_OTHER_TIME = re.compile(
    r"比较|对比|近[一二两三四五六七八九十0-9]|[0-9]+[日号年月./-]|小时|分钟|[零一二两三四五六七八九十0-9]\s*(?:点(?!赞)|时|[:：]\s*\d)"
    rf"|{windows.UNRESOLVED.pattern}|{windows.PERIOD.pattern}"
)
_RECALL = re.compile(
    r"(?:请)?(?:"
    r"(?:刚才|刚刚|上次|上一轮|上轮|上一次|前面)(?:的)?(?:查(?:询|到)?的|统计的)?(?:是)?"
    r"(?:(?:哪(?:一)?[个条])?视频(?:ID|编号)?(?:和)?)?(?:的)?(?:弹幕(?:数(?:量)?|量)?|结果|数据)?"
    r"(?:一共|总共)?(?:是|有|为)?(?:多少|几|什么)?(?:条(?:弹幕)?)?"
    r"|(?:只|再)?(?:复述|重复|再说|说|告诉我)(?:一下|一遍)?(?:刚才|上次|上轮|上一轮)?"
    r"(?:的)?(?:查询|查到的|查询的)?(?:弹幕数(?:量)?|结果|数据)?"
    r"|(?:那个视频|这个视频|该视频|它)的?弹幕数?(?:量)?(?:一共|总共)?(?:是|有|为)?(?:多少|几)条?"
    r")(?:呢|来着)?",
    re.IGNORECASE,
)
_SEARCH = re.compile(
    r"(?:查找|找找|搜索|搜一下|查一下|列出|看看|查看)?我(?:的|发布的|上传的|发的)(?:所有|全部)?视频"
)
_FAQ = {
    "demo": [
        (
            "demo-capabilities",
            "2",
            ("你能做什么",),
            "支持按videoId查询弹幕数和生成弹幕分析HTML报告，视频与直播间使用同一标识。"
            "例如：查询视频1001昨天的弹幕数；分析直播间1001昨天的弹幕并生成报告。"
            "当前演示使用模拟数据，报告演示统计和交付流程，不进行真实内容分析。",
        )
    ],
    "business": [
        (
            "business-identity",
            "1",
            ("你是谁", "你叫什么", "你是什么"),
            "我是 EchoVideo 的 AI 个人助理。你可以像聊天一样向我提问，"
            "我会结合你的需求和有权访问的内容，帮你理解信息、整理思路。",
        ),
        (
            "business-capabilities",
            "8",
            ("你能做什么", "你会做什么", "你可以做什么", "你能帮我什么"),
            "我可以陪你讨论问题、整理思路和协助写作；也可以在权限允许的范围内，"
            "理解视频的采样画面，分析弹幕和评论，整理观众反馈、生成报告。\n"
            "如果你是视频作者，我还可以帮你生成智能评论和智能弹幕草稿；发布前会由你确认。"
            "视频理解受采样范围限制，分析结果也可能有遗漏，重要信息请结合原始内容核对。",
        ),
    ],
}
_DATE_HINT = "请选择最近 30 天内已经结束的一个自然日，可填写昨天、前天或 YYYY-MM-DD。"
_TARGET_HINT = "请指定一个视频编号，例如“视频1001”。"


def _catalog(entries: list) -> dict:
    catalog = {}
    ids = set()
    for identifier, version, questions, answer in entries:
        if not identifier or identifier in ids or not version or not questions or not answer:
            raise ValueError("Invalid FAQ")
        ids.add(identifier)
        for question in questions:
            for punctuation in ("", "？", "?"):
                key = question + punctuation
                if not question.strip() or key in catalog:
                    raise ValueError("Invalid FAQ question")
                catalog[key] = (identifier, version, answer)
    return catalog


_CATALOG = {mode: _catalog(entries) for mode, entries in _FAQ.items()}


def faq_match(svc, message):
    if svc.bridge.base_url is None:
        entries = _CATALOG["demo"]
    else:
        entries = getattr(getattr(svc, "settings", None), "faq_entries", None) or _CATALOG["business"]
    return entries.get(message.strip())


def _recall(message: str) -> bool:
    clean = re.sub(r"[\s，,。？?！!]", "", message)
    return (
        len(clean) <= 100
        and re.search(r"视频|结果|数据|弹幕|多少|几条|复述|重复|再说", clean) is not None
        and _RECALL.fullmatch(clean) is not None
    )


def matches(message: str, svc=None) -> bool:
    faq = faq_match(svc, message) if svc else any(message.strip() in c for c in _CATALOG.values())
    return (
        bool(faq)
        or _recall(message)
        or bool(_SEARCH.search(message))
        or "弹幕" in message
        or bool(_VIDEO.search(message))
        or bool(_CHANGE.fullmatch(message.strip()))
        or bool(_DAY_BACK.fullmatch(message.strip()))
    )


def _day(raw: str, today: date) -> date | None:
    try:
        if raw in windows.DAY_OFFSETS:
            offset = windows.DAY_OFFSETS[raw]
            return today - timedelta(days=offset) if offset else None
        parsed = date.fromisoformat(raw)
        if today - timedelta(days=30) <= parsed < today:
            return parsed
    except ValueError:
        pass
    return None


def _verified(data: dict, video: str, day: str, demo: bool) -> dict:
    version, source = (
        ("bullet-count-demo-v1", "synthetic-fixture")
        if demo
        else ("bullet-retained-created-v1", "mysql:bullet:retained-persisted-v1")
    )
    if (
        str(data.get("videoId")) != video
        or data.get("date") != day
        or data.get("metric") != "bullet_count"
        or data.get("timezone") != "Asia/Shanghai"
        or data.get("complete") is not True
        or data.get("demo") is not demo
        or data.get("metricVersion") != version
        or data.get("source") != source
    ):
        raise AgentError("INVALID_EVIDENCE")
    return {
        "videoId": int(video),
        "date": day,
        "metric": "bullet_count",
        "value": count(data.get("value")),
        "metricVersion": version,
        "source": source,
        "dataAsOf": instant(data.get("dataAsOf")),
        "timezone": "Asia/Shanghai",
        "complete": True,
        "demo": demo,
    }


def previous_video(task: Task) -> str | None:
    """Use the directly preceding authorized answer, never a prompt, page hint or draft choice."""
    prior = task.previous
    video = prior.get("videoId")
    receipts = prior.get("evidence") or []
    if (
        prior.get("status") != "SUCCEEDED"
        or not valid_id(video)
        or not receipts
        or not prior.get("runId")
        or prior.get("sessionId", task.session_id) != task.session_id
        or (prior.get("answer") or {}).get("evidenceIds") != [r.get("id") for r in receipts]
    ):
        return None
    for receipt in receipts:
        owner = receipt.get("owner") or {}
        if (
            not receipt.get("id")
            or receipt.get("runId") != prior["runId"]
            or (owner.get("tenantId"), owner.get("userId")) != (task.principal.tenant, task.principal.user)
            or owner.get("readableVideoIds", owner.get("videoIds")) != [int(video)]
        ):
            return None
    return video


def _previous_metrics(task: Task, demo: bool) -> tuple[dict, ...]:
    """Verify the entire prior selection before inheriting even one calendar day."""
    prior = task.previous
    receipts = prior.get("evidence") or []
    video = previous_video(task)
    if not video or len(receipts) not in (1, 2):
        return ()
    facts = []
    for receipt in receipts:
        data = receipt.get("data")
        if receipt["owner"].get("videoIds") != [int(video)] or not isinstance(data, dict):
            return ()
        day = data.get("date")
        try:
            # An older receipt can still identify the video when the user gives a new date.
            # Apply the 30-day limit to the dates selected for this request in _bind_time.
            parsed = date.fromisoformat(day)
            if parsed.isoformat() != day or parsed >= task.today:
                return ()
            facts.append(_verified(data, video, day, demo))
        except (AgentError, TypeError, ValueError):
            return ()
    if len(facts) == 1:
        if prior.get("metricOwner") != task.principal.owner or prior.get("metricDate") != facts[0]["date"]:
            return ()
    else:
        dates = sorted({fact["date"] for fact in facts})
        if len(dates) != 2 or prior.get("comparedDates") != dates or receipts[0]["id"] == receipts[1]["id"]:
            return ()
    return tuple(facts)


async def _daily(bridge: Business, task: Task, vid: str, day: str, reuse: dict | None) -> Outcome:
    demo = bridge.base_url is None
    meta = {"videoId": vid, "metricDate": day, "metricOwner": task.principal.owner}
    if reuse is not None:
        data = reuse
        meta.update(sourceRunId=task.previous["runId"], sourceEvidenceId=task.previous["evidence"][0]["id"])
    else:
        data = (
            {
                "videoId": int(vid),
                "date": day,
                "metric": "bullet_count",
                "value": await bridge.demo_metric(day),
                "metricVersion": "bullet-count-demo-v1",
                "source": "synthetic-fixture",
                "dataAsOf": datetime.now(UTC).isoformat(),
                "timezone": "Asia/Shanghai",
                "complete": True,
                "demo": True,
            }
            if demo
            else await bridge.request(
                task.principal, "/metrics", params={"videoId": vid, "date": day, "metric": "bullet_count"}
            )
        )
    data = _verified(data, vid, day, demo)
    intro = "上轮查询的是" if reuse else ""
    text = f"{intro}视频 {vid} 在 {day} 的弹幕数为 {data['value']} 条。"
    return Outcome(
        text + ("（演示模拟数据）" if demo else ""),
        evidence=[{"id": f"ev_{uuid4()}", "data": data}],
        meta=meta,
        tools=[] if reuse else ["query_video_metrics"],
    )


def overview_window(task, message):
    now = windows.anchor(task)
    message = windows.normalize(message, task.today)
    if re.search(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}", message):
        return windows.parse(message, now)
    if re.search(r"\d{1,2}[:：]\d{1,2}|\d点|[早晚]上|凌晨|上午|下午", message):
        raise AgentError("INVALID_ANALYSIS_RANGE")
    return windows.parse(message, now)


def unsupported_day_filter(text: str, *, comparison: bool) -> bool:
    """Validate whole-day constraints before saving, planning or executing a metric."""
    # Stripping dates first would turn "排除昨天" into a harmless-looking "排除".
    if windows.EXCLUDED_TIME.search(text):
        return True
    remaining = _DATE.sub("", text)
    if comparison:
        remaining = re.sub("比较|对比", "", remaining)
    return bool(_OTHER_TIME.search(remaining))


def dataset(raw, query, demo):
    observed = raw.get("query")
    source = "synthetic-danmaku-fixture" if demo else "mysql:bullet:danmaku-retained-v1"
    if (
        not isinstance(observed, dict)
        or str(observed.get("videoId")) != str(query["videoId"])
        or observed.get("start") != query["start"]
        or observed.get("end") != query["end"]
        or raw.get("source") != source
        or raw.get("demo") is not demo
    ):
        raise AgentError("INVALID_EVIDENCE")
    total, senders = count(raw.get("totalMessages")), count(raw.get("uniqueSenders"))
    buckets = raw.get("buckets")
    if senders > total or not isinstance(buckets, list) or len(buckets) != 12:
        raise AgentError("INVALID_EVIDENCE")
    start, end = (datetime.fromisoformat(query[key]) for key in ("start", "end"))
    audience = raw.get("audience")
    if isinstance(audience, dict) and audience.get("activityStart") is not None:
        try:
            effective = datetime.fromisoformat(audience["activityStart"])
            if start != windows.ALL or effective.tzinfo or not start <= effective < end:
                raise ValueError
            start = effective
        except (ValueError, TypeError) as exc:
            raise AgentError("INVALID_EVIDENCE") from exc
    seconds = int((end - start).total_seconds())
    width = (seconds + 11) // 12
    counts = []
    for idx, bucket in enumerate(buckets):
        if not isinstance(bucket, dict) or count(bucket.get("index")) != idx:
            raise AgentError("INVALID_EVIDENCE")
        value = count(bucket.get("count"))
        if value and idx * width >= seconds:
            raise AgentError("INVALID_EVIDENCE")
        counts.append({"index": idx, "count": value})
    if sum(b["count"] for b in counts) != total:
        raise AgentError("INVALID_EVIDENCE")
    # No nicknames, per-viewer statistics or comment samples belong in a count receipt.
    return {
        "query": query,
        "totalMessages": total,
        "uniqueSenders": senders,
        "buckets": counts,
        "bucketStart": start.isoformat(),
        "dataAsOf": instant(raw.get("dataAsOf")),
        "source": source,
        "demo": demo,
    }


async def _overview(bridge: Business, task: Task, vid: str, window, *, default=False) -> Outcome:
    start, end = window
    query = {"videoId": int(vid), "start": start.isoformat(), "end": end.isoformat()}
    demo = bridge.base_url is None
    if demo:
        seconds = int((end - start).total_seconds())
        width = (seconds + 11) // 12
        values = [4, 5, 7, 10, 16, 22, 18, 13, 9, 7, 5, 4]
        buckets = [{"index": i, "count": n if width * i < seconds else 0} for i, n in enumerate(values)]
        total = sum(b["count"] for b in buckets)
        raw = dict(
            query=query,
            totalMessages=total,
            uniqueSenders=min(total, 35),
            buckets=buckets,
            dataAsOf=datetime.now(UTC).isoformat(),
            source="synthetic-danmaku-fixture",
            demo=True,
        )
    else:
        raw = await bridge.request(task.principal, "/danmaku-analysis", params=query, max_bytes=4194304)
    facts = dataset(raw, query, demo)
    scope = "全部留存" if start == windows.ALL else "近七天" if default else "指定区间"
    text = (
        f"视频 {vid} 从 {start} 到 {end}（上海时间，{scope}，不含终点）"
        f"的弹幕共 {facts['totalMessages']} 条，参与用户 {facts['uniqueSenders']} 人。"
    )
    return Outcome(
        text + ("（演示模拟数据）" if demo else ""),
        evidence=[{"analysis": facts}],
        tools=["query_danmaku"],
        meta={"videoId": vid},
    )


def clarify(hint: str, **meta) -> Outcome:
    return Outcome(clarification=hint, route="CLARIFY", meta={k: v for k, v in meta.items() if v is not None})


def listing(rows, more):
    items = {item["videoId"]: item for item in rows}
    if not items:
        return Outcome("未找到匹配的视频。", tools=["search_my_videos"])
    text = "\n".join(
        f"{i}. {vid} · {' '.join(r['title'].split())}" for i, (vid, r) in enumerate(items.items(), 1)
    )
    if more:
        text += "\n仍有未展示的候选，请缩小查询范围。"
    ids = list(items)
    access = [targets.VideoAccess(vid).metadata() for vid in ids]
    return Outcome(text, tools=["search_my_videos"], meta={"candidateIds": ids, "historyAccess": access})


def ordered_days(task: Task) -> bool:
    """An explicit enumeration, not an interval or an unqualified pair of dates."""
    from .feedback.scope import unquoted

    text = unquoted(task.message)
    order = _ORDER.search(text)
    if not order or _NO_ORDER.search(text[: order.start()]):
        return False
    return bool(_DAY_LIST.search(windows.normalize(text, task.today)))


def comparison(results, vid, *, ordered=False):
    facts = [out.evidence[0] for out in results]
    first, last = sorted((item["data"] for item in facts), key=lambda d: d["date"])
    delta = last["value"] - first["value"]
    change = "持平" if not delta else ("增加" if delta > 0 else "减少") + f"{abs(delta)} 条"
    # Only presentation follows the list. The delta and history are chronological.
    left, right = (facts[0]["data"], facts[1]["data"]) if ordered else (first, last)
    return Outcome(
        f"视频 {vid} 在 {left['date']} 留存弹幕 {left['value']} 条，"
        f"{right['date']} 为 {right['value']} 条，后一天较前一天{change}（上海时间）。"
        + ("（演示模拟数据）" if first["demo"] else ""),
        evidence=facts,
        tools=["query_video_metrics"] * 2,
        meta={"videoId": vid, "comparedDates": [first["date"], last["date"]]},
    )


_COMPARE_HINT = "请明确要比较的两个已结束的自然日，例如昨天和前天。"
_RANGE_HINT = "请提供最近 30 天内的有效时间范围，或明确选择全部留存弹幕。"


@dataclass(frozen=True, slots=True)
class MetricScope:
    """Resolved public constraints, independent of the model and tool arguments."""

    video_id: str | None
    dates: tuple[str, ...] = ()
    window: tuple[datetime, datetime] | None = None
    comparison: bool = False
    ordered: bool = False
    recall: bool = False
    default: bool = False
    search: str | None = None
    listing: bool = False
    problem: str | None = None

    @property
    def valid(self) -> bool:
        return (
            not self.problem
            and not self.listing
            and (self.video_id is not None or self.search is not None)
            and bool(self.dates or self.window)
        )


def _saved_window(pending, now):
    """Revalidate saved bounds without sliding the original admission time."""
    if "pendingRange" in pending:
        saved = pending["pendingRange"]
        start, end = (datetime.fromisoformat(value) for value in saved)
        return windows.validate(start, end, now, all_time=saved[0] == windows.ALL.isoformat())
    if pending.get("pendingOverview"):
        end = datetime.fromisoformat(pending["pendingOverview"])
        if end.tzinfo:
            end = end.astimezone(SHANGHAI).replace(tzinfo=None)
        end = end.replace(microsecond=0)
    else:
        end = now
    return windows.validate(end - timedelta(days=7), end, now)


def metric_scope(task: Task, *, demo: bool) -> MetricScope:
    """Bind a single request for direct execution, native planning and final verification."""
    message = windows.normalize(task.message.strip(), task.today)
    reply = (
        task.reply_to
        and task.reply_to == task.previous.get("runId")
        and task.previous.get("status") == "NEEDS_INPUT"
        and task.previous.get("metricPending")
    )
    pending = task.previous if reply else {}
    ordered = ordered_days(task) or pending.get("pendingDayOrder") is True
    compare = bool(
        ordered or re.search(r"对比|比较|分别|这两天|这2天", message) or pending.get("pendingCompare")
    )
    page = task.context.get("videoId")
    bound = pending.get("videoId")
    supplied = frozenset({message}) if reply and valid_id(message) else frozenset()
    target = targets.resolve(message, page, fallback=bound, supplied=supplied)
    vid = target.video_id
    if target.conflict:
        return MetricScope(
            None, comparison=compare, problem="视频编号有冲突或无效，请重新指定一个视频编号和查询日期。"
        )
    if bound and vid != bound:
        return MetricScope(
            None, comparison=compare, problem="当前视频与待补答的视频不一致，请重新指定视频和查询日期。"
        )

    dates = _DATE.findall(message)
    recall = _recall(message) and not (page and message.startswith(("这个视频", "该视频")))
    bare_day = bool(not reply and dates and _CHANGE.fullmatch(message))
    switching = bool(not reply and target.explicit and _SWITCH.fullmatch(message))
    date_followup = bool(dates and ("弹幕" in message or bare_day))
    step_back = bool(not task.reply_to and _DAY_BACK.fullmatch(message))
    history = _previous_metrics(task, demo) if recall or date_followup or switching or step_back else ()
    prior = history[0] if len(history) == 1 else None
    if step_back:
        if not prior or (vid and vid != str(prior["videoId"])):
            return MetricScope(None, problem="请明确要查询的视频编号和作为起点的单个日期。")
        # The previous receipt is the anchor even if the conversation crossed midnight.
        anchor = _day(prior["date"], task.today)
        if not anchor:
            return MetricScope(str(prior["videoId"]), problem=_DATE_HINT)
        day = anchor - timedelta(days=1)
        return _bind_time(task, MetricScope(str(prior["videoId"])), "", [day.isoformat()], {})
    if switching:
        # Carry dates only. The new target requires its own creator grant and fresh reads.
        if len(history) == 2 and not dates:
            return _bind_time(
                task, MetricScope(vid, comparison=True), "", sorted(fact["date"] for fact in history), {}
            )
        if not prior:
            return MetricScope(vid, problem="请说明需要查询的视频、指标和日期。")
        dates = dates or [prior["date"]]
        date_followup = True
    if recall:
        if prior is None or (vid and vid != str(prior["videoId"])):
            return MetricScope(None, problem="没有与当前视频匹配的上轮统计，请提供视频编号和日期。")
        dates = [prior["date"]]

    title = re.search(r"《([^》]{1,120})》", message)
    search = None
    if not target.explicit and (title or not vid and _SEARCH.search(message)):
        search = title[1] if title else ""
        if not dates and "弹幕" not in message:
            return MetricScope(vid, search=search, listing=True)
    elif not target.explicit:
        if date_followup and not prior:
            previous = previous_video(task)
            had_metrics = previous and (
                task.previous.get("comparedDates") or task.previous["evidence"][0].get("analysis")
            )
            if bare_day and (not had_metrics or (vid and vid != previous)):
                return MetricScope(None, problem="请说明这一天需要查询哪个视频的什么数据。")
            if had_metrics:
                vid = vid or previous
        if prior:
            if vid and vid != str(prior["videoId"]) and "弹幕" not in message:
                return MetricScope(None, problem="当前视频与上轮不一致。" + _TARGET_HINT)
            vid = vid or str(prior["videoId"])

    if not ("弹幕" in message or prior or reply or date_followup):
        return MetricScope(vid, problem="请说明要查哪个视频的弹幕数和日期。")
    scope = MetricScope(vid, comparison=compare, ordered=ordered, recall=recall, search=search)
    return _bind_time(task, scope, _VIDEO.sub("", message), dates, pending)


def _bind_time(task: Task, scope: MetricScope, stripped: str, dates: list[str], pending: dict) -> MetricScope:
    """Only an unqualified query can reach the rolling seven-day default."""
    compare = scope.comparison
    if not compare and not scope.recall:
        try:
            if window := overview_window(task, stripped):
                return replace(scope, window=window)
        except AgentError:
            return replace(scope, problem=_RANGE_HINT)

    if not dates:
        if "pendingDates" in pending:
            dates = pending["pendingDates"]
            if not isinstance(dates, list) or not dates:
                return replace(scope, problem=_COMPARE_HINT if compare else _DATE_HINT)
        elif "pendingDate" in pending:
            dates = [pending["pendingDate"]]
    if unsupported_day_filter(stripped, comparison=compare):
        return replace(scope, problem=_COMPARE_HINT if compare else _DATE_HINT)
    if compare or dates or pending.get("dateRequired"):
        days = [_day(raw, task.today) if isinstance(raw, str) else None for raw in dates]
        if None in days or len(days) != (2 if compare else 1) or len(set(days)) != len(days):
            return replace(scope, problem=_COMPARE_HINT if compare else _DATE_HINT)
        return replace(scope, dates=tuple(day.isoformat() for day in days))
    try:
        window = _saved_window(pending, windows.anchor(task))
    except (AgentError, TypeError, ValueError, OverflowError):
        return replace(scope, problem=_RANGE_HINT)
    return replace(scope, window=window, default="pendingRange" not in pending)


def _pending(scope: MetricScope, hint: str) -> Outcome:
    return clarify(
        hint,
        metricPending=not scope.listing,
        videoId=scope.video_id,
        pendingCompare=scope.comparison,
        pendingDayOrder=scope.ordered or None,
        pendingDate=scope.dates[0] if len(scope.dates) == 1 else None,
        pendingDates=list(scope.dates) or None,
        pendingRange=[v.isoformat() for v in scope.window] if scope.window and not scope.default else None,
        pendingOverview=scope.window[1].isoformat() if scope.default else None,
        dateRequired=bool(scope.problem),
    )


async def execute(svc, task: Task) -> Outcome:
    bridge, p, message = svc.bridge, task.principal, task.message.strip()
    demo = bridge.base_url is None
    faq = faq_match(svc, message)
    if faq:
        if demo and p.tenant != "demo":
            raise AgentError("FORBIDDEN", 403)
        identifier, version, text = faq
        return Outcome(text, route="FAQ", meta={"faqId": identifier, "faqVersion": version})

    scope = metric_scope(task, demo=demo)
    vid = scope.video_id
    if scope.search is not None:
        result = await bridge.search(p, scope.search)
        values = result["items"]
        if not values:
            return _pending(scope, "未找到匹配的视频。" + _TARGET_HINT)
        if scope.listing:
            return listing(values, result["hasMore"])
        if len(values) != 1 or result["hasMore"] or vid and values[0]["videoId"] != vid:
            return _pending(
                scope, "请从候选中指定一个视频编号，候选为 " + "、".join(v["videoId"] for v in values)
            )
        vid = values[0]["videoId"]
        scope = replace(scope, video_id=vid)
    if scope.problem:
        return _pending(scope, scope.problem)
    if not vid:
        return _pending(scope, _TARGET_HINT)
    out = await _execute_metric(bridge, task, scope)
    window = tuple(d.isoformat() for d in scope.window) if scope.window else None
    constraints.metrics(out, vid, scope.dates, window, demo)
    return out


async def _execute_metric(bridge: Business, task: Task, scope: MetricScope) -> Outcome:
    vid, p = scope.video_id, task.principal
    access = targets.VideoAccess(vid)
    await access.require(bridge, p)
    if scope.window:
        return await _overview(bridge, task, vid, scope.window, default=scope.default)
    if scope.comparison:
        results = []
        for selected in scope.dates if scope.ordered else sorted(scope.dates):
            await access.require(bridge, p)
            results.append(await _daily(bridge, task, vid, selected, None))
        return comparison(results, vid, ordered=scope.ordered)
    if scope.recall:
        history = _previous_metrics(task, bridge.base_url is None)
        if len(history) != 1:
            raise AgentError("INVALID_EVIDENCE")
        return await _daily(bridge, task, vid, scope.dates[0], history[0])
    return await _daily(bridge, task, vid, scope.dates[0], None)
