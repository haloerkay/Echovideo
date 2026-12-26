"""Offer a report on the immediately preceding verified quick response only."""

import re

from ..business import java_length
from ..contracts import AgentError, Outcome
from ..ledger import fingerprint
from . import scope
from .reading import RANKED
from .snapshot import Receipt
from .stores import JOBS, persist, save_chunks

NUDGE = "\n\n如果需要完整报告，回复「帮我生成报告」就行。"
_UPGRADE = re.compile(r"(?:好(?:的|啊)?[，, ]*)?(?:请)?帮我生成(?:一份)?(?:完整)?报告[。！!]?")
_ALREADY = ("帮你生成报告", "帮我生成报告", "整理成报告")


def requested(task):
    return not task.reply_to and bool(_UPGRADE.fullmatch(task.message.strip()))


def _binding(job):
    return fingerprint(
        [
            job.get(k)
            for k in (
                "job_id",
                "evidence_id",
                "request",
                "manifest",
                "focus",
                "video",
                "required_version",
                "feedback_only",
                "video_fallback_reason",
                "video_interval",
                "demo",
            )
        ]
    )


def offer(row, job, result, original=""):
    """Apply presentation once, before sealing the handoff used for crash recovery."""
    from ..actions import _NO_REPORT

    policy = row["snapshot"]["executionPolicy"]["business"]
    if (
        row.get("compound")
        or result.artifacts
        or result.clarification
        or policy.get("feedbackRequireVisual")
        and not (job.get("video") or job.get("feedback_only"))
        or len(result.evidence) != 1
        or job.get("report_requested")
        or not result.text.strip()
        or any(x in result.text for x in _ALREADY)
        or java_length(result.text + NUDGE) > 8000
        or any(
            _NO_REPORT.search(scope.unquoted(m))
            for m in (row["request"]["message"], job.get("instruction", ""), original)
        )
    ):
        return
    facts = result.evidence[0].get("feedback", {})
    if not (
        facts.get("status") == "READY"
        and facts.get("topics")
        or facts.get("protocol") == RANKED
        and facts.get("originals")
        or facts.get("playback")
        and facts["counts"]["danmaku"]
    ):
        return
    result.meta["feedbackOffer"] = _binding(job)
    result.text += NUDGE


async def upgrade(svc, task):
    from ..history import authorized_source
    from .workflow import _execute_job, new_job

    prior = task.previous
    rid = prior.get("runId")
    if not rid or prior.get("status") != "SUCCEEDED" or prior.get("feedbackRunId") != rid:
        return Outcome(clarification="请指定要生成报告的视频、留言来源和日期范围。", route="CLARIFY")
    proof = prior.get("feedbackOffer")
    if not proof:
        return Outcome(clarification="请重新说明报告范围，避免沿用其他任务的条件。", route="CLARIFY")
    owner = task.principal.owner
    source = await svc.store.get(owner, JOBS, rid)
    if not source or source.get("artifact_id") or proof != _binding(source):
        raise AgentError("INVALID_EVIDENCE")
    vid = str(source["request"]["videoId"])
    if task.context.get("videoId", vid) != vid:
        return Outcome(clarification="当前页面已换片，请重新指定报告范围。", route="CLARIFY")
    facts, rows, _ = await authorized_source(svc, task, rid, source["evidence_id"], None)
    if facts.get("snapshotHash") != fingerprint(source["manifest"]):
        raise AgentError("INVALID_EVIDENCE")
    if svc.settings.feedback_require_visual and not (source.get("video") or source.get("feedback_only")):
        return Outcome(clarification="请明确只用原有留言生成报告，或指定可结合的画面区间。", route="CLARIFY")
    job = await svc.store.get(owner, JOBS, task.run_id)
    if job:
        if job.get("upgrade_from") != rid or job["request"] != source["request"] or not job.get("manifest"):
            raise AgentError("INVALID_OPERATION_STATE")
    else:
        job = new_job(svc, task, source["request"])
        job.update(
            workflow="feedback-v2",
            instruction=task.message,
            upgrade_from=rid,
            report_requested=True,
            feedback_only=not source.get("video"),
            include_visual=False,
            require_visual=False,
            force_refresh=False,
        )
        # The source snapshot stays owned by its original run. Never export a later
        # window or infer consent for a new visual analysis from the short reply.
        for key in ("focus", "required_version", "video", "video_interval", "video_fallback_reason"):
            if key in source:
                job[key] = source[key]
        if video := job.get("video"):
            job["required_version"] = video["sourceVersion"]
        receipt = Receipt.model_validate(source["manifest"]["receipt"])
        job["manifest"] = await save_chunks(svc.store, owner, job, rows, receipt)
        await persist(svc.store, owner, job)
    return await _execute_job(svc, task, task.message, vid)
