"""The subset of PreparedTask consumed by the Vue workspace.

Build only from persisted host receipts, never from a planner's tool proposal.
The browser uses this for display. Actual draft writes reauthorize separately.
"""

from .contracts import AgentError

_DRAFT_TOOLS = {"prepare_creator_interactions", "prepare_comment_draft", "prepare_danmaku_draft"}


async def task_view(store, p, row):
    snap = row["snapshot"]
    rid = snap["runId"]
    video = row["meta"].get("videoId")
    evidence = row["evidence"]
    if not video or not evidence:
        return None
    conditions = {"video_id": int(video)}
    if _DRAFT_TOOLS.intersection(row["tools"]):
        draft = await store.get(p.owner, "creator_drafts", rid)
        material = next((item for item in evidence if item.get("videoContent")), None)
        if (
            not draft
            or not material
            or draft.get("kind") not in {"COMMENT", "DANMAKU"}
            or (draft["runId"], draft["tenantId"], draft["userId"], str(draft["videoId"]))
            != (rid, p.tenant, p.user, str(video))
            or draft["basis"]["videoEvidenceId"] != material["id"]
            or draft["interval"] != [material["videoContent"].get(key) for key in ("startMs", "endMs")]
        ):
            raise AgentError("INVALID_EVIDENCE")
        start, end = draft["interval"]
        conditions.update(kind=draft["kind"], start_ms=start, end_ms=end)
        kind = "creator.draft"
    elif len(evidence) == 1 and (data := evidence[0].get("data")) and data.get("metric") == "bullet_count":
        if str(data.get("videoId")) != str(video) or not data.get("date"):
            return None
        conditions.update(date=data["date"], metric="bullet_count")
        kind = "video.metric"
    elif row["meta"].get("feedbackRunId") == rid and any(item.get("feedback") for item in evidence):
        job = await store.get(p.owner, "feedback_jobs", rid)
        request = (job or {}).get("request") or {}
        if str(request.get("videoId")) != str(video) or not request.get("start") or not request.get("end"):
            return None
        kind = {
            frozenset(["COMMENT"]): "comments.analysis",
            frozenset(["DANMAKU"]): "danmaku.report",
            frozenset(["COMMENT", "DANMAKU"]): "audience.report",
        }.get(frozenset(request.get("sources", [])))
        if not kind or not any(e.get("feedback", {}).get("url") for e in evidence):
            return None
        conditions.update(start=request["start"], end=request["end"])
    else:
        return None
    return dict(
        runId=rid,
        originalQuery=row["request"]["message"],
        timezone="Asia/Shanghai",
        specification=dict(type=kind, conditions=conditions),
    )
