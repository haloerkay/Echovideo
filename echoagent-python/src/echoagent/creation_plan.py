"""Issue minimal, run-local creation grants after fresh plan-v1 binding."""

from dataclasses import replace
from datetime import datetime

from . import draft_plan, history, interaction, plan_proposal, preparation, query, targets, windows
from .contracts import AgentError, Outcome
from .creation_scope import POSITION
from .feedback import workflow as audience
from .feedback.scope import parse
from .native_plan import Plan
from .video.bridge import changed, normalize_source, video

ACTIONS = {"video", "video_report", "feedback", "report", "history", "draft"}


async def _original(svc, task):
    """An explicitly named video may refer to an older report in this session."""
    target = targets.resolve(task.message, task.context.get("videoId"))
    previous_report = any(
        (e.get("feedback") or {}).get("artifactId") for e in task.previous.get("evidence", [])
    )
    if (
        not target.video_id
        or (target.video_id == query.previous_video(task) and previous_report)
        or not history.matches(task.message)
        or history._VIDEO_REPORT.search(task.message)
    ):
        return task
    job = await history.latest_job(svc, task, report=True)
    if not job:
        return task
    row = await svc.record(task.principal, job["job_id"])
    snap = row["snapshot"]
    if snap["sessionId"] != task.session_id or snap["runId"] != job["job_id"]:
        raise AgentError("RESULT_NOT_FOUND", 404)
    return replace(
        task,
        previous={
            **row["meta"],
            **{key: snap[key] for key in ("sessionId", "runId", "status", "answer")},
            "evidence": row["evidence"],
        },
    )


def _request(scope, task):
    windows.validate(
        datetime.fromisoformat(scope["start"]), datetime.fromisoformat(scope["end"]), windows.anchor(task)
    )
    return {
        "videoId": scope["video_id"],
        "start": scope["start"],
        "end": scope["end"],
        "sources": list(scope["sources"]),
    }


async def _report(svc, task, scope, vid):
    original = task.previous
    receipt = original["evidence"][0]
    eid, rid, aid = receipt["id"], original["runId"], receipt["feedback"]["artifactId"]
    facts, _, _ = await history.authorized_source(svc, task, rid, eid, aid)
    # A historical window need not be within the last 30 days. Never re-export it.
    if facts != receipt["feedback"] or facts["request"] != {
        "videoId": int(vid),
        "start": scope["start"],
        "end": scope["end"],
        "sources": list(scope["sources"]),
    }:
        raise AgentError("INVALID_EVIDENCE")
    return Plan(
        "report",
        "resource-discovery",
        {"read_report", "read_result"},
        {"run_id": rid, "artifact_id": aid},
        vid,
        (original.get("videoEvidence") or {}).get("sourceVersion"),
        autonomous=True,
        source_evidence=eid,
    )


async def _clip(svc, task, scope, vid, step):
    unpositioned = not any(key in scope for key in ("start_ms", "anchor_ms", "full_video"))
    # A video-level comment has no playback point. Use one verified opening frame,
    # never an inferred segment, an audio track or a whole-video request.
    opening = (
        unpositioned
        and scope.get("kind") == "COMMENT"
        and not POSITION.search(draft_plan.parse(task.message).material)
    )
    if unpositioned and not opening:
        return plan_proposal._ask("playback")
    source = normalize_source(await video(svc).source(task.principal, vid), vid)
    duration, version = source["durationMs"], source["sourceVersion"]
    changed(task.context.get("sourceVersion", version) == version)
    if step.provenance.get("start_ms") == "history" and query.previous_video(task) == vid:
        changed(task.previous["videoEvidence"]["sourceVersion"] == version)
    if opening:
        return dict(start_ms=0, end_ms=1, opening_frame=True), version
    if scope.get("full_video"):
        start, end = 0, duration
    elif "anchor_ms" in scope:
        end = scope["anchor_ms"]
        start = max(0, end - 30_000)
    else:
        start, end = scope["start_ms"], scope["end_ms"]
    if (
        type(start) is not int
        or type(end) is not int
        or not 0 <= start < end <= min(duration, start + 120_000)
    ):
        return plan_proposal._ask("playback")
    return dict(start_ms=start, end_ms=end), version


async def bind(svc, task, prepared, proposal):
    action = proposal.intent
    if not svc.settings.autonomous or action not in ACTIONS or len(proposal.steps) != 1:
        raise AgentError("INVALID_PLAN_PROPOSAL")
    if action == "history":
        if prepared != preparation.prepare(task):
            raise AgentError("STALE_PREPARATION")
        original = await _original(svc, task)
        if original is not task:
            # Rebind only the same, already parsed proposal. No additional model call.
            if any(ref.startswith("history_") for ref in proposal.steps[0].fact_refs):
                return plan_proposal._ask("history")
            task, prepared = original, preparation.prepare(original)
    bound = await plan_proposal.compile_proposal(svc, task, prepared, proposal)
    if isinstance(bound, Outcome):
        return bound
    if bound.version != "bound-v1" or bound.intent != action or len(bound.steps) != 1:
        raise AgentError("INVALID_PLAN_PROPOSAL")
    step = bound.steps[0]
    scope = step.conditions
    if step.action != action or step.depends_on or not step.skill or type(scope.get("video_id")) is not int:
        raise AgentError("INVALID_PLAN_PROPOSAL")
    vid = str(scope["video_id"])
    if action == "history":
        return await _report(svc, task, scope, vid)

    cond = {"video_id": int(vid)}
    tools = set()
    version = None
    if action in {"feedback", "report"}:
        report, vision = action == "report", scope["vision"]
        if (
            not vision
            and audience.require_visual(svc, task.message)
            and parse(task.message).visual is not False
        ):
            return query.clarify("请指定要结合的画面区间，或说明只分析留言。", reason="visual_consent")
        cond.update(request=_request(scope, task), report=report, vision=vision)
        kind = "feedback"
        tools.update(
            {"prepare_feedback_materials", "generate_feedback_report"} if report else {"analyze_feedback"}
        )
    elif action == "draft":
        kind = "draft"
        count = scope.get("count")
        if type(count) is not int or not 1 <= count <= 10:
            return plan_proposal._ask("count")
        cond.update(kind=scope["kind"], item_count=count, feedback=scope["feedback"])
        tools.add(interaction._TOOLS[scope["kind"]])
        if scope["feedback"]:
            cond["feedback_request"] = _request(scope, task)
            tools.add("analyze_feedback")
    else:
        kind = "video"
        cond["report"] = action == "video_report"
        if cond["report"]:
            tools.add("create_video_report")
    if kind != "feedback" or cond["vision"]:
        clip = await _clip(svc, task, scope, vid, step)
        if isinstance(clip, Outcome):
            return clip
        interval, version = clip
        cond.update(interval)
        tools.add("analyze_video_content")
    return Plan(kind, step.skill, tools, cond, vid, version, autonomous=True)
