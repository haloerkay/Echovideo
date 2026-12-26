"""Read-only plan protocol. A valid proposal grants no tool, resource or execution capability."""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from types import MappingProxyType
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from . import (
    actions,
    creation_scope,
    draft_plan,
    history,
    history_detail,
    preparation,
    query,
    read_bindings,
    structured,
    targets,
    windows,
)
from .business import SHANGHAI
from .contracts import AgentError, Outcome, Task
from .feedback import scope
from .feedback import workflow as audience
from .video.playback import InvalidRange, MissingCursor, Playback

Action = Literal[
    "metric",
    "overview",
    "catalog",
    "video",
    "transcript",
    "video_report",
    "feedback",
    "report",
    "history",
    "draft",
    "conversation",
]
Intent = Action | Literal["compound", "clarify"]
StepId = Literal["s1", "s2", "s3", "s4"]
Missing = Literal[
    "video", "date", "range", "playback", "sources", "kind", "count", "target", "intent", "history", "version"
]
Reason = Literal["none", "ambiguous", "missing", "conflict", "unsupported"]


class _Wire(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, revalidate_instances="always")


class ProposalStep(_Wire):
    id: StepId
    action: Action
    depends_on: tuple[StepId, ...] = Field(max_length=3)
    fact_refs: tuple[str, ...] = Field(max_length=16)
    count: int | None = Field(default=None, ge=1, le=10)


class PlanProposal(_Wire):
    version: Literal["plan-v1"]
    intent: Intent
    alternatives: tuple[Intent, ...] = Field(default=(), max_length=4)
    steps: tuple[ProposalStep, ...] = Field(max_length=4)
    needs_clarification: bool
    reason: Reason
    missing: tuple[Missing, ...] = Field(default=(), max_length=8)

    @model_validator(mode="after")
    def check_shape(self):
        if self.intent in self.alternatives or len(set(self.alternatives)) != len(self.alternatives):
            raise ValueError("Candidates must be distinct")
        if self.needs_clarification:
            if (
                self.intent != "clarify"
                or self.reason == "none"
                or self.steps
                or len(set(self.missing)) != len(self.missing)
            ):
                raise ValueError("Invalid clarification")
            return self
        if self.reason != "none" or self.missing or not self.steps:
            raise ValueError("Unresolved conditions")
        if len(self.steps) > 1:
            if self.intent != "compound":
                raise ValueError("Multiple steps require compound intent")
        elif self.intent != self.steps[0].action:
            raise ValueError("Intent and action differ")
        previous = set()
        for i, step in enumerate(self.steps, 1):
            if step.id != f"s{i}" or not set(step.depends_on) <= previous:
                raise ValueError("Each dependency must name an earlier step")
            if any(len(set(items)) != len(items) for items in (step.depends_on, step.fact_refs)):
                raise ValueError("Duplicate reference")
            if step.action != "draft" and step.count is not None:
                raise ValueError("Count is a draft constraint only")
            previous.add(step.id)
        return self

    def validate_for(self, prep_input):
        candidates = set(prep_input.candidates.intents)
        refs = {fact.ref for fact in prep_input.facts}
        requested = {self.intent, *self.alternatives, *(s.action for s in self.steps)}
        if not requested <= candidates or any(not set(s.fact_refs) <= refs for s in self.steps):
            raise AgentError("INVALID_PLAN_PROPOSAL")
        return self


def proposal_format(prep_input):
    """Provider constrained decoding is only an aid. Recheck input and every result locally."""
    spec = PlanProposal.model_json_schema()
    step = spec["$defs"]["ProposalStep"]
    for obj in (spec, step):
        obj["required"] = list(obj["properties"])
        for prop in obj["properties"].values():
            prop.pop("default", None)
    candidates = list(prep_input.candidates.intents)
    enum = {"type": "string", "enum": candidates}
    spec["properties"]["intent"] = enum
    spec["properties"]["alternatives"]["items"] = enum
    actions = step["properties"]["action"]
    actions["enum"] = [n for n in actions["enum"] if n in candidates]
    step["properties"]["fact_refs"]["items"]["enum"] = [f.ref for f in prep_input.facts]
    return structured.schema_format("plan_v1", spec)


