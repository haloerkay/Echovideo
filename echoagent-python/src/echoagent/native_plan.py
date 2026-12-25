"""Freeze the user's request before offering any domain-specific calls."""

import re
from dataclasses import dataclass, field
from datetime import timedelta

from . import history, interaction, query, windows
from .business import java_length, valid_id
from .contracts import AgentError
from .feedback import workflow as audience
from .feedback.scope import parse, unquoted
from .video import chat
from .video.analysis import current_window


@dataclass
class Plan:
    kind: str
    skill: str
    tools: set[str]
    conditions: dict = field(default_factory=dict)
    vid: str | None = None
    source_version: str | None = None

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
        grant = {"videoId": self.vid, "readable": self.kind in {"video", "transcript"}}
        if self.source_version:
            grant["videoEvidence"] = {"videoId": self.vid, "sourceVersion": self.source_version}
        return grant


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
    ids = query.explicit_ids(message)
    if page:
        ids.add(page)
    if len(ids) > 1 or not all(map(valid_id, ids)):
        return None
    vid = next(iter(ids), None)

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
        stripped = windows.normalize(query._VIDEO.sub("", message), t.today)
        if not re.search("对比|比较|分别", stripped):
            try:
                span = query.overview_window(t, stripped)
            except AgentError:
                return None
            if span:
                cond.update(start=span[0].isoformat(), end=span[1].isoformat())
                return Plan("overview", "danmaku-analysis", {"query_danmaku"}, cond, vid)
        dates = query._DATE.findall(stripped)
        if query.unsupported_day_filter(stripped, comparison=len(dates) == 2):
            return None
        if not dates and t.requested_at:
            end = windows.anchor(t)
            cond.update(start=(end - timedelta(days=7)).isoformat(), end=end.isoformat())
            return Plan("overview", "danmaku-analysis", {"query_danmaku"}, cond, vid)
        days = [query._day(raw, t.today) for raw in dates]
        if not 1 <= len(days) <= 2 or None in days or len(set(days)) != len(days):
            return None
        if len(days) == 2 and not re.search(r"对比|比较|分别|和|与", message):
            return None
        cond.update(dates=[day.isoformat() for day in days], metric="bullet_count")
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
        bounded = chat.bounds(message, transcript=speech, feedback=bool(draft and draft["feedback"]))
    except chat.InvalidRange:
        return None
    source_version = None
    if bounded:
        start, end = bounded
        cond.update(start_ms=start, end_ms=end)
    elif chat.CURRENT.search(message):
        end = t.context.get("playbackMs")
        if not end or page != vid:
            return None
        if target == "video" and not speech and "报告" not in message:
            return None
        if speech:
            cond.update(anchor_ms=end)
        else:
            if target == "interaction":
                await svc.bridge.require(t.principal, vid)
            start, end, source_version = await current_window(
                svc, t.principal, vid, end, t.context.get("sourceVersion")
            )
            cond.update(start_ms=start, end_ms=end)
    if speech:
        if not t.context.get("sourceVersion") or not ("anchor_ms" in cond or bounded) or "报告" in message:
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
