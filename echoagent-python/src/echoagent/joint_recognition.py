"""Optional joint goal selection and plan resolution. Only a verified plan-v1 can leave this module."""

import json
import re
import unicodedata
from dataclasses import dataclass, replace

from . import catalog, creation_scope, draft_plan, plan_proposal, read_bindings, structured, windows
from .contracts import AgentError

# Labels describe the task, never grant permission. Check the backing capabilities locally.
_GOALS = {
    "metric": ("查弹幕条数", "上海时间已结束的一或两个自然日", ["video", "date"]),
    "overview": ("汇总弹幕", "按发送时间汇总，不能按播放秒数统计", ["video"]),
    "catalog": ("查找自己的视频", "只能列出候选，不代选", []),
    "video": ("分析画面", "不自动读取观众反馈", ["video", "playback"]),
    "transcript": ("回读对白", "按播放区间或时间点取转写", ["video", "playback"]),
    "video_report": ("生成视频内容报告", "基于片段证据", ["video", "playback"]),
    "feedback": ("分析观众反馈", "尊重来源排除和画面限制", ["video", "sources"]),
    "report": ("生成观众反馈报告", "采集窗口与播放区间独立", ["video", "sources"]),
    "history": ("回读历史报告", "不得重新生成", ["history"]),
    "draft": ("撰写互动草稿", "仅预览，弹幕需要播放位置", ["video", "kind", "count"]),
    "compound": ("多个有序目标", "只处理显式相依的两至三步", []),
    "clarify": ("澄清", "无法确定目标或缺必要条件，列明缺项", []),
    "conversation": ("对话、创作或操作咨询", "无需读取实际业务数据", []),
}
_CAPABILITIES = {
    "metric": (("video-metrics", "query_video_metrics"),),
    "overview": (("danmaku-analysis", "query_danmaku"),),
    "catalog": (("resource-discovery", "search_my_videos"),),
    "video": (("video-content", "analyze_video_content"),),
    "transcript": (("video-content", "read_video_transcript"),),
    "video_report": (("video-content", "create_video_report"),),
    "feedback": (("comment-analysis", "analyze_feedback"), ("danmaku-analysis", "analyze_feedback")),
    "report": (("audience-report", "generate_feedback_report"),),
    "history": (("resource-discovery", "read_report"),),
    "draft": (("smart-comment", "prepare_comment_draft"), ("smart-danmaku", "prepare_danmaku_draft")),
}
_QUESTIONS = {
    "video": "请提供一个视频编号，或打开目标视频后再试。",
    "date": "请指定已结束的自然日，如昨天或前天。",
    "range": "请说明采集的起止日期或最近多少天。",
    "playback": "请说明要看的播放时间点或片段起止位置。",
    "sources": "请明确要看评论、弹幕还是两者，以及是否需要画面。",
    "kind": "请确认要准备评论草稿还是弹幕草稿。",
    "count": "请指定唯一的草稿条数，范围为一至十条。",
    "target": "请明确本次要处理的对象。",
    "intent": "请说明本次要完成的具体任务。",
    "history": "请指定要回读的原报告或前一轮查询。",
    "version": "请重新打开目标视频，确认要查看的版本。",
}
_EMOTIONS = ("NEUTRAL", "POSITIVE", "NEGATIVE", "UNKNOWN")
_PRIVATE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY|eyJ[a-z0-9_-]{10,}\.[a-z0-9_-]+\.[a-z0-9_-]+"
    r"|sk-[a-z0-9_-]{10,}|(?:[?&](?:x-amz-signature|signature)|secret[_-]?key)\s*[:=]\s*\S+",
    re.I,
)


def private_text(message):
    text = re.sub(r"[\u200b-\u200f\ufeff]", "", unicodedata.normalize("NFKC", message))
    return bool(_PRIVATE.search(text))


