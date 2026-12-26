"""The subset of PreparedTask consumed by the Vue workspace.

Build only from persisted host receipts, never from a planner's tool proposal.
The browser uses this for display. Actual draft writes reauthorize separately.
"""

from .contracts import AgentError

SEMANTICS_VERSION = "echovideo-python-v9"
AUTONOMOUS_VERSION = "echovideo-python-v9-autonomous-v3"
ADAPTIVE_VERSION = "echovideo-python-v9-adaptive-v1"
JOINT_VERSION = "echovideo-python-v9-autonomous-v4"
PLANNERS = (AUTONOMOUS_VERSION, ADAPTIVE_VERSION, JOINT_VERSION)
EXPERIMENTS = ("echovideo-python-v9-autonomous-v1", "echovideo-python-v9-autonomous-v2", *PLANNERS)
PROJECTED = ("echovideo-python-v7.1", "echovideo-python-v8", SEMANTICS_VERSION, *EXPERIMENTS)
_DRAFT_TOOLS = {"prepare_creator_interactions", "prepare_comment_draft", "prepare_danmaku_draft"}


async def task_view(store, p, row, *, display=False):
    snap = row["snapshot"]
    rid = snap["runId"]
    video = row["meta"].get("videoId")
    evidence = row["evidence"]
    current = snap.get("executionPolicy", {}).get("semanticsVersion") in PROJECTED
    if (
        display
        and current
        and snap["status"] == "SUCCEEDED"
        and row["meta"].get("plainChat")
        and not video
        and not evidence
        and not row["tools"]
    ):
        return dict(
            runId=rid,
            originalQuery=row["request"]["message"],
            timezone="Asia/Shanghai",
            specification=dict(type="conversation", conditions={}),
        )
    if not video or not evidence:
        return None
    conditions = {"video_id": int(video)}
    if _DRAFT_TOOLS.intersection(row["tools"]):
        draft = await store.get(p.owner, "creator_drafts", rid)
        clips = (item for item in evidence if item.get("videoContent"))
        if row["meta"].get("compound") and draft:
            clips = (item for item in clips if item["id"] == draft["basis"]["videoEvidenceId"])
        material = next(clips, None)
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
    elif len(evidence) == 1 and "query_danmaku" in row["tools"] and (analysis := evidence[0].get("analysis")):
        scope = analysis.get("query") or {}
        if str(scope.get("videoId")) != str(video) or not scope.get("start") or not scope.get("end"):
            return None
        kind = "danmaku.overview"
        conditions.update(start=scope["start"], end=scope["end"])
    elif "analyze_video_content" in row["tools"] and all(item.get("videoContent") for item in evidence):
        parts = [item["videoContent"] for item in evidence]
        reference = row["meta"].get("videoEvidence") or {}
        if not reference.get("sourceVersion") or any(
            str(part.get("videoId")) != str(video)
            or part.get("sourceVersion") != reference["sourceVersion"]
            or type(part.get("startMs")) is not int
            or type(part.get("endMs")) is not int
            or not 0 <= part["startMs"] < part["endMs"] <= 3600000
            for part in parts
        ):
            return None
        kind = "video.content"
        first, *later = sorted(parts, key=lambda part: part["startMs"])
        end = first["endMs"]
        for part in later:
            if part["startMs"] > end:
                return None
            end = max(end, part["endMs"])
        conditions.update(start_ms=first["startMs"], end_ms=end)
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
        receipt = next((e for e in evidence if e.get("id") == job.get("evidence_id")), None)
        feedback = (receipt or {}).get("feedback") or {}
        if not kind or (
            current
            and (
                job.get("job_id") != rid or feedback.get("jobId") != rid or feedback.get("request") != request
            )
        ):
            return None
        if not feedback.get("url"):
            # An analysis can be delivered without an HTML report. Only infer a
            # display type from a single-source receipt belonging to this job.
            if not current or job.get("artifact_id"):
                return None
            kind = {"comments.analysis": "comments.analysis", "danmaku.report": "danmaku.overview"}.get(kind)
            if not kind:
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
