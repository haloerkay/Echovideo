"""Freeze the user's request before offering any domain-specific calls."""

import re
from dataclasses import dataclass, field
from datetime import date, datetime

from . import history, interaction, plan_proposal, query, targets, windows
from .business import java_length, valid_id
from .contracts import AgentError, Outcome
from .feedback import workflow as audience
from .feedback.scope import parse, unquoted
from .history_detail import Proof
from .video import chat
from .video.playback import Playback


@dataclass
class Plan:
    kind: str
    skill: str
    tools: set[str]
    conditions: dict = field(default_factory=dict)
    vid: str | None = None
    source_version: str | None = None
    autonomous: bool = False
    source_evidence: str | None = None
    transcript_origin: dict | None = None
    detail: Proof | None = None

    @property
    def skills(self):
        # Plain conversation can clarify, but cannot activate a business skill.
        return set() if self.kind == "chat" and not self.tools else {self.skill}

    @property
    def waiting(self):
        return self.kind == "feedback"

    @property
    def access(self):
        if not self.vid:
            return {}
        if self.kind == "transcript" and self.transcript_origin:
            # A private no-audio receipt needs ownership again at every read.
            access = targets.VideoAccess(self.vid, readable="identity" in self.transcript_origin)
            return {**access.metadata(), "videoEvidence": self.transcript_origin}
        return targets.VideoAccess.for_kind(self.vid, self.kind).metadata(self.source_version)


READS = {
    "metric": ("video-metrics", "query_video_metrics"),
    "overview": ("danmaku-analysis", "query_danmaku"),
    "catalog": ("resource-discovery", "search_my_videos"),
}


async def bind_read(svc, task, prepared, proposal):
    """Only a fresh, complete single-goal compilation can issue a run-local grant."""
    if not svc.settings.autonomous or proposal.intent not in READS or len(proposal.steps) != 1:
        raise AgentError("INVALID_PLAN_PROPOSAL")
    bound = await plan_proposal.compile_proposal(svc, task, prepared, proposal)
    if isinstance(bound, Outcome):
        return bound
    kind = proposal.intent
    skill, tool = READS[kind]
    if (
        bound.version != "bound-v1"
        or bound.intent != kind
        or len(bound.steps) != 1
        or bound.steps[0].action != kind
        or bound.steps[0].depends_on
        or bound.steps[0].skill != skill
    ):
        raise AgentError("INVALID_PLAN_PROPOSAL")
    scope = dict(bound.steps[0].conditions)
    vid = None
    if kind == "catalog":
        if (
            set(scope) - {"query", "offset", "limit", "start_date", "end_date"}
            or not {"offset", "limit"} <= scope.keys()
        ):
            raise AgentError("INVALID_PLAN_PROPOSAL")
    else:
        vid = str(scope.get("video_id"))
        if not valid_id(vid) or type(scope["video_id"]) is not int:
            raise AgentError("INVALID_PLAN_PROPOSAL")
        if kind == "metric":
            days = scope.get("dates", ())
            if (
                set(scope) != {"video_id", "dates", "metric"}
                or scope["metric"] != "bullet_count"
                or not 1 <= len(days) <= 2
                or len(set(days)) != len(days)
                or not all(1 <= (task.today - date.fromisoformat(day)).days <= 30 for day in days)
            ):
                raise AgentError("INVALID_PLAN_PROPOSAL")
            scope["dates"] = list(days)
        else:
            if set(scope) != {"video_id", "start", "end"}:
                raise AgentError("INVALID_PLAN_PROPOSAL")
            # The experimental path cannot expand a request to all retained data.
            windows.validate(
                datetime.fromisoformat(scope["start"]),
                datetime.fromisoformat(scope["end"]),
                windows.anchor(task),
            )
    return Plan(kind, skill, {tool}, scope, vid, autonomous=True)