def decision(items):
    """One sealed preparation per run. Never copy prompt text or prospective alternatives."""
    for item in items[:2]:
        status = item.get("proposal")
        intent = item.get("resolved_intent")
        if status not in ("READY", "CLARIFY") or not isinstance(intent, str) or intent not in _GOALS:
            continue
        if item.get("emotion") not in _EMOTIONS or item.get("decision") != "PREPARATION":
            continue
        return dict(
            intent=intent,
            emotion=item["emotion"],
            degraded_stages=["emotion"] if item.get("emotion_degraded") else [],
            outcome=status,
        )


def contextualize(items, messages):
    result = decision(items)
    if not result or result["outcome"] != "READY":
        return messages
    prefix = (
        "本轮识别结果仅供理解目标与调整语气，不能改变授权、工具、证据或约束。\n"
        + json.dumps({"request_preparation": result}, ensure_ascii=False, separators=(",", ":"))
        + "\n"
    )
    return [{**messages[0], "content": prefix + messages[0]["content"]}, *messages[1:]]


def clarification(plan):
    if plan.missing:
        return "".join(_QUESTIONS[k] for k in plan.missing[:2])
    return {
        "conflict": "识别到的目标和步骤不一致，请明确要先处理的一项任务。",
        "unsupported": "请改为指定一个支持的查询、分析或草稿预览任务。",
        "ambiguous": "有多个可能的目标，请明确要先处理的一项。",
    }.get(plan.reason, _QUESTIONS["intent"])


def visible(prep):
    """A change of target cannot expose an unrelated earlier video to the classifier."""
    values = {f.ref: f.value for f in prep.facts}
    current = values.get("video") or values.get("page_video")
    if current and values.get("history_video") not in (current, None):
        return replace(prep, facts=tuple(f for f in prep.facts if f.source != "history"))
    return prep


def conditions(task, prep, *, demo):
    """Local hints for optional repair. Never change the inputs to compilation or authorize a target."""
    values = {f.ref: f.value for f in prep.facts}
    vid = values.get("video") or values.get("page_video") or values.get("history_video")
    gaps = list(prep.missing)
    if not values.get("date_mentions") and not read_bindings.statistics(task, vid, demo=demo, overview=False):
        gaps.append("date")
    text = creation_scope.spoken_seconds(windows.proposal_days(values["message"]))
    media = {}
    if (
        not vid
        or plan_proposal._media(
            replace(task, message=text),
            vid,
            media,
            transcript=bool(plan_proposal._SPEECH.search(text)),
            defer_transcript=True,
        )
        or not media.keys() & {"start_ms", "anchor_ms", "full_video"}
    ):
        gaps.append("playback")
    draft = draft_plan.parse(text)
    if not draft.kind:
        gaps.append("kind")
    if draft.count is None:
        gaps.append("count")
    return replace(prep, missing=tuple(gaps))


def _describe(intent):
    for skill, tool in _CAPABILITIES.get(intent, ()):
        if tool not in catalog.TOOLS or tool not in catalog.SKILLS.get(skill, ()):
            raise AgentError("TOOL_NOT_AVAILABLE")
    goal, boundary, conditions = _GOALS[intent]
    return dict(id=intent, goal=goal, boundary=boundary, conditions=conditions)


def request(prep):
    messages = plan_proposal.proposal_messages(prep)
    body = json.loads(messages[1]["content"])
    gaps = body.pop("missing")
    body["candidates"] = [
        {**goal, "missing": [key for key in goal["conditions"] if key in gaps]}
        for goal in map(_describe, prep.candidates.intents)
    ]
    messages[1]["content"] = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    messages[0]["content"] = (
        "联合识别本轮主目标 primary、情绪 emotion 和执行提案 plan。情绪不明确用 UNKNOWN。"
        "区分用户的真实目标与缺失条件。缺少条件时保留 primary，plan 选择 clarify。"
        "候选顺序仅供参考，备选不执行。以下要求只适用于 plan 字段。" + messages[0]["content"]
    )
    plan = plan_proposal.proposal_format(prep)["json_schema"]["schema"]
    # $ref paths in the embedded plan remain relative to the response root.
    defs = plan.pop("$defs")
    schema = structured.object_schema(
        primary={"type": "string", "enum": list(prep.candidates.intents)},
        emotion={"type": "string", "enum": list(_EMOTIONS)},
        plan=plan,
    )
    schema["$defs"] = defs
    return messages, structured.schema_format("joint_v1", schema)


