"""Closed, single-purpose follow-ups to one delivered video.metric (Java MetricReference)."""

import re
from datetime import datetime

from . import constraints, query, targets, windows
from .business import SHANGHAI, java_length, valid_id
from .contracts import AgentError, Outcome, Task
from .ledger import fingerprint
from .message_visibility import guarded
from .storage_relational import check_run

_PRIOR = r"(?:刚才|刚刚|上一轮|上轮|上一次|上次|前面)"
_VIDEO = r"(?:查(?:询)?的|统计的)?是?(?:哪个|哪条|哪一个)视频(?:ID|编号)?"
_COUNT = r"弹幕(?:数(?:量)?|量)?(?:一共|总共)?(?:是|有|为)?(?:多少|几)条?"
_REPEAT = r"(?:只|请|再)?(?:复述|重复|再说|说|告诉我)(?:一下|一遍)?"
_RECALL = re.compile(
    rf"请?(?:{_PRIOR}的?(?:{_VIDEO}(?:和?{_COUNT})?"
    rf"|(?:查到的|查的|查询的|统计的)?(?:那个视频|视频)?的?{_COUNT}"
    rf"|(?:查到的|查询的)?(?:结果|数据)(?:是什么|是多少)?)"
    rf"|{_PRIOR}的?(?:视频编号|视频ID)(?:和弹幕数(?:量)?)?(?:是什么|是多少)?"
    rf"|{_REPEAT}{_PRIOR}的?(?:查询|查到的|查询的)?(?:弹幕数(?:量)?|结果|数据)"
    rf"|(?:那个视频|这个视频|该视频|它)的?{_COUNT})(?:呢|来着)?(?:{_REPEAT}{_PRIOR}的?(?:结果|数据))?"
)
_CHANGE = re.compile(
    r"(?:那|再查(?:一下)?|换成|改为|改成|同一视频|同一个视频|那个视频|它|刚才的视频|刚才那个视频)?"
    r"(昨天|前天|大前天|今天|[0-9]{4}-[0-9]{2}-[0-9]{2})"
    rf"的?(?:弹幕数(?:量)?|{_COUNT})?(?:呢|怎么样)?"
)
_TOOL = "query_video_metrics"
_MISSING = "上轮没有可核验的弹幕统计。请提供视频编号和日期，我可以重新查询。"
_DATE = "请选择最近 30 天内已经结束的一个自然日。"


def _focused(task):
    return any(key in task.previous for key in ("metricDate", "metricOwner", "comparedDates"))


def _parse(task: Task) -> str | None:
    """An empty date means recall. Extra constraints, named targets and replies stay in preparation."""
    if task.reply_to or java_length(task.message) > 100:
        return None
    if re.search(r"[0-9-][\s，,。？?！!]+[0-9-]", task.message):
        return None  # Do not join fragments into a valid ISO date.
    text = windows.proposal_days(re.sub(r"[\s，,。？?！!]", "", task.message))
    if _RECALL.fullmatch(text):
        return ""
    if (change := _CHANGE.fullmatch(text)) and change[1] != text:
        # A standalone day and measure can start a new request. Preserve the normal
        # page binding and pending date when the video still needs to be supplied.
        if text.startswith(change[1]) and not text.endswith(("呢", "怎么样")) and not _focused(task):
            return None
        return change[1]
    return None


def matches(task: Task) -> bool:
    return _parse(task) is not None


