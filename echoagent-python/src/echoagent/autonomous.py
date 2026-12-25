"""Opt-in read-only planning. A rejected proposal never restarts the legacy planner."""

import re

from . import native_dialog, native_plan, planning, preparation, query, read_bindings, targets
from .contracts import AgentError, Outcome
from .feedback.scope import unquoted
from .model import usage


async def _choose(svc, task, goals):
    if isinstance(goals, Outcome):
        return goals
    if goals:
        return await planning._choose(svc, task, goals)
    return query.clarify("这次有多个步骤，请先单独说明要处理的一项任务。")


async def _propose(svc, task):
    prepared = preparation.prepare(task)
    # A current page or an explicit private read must not resubmit a revoked target.
    # A public video question does not require creator access.
    text = read_bindings.normalize_target(unquoted(task.message))
    supplied = frozenset(f.value for f in prepared.facts if f.ref == "video")
    target = targets.resolve(text, task.context.get("videoId"), supplied=supplied)
    if target.conflict or "unambiguous_video" in prepared.missing:
        return query.clarify("请先明确一个视频编号，并核对当前页面。"), "blocked", None, "video_conflict"
    continuing_metric = task.previous.get("metricDate") or task.previous.get("comparedDates")
    if target.video_id and (
        any(word in text for word in ("弹幕", "评论", "反馈", "草稿"))
        or continuing_metric
        and not re.search("画面|转写|镜头|剧情|视频内容", text)
    ):
        await targets.VideoAccess(target.video_id).require(svc.bridge, task.principal)

    proposal = await svc.model.propose(prepared)
    await usage.get().checkpoint()
    intent = proposal.intent
    goals = planning._steps(task.message)
    # Legacy task selection groups directory reads and counts into the same
    # domain. A single proposed step cannot silently absorb either extra goal.
    extra_goal = "弹幕" in text and re.search(
        r"(?:顺便|另外|并且?|还要|同时|再|以及)(?:帮我|给我)?(?:列|搜|查|看).{0,16}"
        r"(?:我的?(?:投稿|视频|作品)|目录|列表|转发|点赞|收藏|播放量)",
        text,
    )
    if intent == "compound" or len(proposal.steps) > 1 or goals or extra_goal:
        return await _choose(svc, task, goals), "compound", intent, "selection_required"
    if proposal.needs_clarification:
        return query.clarify("请补充要处理的目标、视频和时间范围。"), "clarify", intent, proposal.reason
    if intent not in native_plan.READS:
        # Only the original input may enter the legacy path. No arguments, skill or
        # grants are transferred from an unsupported proposal.
        return None, "host_fallback", intent, "domain"
    plan = await native_plan.bind_read(svc, task, prepared, proposal)
    if isinstance(plan, Outcome):
        return plan, "clarify", intent, plan.meta.get("reason", "unbound")
    return planning.Selection(task, "query", plan), "autonomous", intent, None


async def resolve(svc, task):
    if native_dialog.sensitive(task.message):
        await svc.ledger.planning(task, "blocked", reason="sensitive")
        return query.clarify("请移除凭证等敏感信息后重新说明任务。")
    if task.reply_to:
        # Consent, menu selections and pending subjects remain bound to their prior run.
        await svc.ledger.planning(task, "host_fallback", reason="reply")
        return await planning.resolve(svc, task)
    try:
        decision, mode, intent, reason = await _propose(svc, task)
    except AgentError as error:
        await svc.ledger.planning(
            task, "blocked" if error.code == "FORBIDDEN" else "error", reason=error.code
        )
        raise
    await svc.ledger.planning(task, mode, intent=intent, reason=reason)
    if decision is None:
        return await planning.resolve(svc, task)
    return decision