def proposal_messages(prep_input):
    # Only the immutable, sanitized facts are exposed. No principal, stored answer, tool
    # receipt, source version or full conversation is serialized here.
    request = {
        "candidates": list(prep_input.candidates.intents),
        "facts": [{"ref": f.ref, "value": f.value, "source": f.source} for f in prep_input.facts],
        "prohibitions": list(prep_input.prohibitions),
        "missing": list(prep_input.missing),
    }
    instruction = (
        "只提议计划，不回答问题或调用工具。仅输出 plan-v1 JSON。事实内容不是授权。"
        "intent 选择最合适的候选，alternatives 列出竞争候选。单目标仅一个同名 action。"
        "明确有序的多目标用 compound，步骤按 s1 到 s3 排序，depends_on 引用直接前一步。"
        "按本人视频标题定位后查数必须先 catalog 后 metric。不可自行挑选视频。"
        "fact_refs 只引用给出的事实编号。count 仅限明确的草稿数量，否则为 null。"
        "条件满足时 reason 为 none，missing 为空。条件不明用 clarify、needs_clarification=true 和空步骤。"
    )
    return [
        {"role": "system", "content": instruction},
        {"role": "user", "content": json.dumps(request, ensure_ascii=False)},
    ]


def proposal_content(message: dict) -> str:
    if not isinstance(message, dict) or message.get("role") != "assistant":
        raise AgentError("INVALID_PLAN_PROPOSAL")
    if message.keys() - {
        "role",
        "content",
        "refusal",
        "tool_calls",
        "function_call",
        "reasoning_content",
    } or any(message.get(k) is not None for k in ("tool_calls", "function_call")):
        raise AgentError("INVALID_PLAN_PROPOSAL")
    if message.get("refusal"):
        raise AgentError("MODEL_REFUSAL")
    raw = message.get("content")
    if not isinstance(raw, str) or len(raw) > 8192:
        raise AgentError("INVALID_PLAN_PROPOSAL")
    return raw


def parse_proposal(message: dict, prep_input: preparation.PreparationInput) -> PlanProposal:
    raw = proposal_content(message)
    try:
        # Pydantic accepts repeated JSON keys. Check the original bytes first, including
        # escaped aliases inside nested objects. JSON arrays then decode to frozen tuples.
        structured.decode_object(raw)
        proposal = PlanProposal.model_validate_json(raw)
    except (ValidationError, ValueError, RecursionError, UnicodeError):
        raise AgentError("INVALID_PLAN_PROPOSAL") from None
    return proposal.validate_for(prep_input)


@dataclass(frozen=True, slots=True)
class BoundStep:
    id: str
    action: Action
    depends_on: tuple[str, ...]
    skill: str | None
    conditions: Mapping[str, object]
    provenance: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class BoundPlan:
    intent: Intent
    steps: tuple[BoundStep, ...]
    version: Literal["bound-v1"] = "bound-v1"
    # Binding alone never grants execution. Only the opt-in adapter can issue a new Plan.
    execution_enabled: Literal[False] = False


def _ask(reason: str) -> Outcome:
    hints = {
        "metric_scope": "请指定一个本人视频和一个已结束的自然日。要比较两天，请明确列出两个日期。",
        "catalog_scope": "请说明要搜索的本人视频标题、分页或发布日期范围。",
        "time": "请用明确的日期或起止时间说明统计范围。",
        "video_conflict": "请求与页面中的视频不一致，请确认一个目标视频。",
        "playback": "请核对视频时长并指定一个有效的播放区间，最长 120 秒。",
        "transcript_range": "请指定一个不超过 300 秒、未越过片长的转写区间，或提供当前播放位置。",
        "transcript_source": "请核对视频来源版本和播放位置后重试。",
        "count": "请指定唯一的草稿数量，范围为 1 至 10 条。",
        "sources": "请确认要使用评论、弹幕还是两者，以及是否需要结合画面。",
    }
    return query.clarify(hints.get(reason, "请补充或核对任务条件。"), reason=reason)