async def freeze(svc, t, target):
    if target == "conversation":
        return Plan("chat", "resource-discovery", set())
    if target == "model":
        return Plan("chat", "resource-discovery", {"search_my_videos"})
    if not svc.model or not svc.settings.model_first or t.reply_to:
        return None
    message = t.message.strip()
    if target == "feedback" and (
        audience.direct_read(message) or audience.require_visual(svc, message) or audience.text_only(message)
    ):
        return None
    page = t.context.get("videoId")
    subject = targets.resolve(message, page)
    if subject.conflict:
        return None
    vid = subject.video_id

    if target == "history":
        if match := history._MESSAGES.search(message):
            term = message[match.end() :].strip(' ，。？?：:「」“”"')
            if java_length(term) > history.MAX_QUERY or "\x00" in term:
                return None
            return Plan("history", "resource-discovery", {"read_history"}, {"query": term})
        return await historical(svc, t, vid)
    if target == "feedback" and audience._SEARCH.search(message):
        if "报告" in message and re.search(r"刚才|刚刚|上次|上轮|上一轮|历史|之前", message):
            return await historical(svc, t, vid)
        return None
    if not vid:
        if target == "query" and query._SEARCH.search(message) and "弹幕" not in message:
            return Plan("catalog", "resource-discovery", {"search_my_videos"})
        return None

    cond = {"video_id": int(vid)}
    if target == "query":
        if "弹幕" not in message or query._recall(message) or "《" in message:
            return None
        scope = query.metric_scope(t, demo=svc.settings.bridge_url is None)
        if not scope.valid or scope.video_id != vid:
            return None
        if scope.window:
            start, end = scope.window
            cond.update(start=start.isoformat(), end=end.isoformat())
            return Plan("overview", "danmaku-analysis", {"query_danmaku"}, cond, vid)
        cond.update(dates=list(scope.dates), metric="bullet_count")
        return Plan("metric", "video-metrics", {"query_video_metrics"}, cond, vid)

    if target == "feedback":
        if audience._QUOTE.search(message) or len(query._DATE.findall(message)) > 1:
            return None
        selection = parse(message)
        if selection.conflict or not selection.sources:
            return None
        request = audience._range(t, message, vid, selection=selection)
        sources = request["sources"]
        skill = {"COMMENT": "comment-analysis", "DANMAKU": "danmaku-analysis"}.get(
            sources[0] if len(sources) == 1 else None, "audience-report"
        )
        report = bool(audience._REPORT.search(unquoted(message)))
        vision = selection.visual is True
        if vision:
            try:
                if (
                    len(sources) != 2
                    or not report
                    or chat.bounds(message, feedback=True)
                    or chat.CURRENT.search(message)
                ):
                    return None
            except chat.InvalidRange:
                return None
        cond.update(request=request, report=report, vision=vision)
        tools = {"analyze_feedback"}
        if "COMMENT" in sources:
            tools.add("analyze_comments")
        if "DANMAKU" in sources:
            tools.add("analyze_danmaku")
        if report:
            tools.update({"prepare_feedback_materials", "generate_feedback_report", "create_feedback_report"})
        if vision:
            tools.add("analyze_video_content")
        return Plan("feedback", skill, tools, cond, vid)

    if target not in ("video", "interaction"):
        return None
    draft = interaction.draft_conditions(t, message, vid) if target == "interaction" else None
    if target == "interaction" and not draft:
        return None
    speech = target == "video" and bool(re.search(r"转写|读字幕|语音识别|逐字稿|对话字幕", message))
    if chat.SCREEN.search(message):
        return None
    try:
        selection = Playback.parse(
            message, t.context, vid, transcript=speech, feedback=bool(draft and draft["feedback"])
        )
    except chat.InvalidRange:
        return None
    source_version = None
    if selection.interval:
        start, end = selection.interval
        cond.update(start_ms=start, end_ms=end)
    elif selection.anchor_ms:
        if target == "video" and not speech and "报告" not in message:
            return None
        if speech:
            cond.update(anchor_ms=selection.anchor_ms)
        else:
            if target == "interaction":
                await targets.VideoAccess(vid).require(svc.bridge, t.principal)
            start, end, source_version = await selection.resolve(
                svc, t.principal, vid, t.context.get("sourceVersion")
            )
            cond.update(start_ms=start, end_ms=end)
    if speech:
        if (
            not t.context.get("sourceVersion")
            or not ("anchor_ms" in cond or selection.interval)
            or "报告" in message
        ):
            return None
        return Plan("transcript", "video-content", {"read_video_transcript"}, cond, vid)
    tools = {"analyze_video_content", "read_result"}
    if target == "video":
        cond["report"] = "报告" in message
        if cond["report"]:
            tools.add("create_video_report")
        return Plan("video", "video-content", tools, cond, vid, source_version)
    cond.update(draft)
    kind, driven = draft["kind"], draft["feedback"]
    tools.add(interaction._TOOLS[kind])
    tools.add("analyze_feedback" if driven else "prepare_creator_interactions")
    return Plan("draft", "smart-" + kind.lower(), tools, cond, vid, source_version)


async def historical(svc, task, vid):
    if "报告" not in task.message:
        return None
    job = await history.latest_job(svc, task, report=True)
    if not job or vid and str(job["request"]["videoId"]) != vid:
        return None
    conditions = {"run_id": job["job_id"], "artifact_id": job["artifact_id"]}
    tools = {"read_report", "read_result"}
    if audience._SEARCH.search(task.message):
        tools.add("search_feedback")
    return Plan(
        "report",
        "resource-discovery",
        tools,
        conditions,
        str(job["request"]["videoId"]),
        (job.get("video") or {}).get("sourceVersion"),
    )
