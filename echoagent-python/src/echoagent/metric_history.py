"""Host-only cross-turn metric bindings for the autonomous planner.

Resolve selectors against the admitted session prefix, never model text, chat
summaries or arbitrary run IDs. Only the selected ID and day may reach a new read.
"""

import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from . import history, query, targets, windows
from .business import SHANGHAI, valid_id
from .contracts import Outcome, Task
from .feedback.scope import unquoted

_FIRST_VIDEO = re.compile(r"(?:第[一1][个部条]|最(?:早|初)的?那?[个部条]?)(?:视频|作品)")
_FIRST_DAY = re.compile(
    r"(?:头一次|第[一1][次轮]|最(?:早|初)的?(?:那[次轮])?)(?:问|查询?|统计)?过?的?(?:日期|那天|日子)"
)
_REQUEST = r"(?:请|帮我|给我)?(?:还是|改查|换到|切回|换回|再查|查一下|查询?|看一下|看|按|用)?"
_SELECT = re.compile(
    rf"{_REQUEST}(?:视频)?(?P<video>[0-9]+)(?:按|用|还是)?"
    r"(?:(?:刚才|刚刚|上次|上轮)的?(?:日期|那天)|同一[日天]|日期不变)?(?:吧|呢)?"
)
_REFERENCE = re.compile(
    rf"{_REQUEST}(?:{_FIRST_VIDEO.pattern}(?:的|还是|按|改查)?)?"
    rf"(?:{_FIRST_DAY.pattern}|{query._DATE.pattern}|同一天)?"
    r"(?:的?弹幕(?:数|条数|总条数|计数|数量))?(?:吧|呢|怎么样)?"
)
_ASK = "无法核实唯一的历史视频和统计日期。请重新提供一个本人视频编号和一个已结束的自然日。"


@dataclass(frozen=True, slots=True)
class _Reference:
    owner: str
    session: str
    run: str
    reply: str | None
    message: str
    video: str
    day: str
    # Rechecking must never silently select a replacement answer or a different prefix.
    lineage: tuple


def _normalized(message):
    return windows.proposal_days(message).strip(" ，。；,;")


def bound(task):
    """Transient typed marker. No JSON metadata, model output or checkpoint can issue one."""
    ref = task.previous.get("metricReference")
    if (
        isinstance(ref, _Reference)
        and (ref.owner, ref.session, ref.run, ref.reply)
        == (task.principal.owner, task.session_id, task.run_id, task.reply_to)
        and ref.message == _normalized(task.message)
        and task.context.get("videoId", ref.video) == ref.video
    ):
        return ref
    return None


async def _prefix(svc, task):
    """One coherent bounded read. No bridge calls while holding the store lock."""
    owner = task.principal.owner
    async with svc.store.transaction() as tx:
        session = await tx.get(owner, "sessions", task.session_id)
        ids = session["runs"] if session else []
        if (
            len(ids) < 2
            or ids[-1] != task.run_id
            or ids[-2] != task.previous.get("runId")
            or len(set(ids)) != len(ids)
            or not task.reply_to
            and len(ids) > history._WINDOW + 1
        ):
            return ()
        start = len(ids) - 2 if task.reply_to else 0
        rows = await tx.get_many(owner, "runs", ids[start:])
    ordered = []
    for i, rid in enumerate(ids[start:], start):
        row = rows.get(rid)
        snap = row["snapshot"] if row else {}
        if (snap.get("runId"), snap.get("sessionId"), snap.get("turnSeq")) != (
            rid,
            task.session_id,
            i + 1,
        ) or row["previous"] != (ids[i - 1] if i else None):
            return ()
        ordered.append(row)
    current = ordered.pop()
    req = current["request"]
    if (
        req["message"] != task.message
        or req.get("context", {}) != task.context
        or req.get("replyToRunId") != task.reply_to
        or datetime.fromisoformat(current["snapshot"]["createdAt"]) != task.requested_at
    ):
        return ()
    return ordered


def _confirmed(row, status):
    snap = row["snapshot"]
    last = row["events"][-1]
    return (
        snap["status"] == status
        and last["type"] == "DONE"
        and last["data"]["run_id"] == snap["runId"]
        and last["data"]["status"] == status
        and row["messages"][0]["runId"] == snap["runId"]
        and row["messages"][0]["role"] == "USER"
        and row["messages"][0]["text"] == row["request"]["message"]
    )


