"""Bind an authorized video to a day, a frozen collection range, or a prior receipt."""

import re
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from . import windows
from .business import SHANGHAI, Business, count, instant, valid_id
from .contracts import AgentError, Outcome, Task

_VIDEO_NUMBER = (
    r"([0-9]+)(?![0-9.\-/年月]|\s*(?:秒|s\b|分(?!析|别)|[:：]\d"
    r"|[到至~～—–-]\s*第?\d+(?:\.\d+)?\s*(?:秒|s\b)))"
)
_ID_LABEL = r"(?:/video/|(?:视频|直播间)\s*(?:ID|编号|序号|#)|编号为|(?<![a-z0-9_])video_?id)"
_LABELLED_TARGET = re.compile(_ID_LABEL + r"\s*(?=[:：=#为0-9a-z_+\-])", re.IGNORECASE)
_VIDEO = re.compile(
    rf"(?:{_ID_LABEL}|(?:视频|直播间)(?:\s*号)?)\s*[:：=#为]?\s*" + _VIDEO_NUMBER,
    re.IGNORECASE,
)
_ALSO_VIDEO = re.compile(
    r"\s*(?:和|与|及|以及|还有|、|，|,|&)\s*#?" + _VIDEO_NUMBER + r"(?!\s*[日号条个句])",
    re.IGNORECASE,
)
_DATE = re.compile(r"昨天|前天|今天|明天|(?<![0-9])[0-9]{4}-[0-9]{2}-[0-9]{2}(?![0-9])")
_CHANGE = re.compile(
    r"(?:那\s*)?(?:改查|改为|改成|改到|换成|再查(?:一下)?|同一(?:个|条)?视频|那个视频|刚才的视频|它)?"
    r"\s*(?:" + _DATE.pattern + "|" + windows.SHORT_DAY + r")\s*(?:的?呢|怎么样)?[。？?]?"
)
_SWITCH = re.compile(
    rf"(?:那|(?:那)?(?:换成|改查|换到|改成|再查))?\s*{_VIDEO.pattern}"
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
            "可查询视频弹幕数、分析反馈并生成报告。试试“视频1001昨天有多少条弹幕？”演示环境使用模拟数据。",
        )
    ],
    "business": [
        (
            "business-identity",
            "1",
            ("你是谁", "你叫什么", "你是什么"),
            "我是 EchoVideo 的 AI 个人助理，可以在你有权访问的范围内整理信息。",
        ),
        (
            "business-capabilities",
            "8",
            ("你能做什么", "你会做什么", "你可以做什么", "你能帮我什么"),
            "我能帮你查找自己的视频、查询弹幕数、分析视频和观众反馈。草稿由你预览并另行确认。",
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


def explicit_ids(message: str) -> set[str]:
    """A list like 视频1001和1002 names both targets even if only one is labelled."""
    ids = set()
    for match in _VIDEO.finditer(message):
        ids.add(match[1])
        while extra := _ALSO_VIDEO.match(message, match.end()):
            ids.add(extra[1])
            match = extra
    return ids


def unresolved_id(message: str) -> bool:
    """An explicit but unusable identifier must not fall back to page or history."""
    for label in _LABELLED_TARGET.finditer(message):
        value = _VIDEO.match(message, label.start())
        if not value or not valid_id(value[1]) or re.match(r"[a-zA-Z_]", message[value.end() :]):
            return True
    return False


def _recall(message: str) -> bool:
    clean = re.sub(r"[\s，,。？?！!]", "", message)
    return (
        len(clean) <= 100
        and re.search(r"视频|结果|数据|弹幕|多少|几条|复述|重复|再说", clean) is not None
        and _RECALL.fullmatch(clean) is not None
    )


def matches(message: str) -> bool:
    return (
        any(message.strip() in catalog for catalog in _CATALOG.values())
        or _recall(message)
        or bool(_SEARCH.search(message))
        or "弹幕" in message
        or bool(_VIDEO.search(message))
        or bool(_CHANGE.fullmatch(message.strip()))
    )


def _day(raw: str, today: date) -> date | None:
    try:
        if raw in ("昨天", "前天"):
            return today - timedelta(days=1 if raw == "昨天" else 2)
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


def _previous(task: Task, demo: bool) -> dict | None:
    prior = task.previous
    receipts = prior.get("evidence") or []
    video, day = previous_video(task), prior.get("metricDate")
    if not video or not day or len(receipts) != 1 or prior.get("metricOwner") != task.principal.owner:
        return None
    receipt = receipts[0]
    if int(video) not in (receipt.get("owner") or {}).get("videoIds", []):
        return None
    try:
        return _verified(receipt.get("data") or {}, video, day, demo)
    except AgentError:
        return None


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


async def _overview(bridge: Business, task: Task, vid: str, window=None) -> Outcome:
    now = windows.anchor(task)
    start, end = window or (now - timedelta(days=7), now)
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
    scope = "全部留存" if start == windows.ALL else "指定区间" if window else "近七天"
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
    access = [{"videoId": vid, "readable": False} for vid in ids]
    return Outcome(text, tools=["search_my_videos"], meta={"candidateIds": ids, "historyAccess": access})


def comparison(results, vid):
    facts = [out.evidence[0] for out in results]
    first, last = sorted((item["data"] for item in facts), key=lambda d: d["date"])
    delta = last["value"] - first["value"]
    change = "持平" if not delta else ("增加" if delta > 0 else "减少") + f"{abs(delta)} 条"
    return Outcome(
        f"视频 {vid} 在 {first['date']} 留存弹幕 {first['value']} 条，"
        f"{last['date']} 为 {last['value']} 条，后一天较前一天{change}（上海时间）。"
        + ("（演示模拟数据）" if first["demo"] else ""),
        evidence=facts,
        tools=["query_video_metrics"] * 2,
        meta={"videoId": vid, "comparedDates": [first["date"], last["date"]]},
    )


async def execute(svc, task: Task) -> Outcome:
    bridge, p, message = svc.bridge, task.principal, task.message.strip()
    demo = bridge.base_url is None
    message = windows.normalize(message, task.today)
    faq = _CATALOG["demo" if demo else "business"].get(message)
    if faq:
        if demo and p.tenant != "demo":
            raise AgentError("FORBIDDEN", 403)
        identifier, version, text = faq
        return Outcome(text, route="FAQ", meta={"faqId": identifier, "faqVersion": version})

    reply = (
        task.reply_to
        and task.reply_to == task.previous.get("runId")
        and task.previous.get("status") == "NEEDS_INPUT"
        and task.previous.get("metricPending")
    )
    page = task.context.get("videoId")
    targets = explicit_ids(message)
    if reply and valid_id(message):
        targets.add(message)
    if len(targets) > 1 or (targets and page and page not in targets) or not all(map(valid_id, targets)):
        return clarify("视频编号有冲突或无效。" + _TARGET_HINT, metricPending=True)
    vid = next(iter(targets), page)
    dates = _DATE.findall(message)
    recall = _recall(message) and not (page and message.startswith(("这个视频", "该视频")))
    bare_day = bool(not reply and dates and _CHANGE.fullmatch(message))
    switching = bool(not reply and targets and _SWITCH.fullmatch(message))
    date_followup = bool(dates and ("弹幕" in message or bare_day))
    prior = _previous(task, demo) if recall or date_followup or switching else None
    if switching:
        # Only the day carries across a named target change. Re-authorize the
        # new id and issue a fresh read even when it has the same metric value.
        if not prior:
            return clarify("请说明需要查询的视频、指标和日期。")
        dates = dates or [prior["date"]]
        date_followup = True
    if recall and (prior is None or (vid and vid != str(prior["videoId"]))):
        return clarify("没有与当前视频匹配的上轮统计，请提供视频编号和日期。", metricPending=True)

    compare = (
        re.search(r"对比|比较|分别|这两天|这2天", message) or reply and task.previous.get("pendingCompare")
    )
    stripped = _VIDEO.sub("", message)
    other = unsupported_day_filter(stripped, comparison=bool(compare))
    date_required = reply and task.previous.get("dateRequired")
    title = re.search(r"《([^》]{1,120})》", message)
    if not targets and (title or not vid and _SEARCH.search(message)):
        result = await bridge.search(p, title[1] if title else "")
        values = result["items"]
        if not values:
            return clarify(
                "未找到匹配的视频。" + _TARGET_HINT,
                metricPending="弹幕" in message,
                dateRequired=bool(dates or other or date_required),
            )
        if not dates and "弹幕" not in message:
            return listing(values, result["hasMore"])
        if len(values) != 1 or result["hasMore"] or vid and values[0]["videoId"] != vid:
            pending = _day(dates[0], task.today) if len(dates) == 1 and not other and not compare else None
            return clarify(
                "请从候选中指定一个视频编号，候选为 " + "、".join(v["videoId"] for v in values),
                metricPending=True,
                pendingDate=pending.isoformat() if pending else None,
                dateRequired=bool((dates or other or date_required) and not pending),
                pendingCompare=bool(compare),
            )
        vid = values[0]["videoId"]

    if date_followup and not prior and not targets:
        bound = previous_video(task)
        had_metrics = bound and (
            task.previous.get("comparedDates") or task.previous["evidence"][0].get("analysis")
        )
        if bare_day and (not had_metrics or (vid and vid != bound)):
            return clarify("请说明这一天需要查询哪个视频的什么数据。")
        if had_metrics:
            vid = vid or bound
    if prior and not targets:
        if vid and vid != str(prior["videoId"]) and "弹幕" not in message:
            return clarify("当前视频与上轮不一致。" + _TARGET_HINT, metricPending=True)
        vid = vid or str(prior["videoId"])
    if reply:
        if vid and (bound := task.previous.get("videoId")) and vid != bound:
            return clarify("当前视频与待补答的视频不一致，请重新指定视频和查询日期。")
        vid = vid or task.previous.get("videoId")
        if not dates and task.previous.get("pendingDates"):
            dates = task.previous["pendingDates"]
        if not dates and task.previous.get("pendingDate"):
            dates = [task.previous["pendingDate"]]

    if not ("弹幕" in message or prior or reply or date_followup):
        return clarify("请说明要查哪个视频的弹幕数和日期。", metricPending=True, videoId=vid)
    window = None
    if not compare and not recall:
        try:
            window = overview_window(task, stripped)
        except AgentError:
            return clarify(
                "请提供最近 30 天内的有效时间范围，或明确选择全部留存弹幕。",
                metricPending=True,
                videoId=vid,
                dateRequired=True,
            )
        if not window and reply and not dates and task.previous.get("pendingRange"):
            window = windows.validate(
                *(datetime.fromisoformat(v) for v in task.previous["pendingRange"]),
                windows.anchor(task),
                all_time=task.previous["pendingRange"][0] == windows.ALL.isoformat(),
            )
    if not vid:
        if window:
            return clarify(_TARGET_HINT, metricPending=True, pendingRange=[v.isoformat() for v in window])
        days = [_day(item, task.today) for item in dates]
        pending = [str(d) for d in days] if days and None not in days else []
        if other or len(days) > 1 and not compare:
            pending = []
        return clarify(
            _TARGET_HINT,
            metricPending=True,
            pendingDate=pending[0] if len(pending) == 1 else None,
            pendingDates=pending or None,
            pendingCompare=bool(compare),
            dateRequired=bool((dates or other or date_required) and not pending),
            pendingOverview=(task.previous.get("pendingOverview") if reply else None)
            or (task.requested_at.isoformat() if task.requested_at else None),
        )
    await bridge.require(p, vid)
    if window:
        return await _overview(bridge, task, vid, window)
    if compare and len(dates) == 2:
        days = [_day(item, task.today) for item in dates]
        if None not in days and days[0] != days[1] and not other:
            results = []
            for selected in sorted(days):
                await bridge.require(p, vid)
                results.append(await _daily(bridge, task, vid, selected.isoformat(), None))
            return comparison(results, vid)
    if compare:
        return clarify(
            "请明确要比较的两个已结束的自然日，例如昨天和前天。",
            metricPending=True,
            videoId=vid,
            dateRequired=True,
            pendingCompare=True,
        )
    if not dates and not recall and not other and not date_required:
        if reply and task.previous.get("pendingOverview"):
            anchor = datetime.fromisoformat(task.previous["pendingOverview"])
            if not anchor.tzinfo:
                anchor = anchor.replace(tzinfo=SHANGHAI)
            task = replace(task, requested_at=anchor)
        return await _overview(bridge, task, vid)
    if recall:
        dates = [prior["date"]]
    day = _day(dates[0], task.today) if len(dates) == 1 else None
    if day is None or other:
        return clarify(_DATE_HINT, metricPending=True, videoId=vid, dateRequired=True)
    return await _daily(bridge, task, vid, day.isoformat(), prior if recall else None)
