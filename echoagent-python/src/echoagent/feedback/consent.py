"""Bind a feedback-only confirmation to one authorized snapshot, never to a free-text query."""

import re
from datetime import UTC, datetime, timedelta

from ..contracts import AgentError, Outcome
from ..ledger import fingerprint
from .stores import JOBS, load_chunks, save_chunks

_SCOPE = {("COMMENT", "DANMAKU"): "评论和弹幕", ("COMMENT",): "评论", ("DANMAKU",): "弹幕"}
_ACCEPT = re.compile(r"(?:请)?(?:只|仅)(?:看|分析|依据|使用)(评论和弹幕|弹幕和评论|评论|弹幕)[。！! ]*")
_DECLINE = re.compile(r"(?:不了|不用了|先不(?:用|做)了?|取消|算了|稍后再试)[。！! ]*")


def text_only(message):
    return bool(_ACCEPT.fullmatch(message.strip()))


def requested_sources(message):
    scopes = {
        answer[1].replace("弹幕和评论", "评论和弹幕")
        for clause in re.split(r"[，,。！？!?；;]", message)
        if (answer := _ACCEPT.fullmatch(clause.strip()))
    }
    if len(scopes) > 1:
        raise AgentError("INVALID_REQUEST")
    return next((list(key) for key, label in _SCOPE.items() if label in scopes), None)


def ask(job, ref):
    request = job["request"]
    sources = _SCOPE[tuple(request["sources"])]
    video_id = str(request["videoId"])
    meta = {"videoId": video_id, "feedbackPending": True, "feedbackConsent": ref}
    if version := job.get("required_version"):
        meta["videoEvidence"] = {"videoId": video_id, "sourceVersion": version}
    return Outcome(
        route="CLARIFY",
        clarification=(
            f"暂时没有可用的视频画面。视频 {video_id} 的{sources}已按上海时间 "
            f"{request['start']} 至 {request['end']}（不含终点）保存快照。"
            f"如同意只分析这批留言，请回复“只看{sources}”。也可以回复“取消”。"
        ),
        meta=meta,
    )


def digest(job):
    return fingerprint(
        [
            job["job_id"],
            job["request"],
            job["manifest"],
            job.get("required_version"),
            job.get("video_fallback_reason"),
            job.get("focus"),
            job.get("force_refresh"),
        ]
    )


def proposal(task, job):
    ref = {
        "id": task.run_id,
        "expires": ((task.requested_at or datetime.now(UTC)) + timedelta(hours=24)).isoformat(),
        "digest": digest(job),
    }
    return ask(job, ref)


async def resolve(svc, task):
    """Load the first clarification even after an ambiguous reply. Never shift its date window."""
    previous = task.previous
    ref = previous["feedbackConsent"]
    if previous.get("status") != "NEEDS_INPUT" or (task.reply_to and task.reply_to != previous["runId"]):
        raise AgentError("CLARIFICATION_CONFLICT", 409)
    if datetime.fromisoformat(ref["expires"]) <= datetime.now(UTC):
        raise AgentError("CLARIFICATION_CONFLICT", 409)
    source = await svc.record(task.principal, ref["id"])
    snap = source["snapshot"]
    job = await svc.store.get(task.principal.owner, JOBS, ref["id"])
    if (
        snap["sessionId"] != task.session_id
        or snap["status"] != "NEEDS_INPUT"
        or source["meta"].get("feedbackConsent") != ref
        or not job
        or job.get("job_id") != ref["id"]
        or job.get("phase") != "NEEDS_INPUT"
        or not job.get("manifest")
        or not job.get("video_fallback_reason")
        or job.get("video_reserved")
        or job.get("pending_call")
        or job.get("video")
        or digest(job) != ref["digest"]
    ):
        raise AgentError("INVALID_OPERATION_STATE")
    vid = str(job["request"]["videoId"])
    if task.context.get("videoId", vid) != vid:
        raise AgentError("CLARIFICATION_CONFLICT", 409)
    if (version := task.context.get("sourceVersion")) and version != job.get("required_version"):
        raise AgentError("VIDEO_VERSION_CHANGED", 409)
    await svc.bridge.require(task.principal, vid)
    text = task.message.strip()
    if _DECLINE.fullmatch(text):
        return Outcome("已取消本次报告，不会继续分析留言。", route="DIRECT")
    answer = _ACCEPT.fullmatch(text)
    if (
        not answer
        or answer[1].replace("弹幕和评论", "评论和弹幕") != _SCOPE[tuple(job["request"]["sources"])]
    ):
        return ask(job, ref)
    return job


async def copy_verified(svc, task, source, job):
    """Separate chunk keys so one job's cleanup cannot invalidate another's evidence."""
    owner = task.principal.owner
    rows, receipt = await load_chunks(svc.store, owner, source)
    await svc.bridge.require(task.principal, str(source["request"]["videoId"]))
    job["manifest"] = await save_chunks(svc.store, owner, job, rows, receipt)
    job["confirmed_from"] = source["job_id"]
    for field in ("required_version", "focus", "force_refresh", "video_fallback_reason"):
        if field in source:
            job[field] = source[field]
