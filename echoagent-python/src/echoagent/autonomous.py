"""Opt-in planning. A rejected proposal never restarts the legacy planner."""

import re

from . import (
    compound,
    creation_plan,
    joint_recognition,
    metric_history,
    native_dialog,
    native_plan,
    plan_proposal,
    planning,
    preparation,
    query,
    read_bindings,
    targets,
    windows,
)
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
    private = (
        plan_proposal._WRITTEN.search(text)
        or "草稿" in text
        or continuing_metric
        and not re.search("画面|转写|镜头|剧情|视频内容", text)
    )

    async def authorize():
        if target.video_id:
            await targets.VideoAccess(target.video_id, readable=not private).require(
                svc.bridge, task.principal
            )
        elif private and (prior := query.previous_video(task)):
            await targets.VideoAccess(prior).require(svc.bridge, task.principal)

    async def recheck():
        # The snapshot may have expired during the durable reservation or the first attempt.
        principal = await svc.bridge.principal(task.principal.token)
        if principal.owner != task.principal.owner:
            raise AgentError("FORBIDDEN", 403)
        await authorize()
        if task.previous:
            if metric_history.bound(task):
                if not await metric_history.recheck(svc, task):
                    raise AgentError("FORBIDDEN", 403)
            else:
                current = await svc.store.get(task.principal.owner, "runs", task.run_id)
                if not current or (await svc.prepare(task.principal, current)).previous != task.previous:
                    raise AgentError("FORBIDDEN", 403)
        await usage.get().checkpoint()

    await authorize()
    if svc.settings.joint_recognition:
        if "sources" in prepared.missing and plan_proposal._WRITTEN.search(text):
            return query.clarify("请核对评论、弹幕和画面的使用限制。"), "clarify", "clarify", "conflict"
        hints = joint_recognition.conditions(task, prepared, demo=svc.bridge.base_url is None)
        proposal = await svc.model.propose(hints, joint_recheck=recheck)
    else:
        proposal = await svc.model.propose(prepared)
    await usage.get().checkpoint()
    intent = proposal.intent
    if metric_history.bound(task) and (
        intent != "metric"
        or len(proposal.steps) != 1
        or proposal.steps[0].action != "metric"
        or not await metric_history.recheck(svc, task)
    ):
        return query.clarify("请核对之前查询的视频和日期。"), "clarify", intent, "metric_reference"
    goals = planning._steps(task.message)
    # Legacy task selection groups directory reads and counts into the same
    # domain. A single proposed step cannot silently absorb either extra goal.
    extra_goal = "弹幕" in text and re.search(
        r"(?:顺便|另外|并且?|还要|同时|再|以及)(?:帮我|给我)?(?:列|搜|查|看).{0,16}"
        r"(?:我的?(?:投稿|视频|作品)|目录|列表|转发|点赞|收藏|播放量)",
        text,
    )
    if intent == "compound" and compound.eligible(task, proposal):
        bound = await plan_proposal.compile_proposal(svc, task, prepared, proposal, defer_transcript=True)
        if isinstance(bound, Outcome):
            return bound, "clarify", intent, bound.meta.get("reason", "step_scope")
        return compound.Sequence(task, proposal, bound), "autonomous", intent, None
    if intent == "compound" or len(proposal.steps) > 1 or goals or extra_goal:
        return await _choose(svc, task, goals), "compound", intent, "selection_required"
    if proposal.needs_clarification:
        question = (
            joint_recognition.clarification(proposal)
            if svc.settings.joint_recognition
            else "请补充要处理的目标、视频和时间范围。"
        )
        return query.clarify(question), "clarify", intent, proposal.reason
    if intent == "history" and not task.previous:
        # No proposal can turn a missing historical document into a fresh report.
        return planning.Selection(task, "history"), "host_fallback", intent, "history"
    if intent in creation_plan.ACTIONS:
        plan = await creation_plan.bind(svc, task, prepared, proposal)
    elif intent in native_plan.READS:
        plan = await native_plan.bind_read(svc, task, prepared, proposal)
    else:
        # A mislabeled transcript or chat may not re-route a rejected creation
        # request to the legacy planner with broader tools.
        checked = await plan_proposal.compile_proposal(svc, task, prepared, proposal)
        if isinstance(checked, Outcome):
            return checked, "clarify", intent, checked.meta.get("reason", "unbound")
        return planning.Selection(task, "conversation"), "host_fallback", intent, "domain"
    if isinstance(plan, Outcome):
        return plan, "clarify", intent, plan.meta.get("reason", "unbound")
    domain = {
        "report": "history",
        "video": "video",
        "transcript": "video",
        "draft": "interaction",
        "feedback": "feedback",
    }
    return planning.Selection(task, domain.get(plan.kind, "query"), plan), "autonomous", intent, None


async def resolve(svc, task):
    if native_dialog.sensitive(task.message) or (
        svc.settings.joint_recognition and joint_recognition.private_text(task.message)
    ):
        await svc.ledger.planning(task, "blocked", reason="sensitive")
        return query.clarify("请移除凭证等敏感信息后重新说明任务。")
    try:
        enriched = await metric_history.enrich(svc, task)
        if isinstance(enriched, Outcome):
            await svc.ledger.planning(task, "clarify", intent="metric", reason="metric_reference")
            return enriched
        task = enriched
        if task.reply_to and not metric_history.bound(task):
            # Consent, menu selections and pending subjects remain bound to their prior run.
            await svc.ledger.planning(task, "host_fallback", reason="reply")
            return await planning.resolve(svc, task)
        if not task.reply_to and (
            native_dialog.spoken_scope(task.message) or windows.publication_requested(task.message)
        ):
            await svc.ledger.planning(task, "host_fallback", reason="video_discovery")
            return await planning.resolve(svc, task)
        decision, mode, intent, reason = await _propose(svc, task)
    except AgentError as error:
        await svc.ledger.planning(
            task, "blocked" if error.code == "FORBIDDEN" else "error", reason=error.code
        )
        raise
    await svc.ledger.planning(task, mode, intent=intent, reason=reason)
    return decision