def _verified(task, prior, current, ids, demo):
    """Confirm the selection and its published evidence. Never parse the prior answer as data."""
    rid = task.previous["runId"]
    check_run(prior, rid)
    check_run(current, task.run_id)
    snap, now, req = prior["snapshot"], current["snapshot"], current["request"]
    meta = prior["meta"]
    if (
        ids[-2:] != [rid, task.run_id]
        or current["previous"] != rid
        or not (snap["turnSeq"] + 1 == now["turnSeq"] == len(ids))
        or not (snap["sessionId"] == now["sessionId"] == task.session_id == task.previous["sessionId"])
        or now["status"] != "RUNNING"
        or req["message"] != task.message
        or req.get("context", {}) != task.context
        or req.get("replyToRunId")
        or datetime.fromisoformat(now["createdAt"]).astimezone(SHANGHAI).date() != task.today
        or snap["status"] != "SUCCEEDED"
        or prior["events"][-2]["type"] != "ANSWER"
        or prior["events"][-2]["data"] != snap["answer"]
        or meta.get("readable", False) is not False
        or "compound" in meta
        or guarded(prior)
        or "javaHistory" in prior
    ):
        return None
    expected = {
        **meta,
        "message": prior["request"]["message"],
        "context": prior["request"].get("context", {}),
        "evidence": prior["evidence"],
        **{k: snap[k] for k in ("status", "answer", "runId", "sessionId", "clarification")},
    }
    if fingerprint(expected) != fingerprint(task.previous):
        return None
    facts = query._previous_metrics(task, demo)
    if len(facts) != 1:
        return None
    fact = facts[0]
    if _TOOL not in prior["tools"] and not (
        prior["previous"] and meta.get("sourceRunId") == prior["previous"] and meta.get("sourceEvidenceId")
    ):
        return None
    spec = snap["task"]
    conditions = {"video_id": fact["videoId"], "date": fact["date"], "metric": "bullet_count"}
    if (
        spec["runId"] != rid
        or spec["originalQuery"] != prior["request"]["message"]
        or spec["timezone"] != "Asia/Shanghai"
        or spec["specification"] != {"type": "video.metric", "conditions": conditions}
    ):
        return None
    return fact


async def _source(svc, task):
    # Service.prepare has already checked the previous turn. Re-read both ledger positions
    # after the external grant check. Read no older turn, even in a long session.
    owner, rid = task.principal.owner, task.previous.get("runId")
    vid = task.previous.get("videoId")
    if (
        not rid
        or not valid_id(vid)
        or task.previous.get("sessionId") != task.session_id
        or task.previous.get("metricOwner") != owner
        or task.context.get("videoId", vid) != vid
    ):
        return None
    await targets.VideoAccess(vid).require(svc.bridge, task.principal)
    async with svc.store.transaction() as tx:
        await tx.guard_owner(owner)
        session = await tx.get(owner, "sessions", task.session_id)
        rows = await tx.get_many(owner, "runs", [rid, task.run_id])
    try:
        return _verified(task, rows[rid], rows[task.run_id], session["runs"], svc.bridge.base_url is None)
    except (AgentError, KeyError, IndexError, TypeError, ValueError, AttributeError):
        return None


async def resolve(svc, task: Task) -> Outcome | None:
    requested = _parse(task)
    if requested is None:
        return None
    if not _focused(task) and ("弹幕" not in task.message or requested and task.context):
        return None
    fact = await _source(svc, task)
    if not fact:
        await svc.ledger.planning(task, "clarify", intent="metric", reason="NO_VERIFIED_METRIC")
        return query.clarify(_MISSING, metricPending=True)
    day = query._day(requested or fact["date"], task.today)
    vid = str(fact["videoId"])
    if day is None:
        await svc.ledger.planning(task, "clarify", intent="metric", reason="METRIC_DATE_UNAVAILABLE")
        return query.clarify(_DATE, metricPending=True, videoId=vid, dateRequired=True)
    reason = "INHERITED_VIDEO_NEW_DATE" if requested else "VERIFIED_PREVIOUS_METRIC"
    await svc.ledger.planning(task, "adaptive", intent="metric", reason=reason)
    # Seal dispatch before a fresh read. A direct outcome only ever resumes at DECIDE.
    call = await svc.tool_event(task, _TOOL, "start") if requested else None
    try:
        out = await query._daily(svc.bridge, task, vid, day.isoformat(), None if requested else fact)
        constraints.metrics(out, vid, (day.isoformat(),), None, svc.bridge.base_url is None)
        if requested:
            constraints.require(out.tools == [_TOOL] and "sourceRunId" not in out.meta)
        else:
            constraints.require(
                not out.tools
                and out.evidence[0]["data"] == fact
                and out.meta.get("sourceRunId") == task.previous["runId"]
                and out.meta.get("sourceEvidenceId") == task.previous["evidence"][0]["id"]
            )
    except Exception:
        if call:
            await svc.tool_event(task, _TOOL, "error", call)
        raise
    if call:
        await svc.tool_event(task, _TOOL, "success", call)
    return out