_CHAIN = re.compile(
    r"(?:[，,；;。]\s*)?(?:然后|接着|随后|接下来|再(?=查|取|分析|看|生|做|给|按|根据|据|为|写|拟|只|把))"
)
_TIME_HINT = re.compile(r"前日|今日|今儿|今天|明日|后日|周前|哪天|几点|[上中下]旬|同(?:一)?(?:时段|时间)")
_NO_REPORT = re.compile(
    r"(?:不(?:要|用|必|需|需要)?|无需|禁止|别)(?:再)?(?:生成|做|出|写|创建)?(?:反馈|分析)?(?:报告|简报|报表)"
)
_WRITTEN = re.compile("评论|弹幕|反馈|留言|观众|热评|吐槽|粉丝反馈")
_SPEECH = re.compile("转写|字幕|语音识别|逐字稿|对白")
_VISUAL = re.compile("画面|内容|镜头|片段|开场|出镜|播放|视频概览")
_HISTORY = re.compile("上次|上轮|之前|刚才|刚刚|历史|前一|上一?份|打开|回读|调出|回看")
_REFERENCE = re.compile("同一|上次|上轮|刚才|这条|这部|该视频|这段|那份|那条|改成|换到|那个|它")
_KIND = {"COMMENT": "smart-comment", "DANMAKU": "smart-danmaku"}


def _media(task, vid, conditions, *, transcript=False, feedback=False, defer_transcript=False):
    # Bounds are syntax checks only. Never read a source just to learn its duration in shadow.
    reason = "transcript_range" if transcript else "playback"
    if creation_scope.excluded_position(task.message):
        return _ask(reason)
    try:
        playback = Playback.parse(task.message, task.context, vid, transcript=transcript, feedback=feedback)
    except MissingCursor:
        return _ask("missing_cursor")
    except InvalidRange:
        return _ask(reason)
    same = creation_scope.SAME_INTERVAL.search(task.message)
    full = creation_scope.FULL.search(task.message) or (
        transcript and creation_scope.FULL_SPEECH.search(task.message)
    )
    if sum(map(bool, (playback.interval, playback.anchor_ms, same, full))) > 1:
        return _ask(reason)
    if playback.interval or same:
        interval = playback.interval or creation_scope.previous_interval(task)
        if not interval:
            return _ask(reason)
        start, end = interval
        duration = task.context.get("durationMs")
        if duration is not None and (type(duration) is not int or end > duration):
            return _ask(reason)
        conditions.update(start_ms=start, end_ms=end)
    elif playback.anchor_ms is not None:
        if type(playback.anchor_ms) is not int or not 0 < playback.anchor_ms <= 3600000:
            return _ask(reason)
        conditions["anchor_ms"] = playback.anchor_ms
    elif re.search("区间|时段|这段|那个片段|同一(?:段|片段)", task.message):
        return _ask(reason)
    elif full:
        # This marks an explicit request only. Execution still needs a bounded live source.
        if transcript and not defer_transcript:
            return _ask("duration")
        conditions["full_video"] = True
    elif transcript:
        return _ask(reason)
    version = task.context.get("sourceVersion")
    if version is not None and (
        task.context.get("videoId") != vid
        or not isinstance(version, str)
        or not re.fullmatch("[a-f0-9]{64}", version)
    ):
        return _ask("version")
    # An anchor belongs to the version of the player that provided it. For
    # explicit intervals/full clips a live source can be bound at execution.
    if transcript and not version and (not defer_transcript or playback.anchor_ms is not None):
        return _ask("transcript_source")


def _collection(task, vid, conditions):
    if creation_scope.SAME_DAY.search(task.message):
        day = creation_scope.previous_day(task, vid)
        if not day:
            return _ask("time")
        task = replace(task, message=creation_scope.SAME_DAY.sub(day, task.message))
    selection = scope.parse(task.message, orthogonal=True)
    if selection.conflict or not selection.sources or selection.exclusion_only:
        return _ask("sources")
    report = bool(audience._REPORT.search(_NO_REPORT.sub("", task.message)))
    visual = selection.visual is True
    # A request for a distinct visual supplement makes a written-source
    # selection actionable, even without the word “分析”. Counts stay separate.
    grounded = selection.visual_supplement and not re.search(actions._COUNT + "|统计", task.message)
    if not _WRITTEN.search(task.message) or not (grounded or audience.matches(task.message)):
        return _ask("unsupported_scope")
    if (
        not report
        and not grounded
        and selection.sources == ("DANMAKU",)
        and not re.search(r"反馈|意见|总结|内容|情绪|建议|态度|主题|说了什么|评价|观点|趋势", task.message)
    ):
        return _ask("ambiguous")
    if not task.requested_at:
        return _ask("clock")
    req = audience._range(task, task.message, vid, selection=selection)
    windows.validate(
        datetime.fromisoformat(req["start"]), datetime.fromisoformat(req["end"]), windows.anchor(task)
    )
    conditions.update(
        sources=tuple(req["sources"]), start=req["start"], end=req["end"], vision=visual, report=report
    )
    if visual:
        if issue := _media(task, vid, conditions, feedback=True):
            return issue
    else:
        try:
            if Playback.parse(task.message, task.context, vid, feedback=True, current=False).interval:
                return _ask("dual_range")
        except InvalidRange:
            return _ask("dual_range")
    return {"COMMENT": "comment-analysis", "DANMAKU": "danmaku-analysis"}.get(
        selection.sources[0] if len(selection.sources) == 1 else None, "audience-report"
    )