def _pending(task, prior, text, demo):
    from . import read_bindings

    snap, req, meta = prior["snapshot"], prior["request"], prior["meta"]
    done = datetime.fromisoformat(prior["events"][-1]["at"])
    requested = datetime.fromisoformat(snap["createdAt"])
    selection = _SELECT.fullmatch(text)
    if (
        not selection
        or not valid_id(vid := selection["video"])
        or task.reply_to != snap["runId"]
        or task.previous.get("status") != "NEEDS_INPUT"
        or task.previous.get("message") != req["message"]
        or not _confirmed(prior, "NEEDS_INPUT")
        or not requested <= done <= task.requested_at < done + timedelta(hours=24)
        or req.get("context")
        or req.get("replyToRunId")
        or meta.get("videoId")
        or meta.get("taskChoices")
        or prior["evidence"]
        or not (
            meta.get("metricPending")
            or meta.get("reason") == "metric_scope"
            or prior.get("planning") == dict(mode="clarify", intent="clarify", reason="missing")
        )
        or unquoted(req["message"]) != req["message"]
    ):
        return None
    # "前天这一天" restates a calendar day. Always resolve relative time at the
    # original admission instant, even when the user answered past midnight.
    original = re.sub(rf"({query._DATE.pattern})\s*(?:这|那)一天", r"\1", _normalized(req["message"]))
    source = Task(
        task.reply_to,
        task.session_id,
        task.principal,
        original,
        {},
        requested.astimezone(SHANGHAI).date(),
        requested_at=requested,
    )
    scope = query.metric_scope(source, demo=demo)
    if scope.video_id or len(scope.dates) != 1 or scope.problem or scope.search is not None:
        return None
    day = scope.dates[0]
    if (
        meta.get("pendingDate") not in (None, day)
        or meta.get("pendingDates") not in (None, [day])
        or meta.get("pendingCompare")
        or meta.get("pendingRange")
        or not read_bindings.statistics(source, vid, demo=demo, overview=False)
    ):
        return None
    return vid, day, ((task.reply_to, req["message"], done),)


def _reference(task, rows, text, demo):
    if not _REFERENCE.fullmatch(text):
        return None
    lineage = []
    for row in rows:
        snap, meta = row["snapshot"], row["meta"]
        if (
            not _confirmed(row, "SUCCEEDED")
            or meta.get("readable", False) is not False
            or "query_video_metrics" not in row["tools"]
        ):
            return None
        previous = {
            **meta,
            **{key: snap[key] for key in ("runId", "sessionId", "status", "answer")},
            "evidence": row["evidence"],
        }
        facts = query._previous_metrics(replace(task, previous=previous), demo)
        if not facts:
            return None
        lineage.append(
            (
                snap["runId"],
                tuple(snap["answer"]["evidenceIds"]),
                meta["videoId"],
                tuple(fact["date"] for fact in facts),
            )
        )
    if not _FIRST_VIDEO.search(text) and len({entry[2] for entry in lineage}) != 1:
        # The first date alone cannot arbitrate between two different videos.
        return None
    if _FIRST_DAY.search(text):
        dates = lineage[0][3]
    elif "同一天" in text:
        dates = lineage[-1][3]
    elif explicit := query._DATE.findall(text):
        dates = explicit
    else:
        dates = tuple({d for entry in lineage for d in entry[3]})
    if len(dates) != 1 or not (day := query._day(dates[0], task.today)):
        return None
    return lineage[0][2], day.isoformat(), tuple(lineage)


async def enrich(svc, task: Task) -> Task | Outcome:
    """Select one missing-target reply or one explicit first-turn reference."""
    prior = task.previous
    text = re.sub(r"[\s，,。！？!?]", "", _normalized(task.message))
    if task.reply_to:
        if not (
            prior.get("reason") == "metric_scope"
            or prior.get("metricPending")
            and not prior.get("videoId")
            and not prior.get("candidateIds")
            or _SELECT.fullmatch(text)
            and "弹幕" in prior.get("message", "")
            and not (prior.get("taskChoices") or prior.get("candidateIds") or prior.get("videoId"))
        ):
            return task
    elif not (_FIRST_VIDEO.search(text) or _FIRST_DAY.search(text)):
        return task
    ask = query.clarify(_ASK)
    if unquoted(task.message) != task.message or re.search(r"\d[\s，,。！？!?]+\d", task.message):
        return ask
    demo = svc.bridge.base_url is None
    try:
        rows = await _prefix(svc, task)
        if not rows:
            return ask
        resolved = (
            _pending(task, rows[-1], text, demo) if task.reply_to else _reference(task, rows, text, demo)
        )
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError):
        # Incomplete or malformed persisted inputs never justify a substitute target.
        return ask
    if not resolved:
        return ask
    vid, day, lineage = resolved
    if task.context.get("videoId", vid) != vid or not query._day(day, task.today):
        return ask
    if task.reply_to:
        await targets.VideoAccess(vid).require(svc.bridge, task.principal)
    else:
        for row in rows:
            await history.authorized_meta(svc, task.principal, row)
    ref = _Reference(
        task.principal.owner,
        task.session_id,
        task.run_id,
        task.reply_to,
        _normalized(task.message),
        vid,
        day,
        lineage,
    )
    return replace(task, previous={**task.previous, "metricReference": ref})


async def recheck(svc, task):
    """Reject a changed prefix or revoked dependency during proposal generation."""
    ref = bound(task)
    if not ref:
        return False
    original = {k: v for k, v in task.previous.items() if k != "metricReference"}
    fresh = await enrich(svc, replace(task, previous=original))
    return isinstance(fresh, Task) and bound(fresh) == ref