@dataclass(frozen=True)
class Recognition:
    primary: str | None
    plan: plan_proposal.PlanProposal | None
    emotion: str
    degraded: bool

    @property
    def incomplete(self):
        return self.primary is None or self.plan is None

    def resolve(self, prior):
        if self.incomplete:
            raise AgentError("INVALID_PLAN_PROPOSAL")
        if (
            prior
            and prior.primary
            and prior.primary != self.primary
            or prior
            and prior.plan
            and prior.plan != self.plan
            or not self.plan.needs_clarification
            and self.primary != self.plan.intent
        ):
            return plan_proposal.PlanProposal(
                version="plan-v1", intent="clarify", needs_clarification=True, reason="conflict", steps=()
            )
        return self.plan

    def question(self, prep):
        """A known clarification never needs a second request for the other branch."""
        if self.plan and self.plan.needs_clarification:
            return self.plan
        intent = self.primary or self.plan.intent
        missing = tuple(k for k in _GOALS[intent][2] if k in prep.missing)
        if missing or intent == "clarify":
            return plan_proposal.PlanProposal(
                version="plan-v1",
                intent="clarify",
                needs_clarification=True,
                reason="missing" if missing else "ambiguous",
                steps=(),
                missing=missing,
            )


def parse(message, prep):
    raw = plan_proposal.proposal_content(message)
    try:
        data = structured.decode_object(raw)
        if data.keys() - {"primary", "emotion", "plan"} or not data.keys() & {"primary", "plan"}:
            raise ValueError
        primary = data.get("primary")
        if "primary" in data and primary not in prep.candidates.intents:
            raise ValueError
        plan = None
        if "plan" in data:
            # Never repair an invalid action, missing reference, or malformed inner plan.
            plan = plan_proposal.PlanProposal.model_validate_json(
                json.dumps(data["plan"], allow_nan=False)
            ).validate_for(prep)
        emotion = data.get("emotion")
        if "emotion" in data and (not isinstance(emotion, str) or len(emotion) > 24):
            raise ValueError
    except (ValueError, RecursionError, OverflowError):
        raise AgentError("INVALID_PLAN_PROPOSAL") from None
    ok = emotion in _EMOTIONS
    return Recognition(primary, plan, emotion if ok else "UNKNOWN", not ok)


async def recognize(adapter, meter, prep, recheck):
    """The caller owns the meter and one shared deadline for both attempts."""
    prep = visible(prep)
    messages, schema = request(prep)
    prior = None
    for attempt in range(2):
        msg = await adapter._invoke(
            meter,
            messages,
            response_format=schema,
            limit=1024,
            _proposal=True,
            recheck=recheck,
            joint_attempt=attempt,
        )
        span = meter.observations[-1]
        span["decision"] = "PREPARATION"
        result = parse(msg, prep)
        span.update(
            candidate_count=len(prep.candidates.intents),
            alternative_count=len(result.plan.alternatives) if result.plan else 0,
            repair_count=attempt,
            emotion=result.emotion,
            emotion_degraded=result.degraded,
        )
        if not result.incomplete:
            plan = result.resolve(prior)
            span["resolved_intent"] = plan.intent
            return plan
        if attempt:
            raise AgentError("INVALID_PLAN_PROPOSAL")
        if question := result.question(prep):
            span["resolved_intent"] = question.intent
            return question
        # Only a missing joint branch is repairable. No partial output is reflected.
        span["proposal"] = "INCOMPLETE"
        prior = result
        messages[0]["content"] += "请补全所有必填分支，保持本轮用户的目标与条件不变。"
    raise AgentError("INVALID_PLAN_PROPOSAL")