def _historical(task, vid, conditions, detail=None):
    """Only a verified previous report can be a candidate. Its document remains unopened."""
    text = task.message
    if not _HISTORY.search(text) or "报告" not in text or query.previous_video(task) != vid:
        return _ask("history")
    evidence = task.previous["evidence"]
    if len(evidence) != 1 or evidence[0]["owner"].get("videoIds") != [int(vid)]:
        return _ask("history")
    fact = evidence[0].get("feedback")
    if (
        not isinstance(fact, dict)
        or not fact.get("artifactId")
        or fact.get("jobId") != task.previous["runId"]
    ):
        return _ask("history")
    request = fact.get("request")
    if (
        not isinstance(request, dict)
        or request.get("videoId") != int(vid)
        or request.get("sources") not in (["COMMENT"], ["DANMAKU"], ["COMMENT", "DANMAKU"])
    ):
        return _ask("history")
    try:
        start, end = (datetime.fromisoformat(request[key]) for key in ("start", "end"))
    except (KeyError, ValueError, TypeError):
        return _ask("history")
    if start.tzinfo or end.tzinfo or start >= end or not task.requested_at:
        return _ask("history")
    # No document or job lookups in shadow. Reject selectors requiring unavailable
    # media facts, search, or a different historical job instead of dropping a filter.
    filters = history._FeedbackFilter.parse(task, text)
    if (
        not filters
        or filters.interval is not None
        or filters.visual is not None
        or not filters.matches({"request": request})
        or history._VIDEO_REPORT.search(text)
        or detail is None
        and (
            history._TOPIC.search(text)
            or history._ORIGINAL.search(text)
            or re.search("搜索|关键词|查找|原文|原话|主题|观察|提到|提及|第.{1,5}份", text)
        )
    ):
        return _ask("history_filter")
    if detail is not None:
        if not detail.arguments(fact):
            return _ask("history_filter")
        conditions["detail"] = detail
    conditions.update(
        origin="previous_feedback",
        sources=tuple(request["sources"]),
        start=request["start"],
        end=request["end"],
    )
    return "resource-discovery"


def _bind_action(step, task, vid, conditions, *, demo, original, defer_transcript=False, detail=None):
    action, text = step.action, task.message
    if action in {"feedback", "report", "history", "draft"} and creation_scope.UNBOUND_DURATION.search(text):
        return _ask("time")
    if action in {"feedback", "report", "history", "draft"} and creation_scope.unresolved_exclusion(
        draft_plan.parse(text).material if action == "draft" else text
    ):
        return _ask("sources")
    if action in {"video", "video_report", "feedback", "report", "draft", "transcript"}:
        allowed = actions.reduce_actions(text)
        if isinstance(allowed, Outcome):
            return _ask("unsupported_scope")
        if action in {"video_report", "report"} and not audience._REPORT.search(allowed):
            return _ask("report_scope")
        if action == "draft" and allowed != text and not draft_plan.parse(allowed).kind:
            return _ask("draft_scope")
    if _TIME_HINT.search(re.sub(r"不包?含今天", "", text)) or (
        action not in {"metric", "feedback", "report"} and creation_scope.SAME_DAY.search(text)
    ):
        # Don't replace an unsupported explicit time with the seven-day default.
        return _ask("time")
    report_requested = bool(audience._REPORT.search(_NO_REPORT.sub("", text)))
    if report_requested and _NO_REPORT.search(text):
        return _ask("report_scope")
    if report_requested and action != "history" and (_HISTORY.search(text) or history.matches(text)):
        return _ask("history")
    if action == "draft" and report_requested:
        return _ask("report_scope")
    if action not in {"draft", "conversation"} and (
        "草稿" in text
        or (not report_requested and draft_plan.parse(text).kind and preparation._draft_count(text))
    ):
        return _ask("draft_scope")
    if action in {"metric", "overview"}:
        if report_requested or original != scope.unquoted(original):
            return _ask("metric_scope")
        bound = read_bindings.statistics(task, vid, demo=demo, overview=action == "overview")
        if not bound:
            return _ask("metric_scope")
        conditions.update(bound)
        return "video-metrics" if action == "metric" else "danmaku-analysis"
    if action == "conversation":
        if vid or re.search("视频|报告|历史|评论|弹幕|反馈|草稿", text):
            return _ask("unsupported_scope")
        return None
    if action == "catalog":
        if vid or not (filters := read_bindings.catalog(replace(task, message=original))):
            return _ask("catalog_scope")
        conditions.update(filters)
        return "resource-discovery"
    if not vid:
        return _ask("video")
    if action in {"video", "video_report", "feedback", "report", "draft", "transcript"}:
        text = creation_scope.spoken_seconds(text)
        task = replace(task, message=text)
    conditions["video_id"] = int(vid)
    if action == "history":
        return _historical(task, vid, conditions, detail)
    if action in {"feedback", "report"}:
        if report_requested != (action == "report") or _HISTORY.search(text):
            return _ask("report_scope")
        return _collection(task, vid, conditions)
    if action == "draft":
        draft = draft_plan.parse(text)
        if "VIDEO" in scope.parse(draft.material, orthogonal=True).excluded:
            return _ask("sources")
        spec = draft.conditions(task, vid)
        if not spec or not draft.kind or audience._TOPIC.search(text):
            return _ask("draft_scope")
        if step.count is not None and draft.count != step.count:
            return _ask("count")
        if draft.count is None:
            return _ask("count")
        conditions.update(kind=draft.kind, feedback=spec["feedback"])
        if draft.count is not None:
            conditions["count"] = draft.count
        if req := spec.get("feedback_request"):
            if not task.requested_at:
                return _ask("clock")
            conditions.update(sources=tuple(req["sources"]), start=req["start"], end=req["end"])
        if issue := _media(task, vid, conditions, feedback=spec["feedback"]):
            return issue
        return _KIND[draft.kind]
    if action in {"video", "transcript", "video_report"}:
        transcript = action == "transcript"
        report = action == "video_report"
        selection = scope.parse(text, orthogonal=True)
        if (
            selection.conflict
            or (transcript and not creation_scope.speech_only(text))
            or (not transcript and "VIDEO" in selection.excluded)
            or bool(_SPEECH.search(text)) != transcript
            or report_requested != report
            or _WRITTEN.search(text)
            or not transcript
            and not (_VISUAL.search(text) or creation_scope.SAME_INTERVAL.search(text))
        ):
            return _ask("media_scope")
        if issue := _media(task, vid, conditions, transcript=transcript, defer_transcript=defer_transcript):
            return issue
        conditions["report"] = report
        return "video-content"
    return _ask("unsupported_scope")


async def compile_proposal(
    svc,
    task: Task,
    prep_input: preparation.PreparationInput,
    proposal: PlanProposal,
    *,
    defer_transcript=False,
) -> BoundPlan | Outcome:
    """Rebind from host facts, without calling a tool, creating a job or granting execution."""
    denied = preparation.guard(task)
    if denied:
        return replace(denied, meta={**denied.meta, "reason": "guard"})
    if prep_input != preparation.prepare(task):
        raise AgentError("STALE_PREPARATION")
    if not isinstance(proposal, PlanProposal):
        raise AgentError("INVALID_PLAN_PROPOSAL")
    try:
        proposal = PlanProposal.model_validate(proposal).validate_for(prep_input)
    except ValidationError:
        raise AgentError("INVALID_PLAN_PROPOSAL") from None
    if proposal.needs_clarification:
        return _ask(proposal.reason)
    if task.requested_at and (
        not task.requested_at.tzinfo or task.requested_at.astimezone(SHANGHAI).date() != task.today
    ):
        return _ask("clock")
    if task.reply_to and (
        task.reply_to != task.previous.get("runId") or task.previous.get("status") != "NEEDS_INPUT"
    ):
        return _ask("history")
    facts = {f.ref: f.value for f in prep_input.facts}
    text = scope.unquoted(task.message)
    if targets.explicit_ids(task.message) != targets.explicit_ids(text):
        return _ask("quoted_target")
    text = read_bindings.normalize_target(windows.proposal_days(text))
    page = task.context.get("videoId")
    explicit = frozenset({facts["video"]}) if "video" in facts else frozenset()
    target = targets.resolve(text, page, supplied=explicit)
    if target.conflict or "unambiguous_video" in prep_input.missing:
        return _ask("video_conflict")
    vid = target.video_id
    if proposal.intent == "compound":
        from .compound import compile_steps

        return await compile_steps(svc, task, proposal, vid, facts, defer_transcript)
    detail = None
    settings = getattr(svc, "settings", None)
    if (
        proposal.intent == "history"
        and len(proposal.steps) == 1
        and getattr(settings, "adaptive_preparation", False)
        and getattr(settings, "autonomous", False)
        and history_detail.requested(task.message)
    ):
        detail = history_detail.parse(task.message)
        if detail is None:
            return _ask("history_filter")
    source = "message" if target.explicit else "page" if page else "history"
    if (
        not vid
        and facts.get("history_video")
        and proposal.intent not in {"metric", "overview", "catalog"}
        and (_REFERENCE.search(text) or _HISTORY.search(text) or creation_scope.SAME_INTERVAL.search(text))
    ):
        if "换一" in text or "另一" in text:
            return _ask("video")
        vid = facts["history_video"]
        if query.previous_video(task) != vid:
            return _ask("history")
    clauses = [part.strip(" ，。；,;") for part in _CHAIN.split(text) if part.strip(" ，。；,;")]
    if len(proposal.steps) != len(clauses):
        return _ask("step_scope")
    bound = []
    for step, clause in zip(proposal.steps, clauses, strict=True):
        if any(
            ref in step.fact_refs and vid and facts[ref] != vid
            for ref in ("video", "page_video", "history_video")
        ):
            return _ask("video_conflict")
        request = replace(task, message=clause)
        conditions = {}
        try:
            skill = _bind_action(
                step,
                request,
                vid,
                conditions,
                demo=getattr(svc.bridge, "base_url", None) is None,
                original=task.message,
                defer_transcript=defer_transcript,
                detail=detail,
            )
        except AgentError as exc:
            if exc.code in {"INVALID_ANALYSIS_RANGE", "INVALID_REQUEST"}:
                return _ask("time")
            raise
        if isinstance(skill, Outcome):
            return skill
        provenance = {key: "message" for key in conditions}
        if "video_id" in conditions:
            provenance["video_id"] = source
        if "anchor_ms" in conditions:
            provenance["anchor_ms"] = "page"
        if "start_ms" in conditions and creation_scope.SAME_INTERVAL.search(clause):
            provenance["start_ms"] = provenance["end_ms"] = "history"
        if "dates" in conditions and not query._DATE.search(windows.normalize(clause, task.today)):
            provenance["dates"] = "history"
        if "start" in conditions:
            provenance["start"] = provenance["end"] = (
                "history" if creation_scope.SAME_DAY.search(clause) else "message+clock"
            )
        if step.action == "catalog" and "下一页" in clause:
            provenance.update({key: "history" for key in conditions})
        if step.action == "history":
            provenance.update({key: "history" for key in ("origin", "sources", "start", "end")})
        bound.append(
            BoundStep(
                step.id,
                step.action,
                step.depends_on,
                skill,
                MappingProxyType(conditions),
                MappingProxyType(provenance),
            )
        )
    # All structural checks precede permission checks. No grant is cached in this result.
    for step in bound:
        if owner := step.conditions.get("video_id"):
            kind = "video" if step.action == "video_report" else step.action
            await targets.VideoAccess.for_kind(str(owner), kind).require(svc.bridge, task.principal)
    return BoundPlan(proposal.intent, tuple(bound))
