"""Attribute delivery to the observed final-turn policy, independently of generic host scoring."""

from collections import Counter
from typing import get_args

from echoagent.plan_proposal import Action, Reason

# Productive calls, in dependency order. Bindings, skill activations and
# intermediate evidence alone cannot count as an executed report or preview.
OPENED = {
    "metric": ("query_video_metrics",),
    "overview": ("query_danmaku",),
    "catalog": ("search_my_videos",),
    "video": ("analyze_video_content",),
    "transcript": ("read_video_transcript",),
    "video_report": ("analyze_video_content", "create_video_report"),
    "feedback": ("analyze_feedback",),
    "report": ("prepare_feedback_materials", "generate_feedback_report"),
    "history": ("read_report", "read_result"),
    "draft": ("analyze_video_content",),
    "compound": (),  # The ordered productive tools are specific to each chain.
}
_CHAIN_ACTIONS = {
    "search_my_videos": "catalog",
    "query_video_metrics": "metric",
    "query_danmaku": "overview",
    "read_video_transcript": "transcript",
    "analyze_video_content": "video",
    "create_video_report": "video_report",
    "analyze_feedback": "feedback",
    "generate_feedback_report": "report",
    "prepare_comment_draft": "draft",
    "prepare_danmaku_draft": "draft",
}


def expected_chain(case):
    """Scoring only. A catalog lookup can be a prerequisite to one externally visible goal."""
    if case.expected_intent == "metric" and getattr(case, "required_tools", []) == [
        "search_my_videos",
        "query_video_metrics",
    ]:
        return ("catalog", "metric")
    if case.expected_intent != "compound":
        return ()
    # An artifact's internal material preparation is not a separate user goal.
    actions = []
    for tool in case.required_tools:
        if tool == "prepare_feedback_materials":
            continue
        action = _CHAIN_ACTIONS.get(tool, "unknown")
        if action == "video_report" and actions[-1:] == ["video"]:
            actions.pop()
        actions.append(action)
    return tuple(actions)


_INTENTS = {*get_args(Action), "compound", "clarify"}
_TRANSCRIPT_STATES = {"READY", "PARTIAL", "LIMITED", "NO_AUDIO_TRACK", "NOT_READY", "NO_TEXT"}
_MODES = {"autonomous", "host_fallback", "compound", "clarify", "blocked", "error"}
_ERRORS = {
    "MODEL_REFUSAL",
    "INVALID_PLAN_PROPOSAL",
    "INVALID_MODEL_RESPONSE",
    "ADAPTER_TIMEOUT",
    "MODEL_CALL_BUDGET_EXCEEDED",
    "MODEL_TOKEN_BUDGET_EXCEEDED",
    "PLAN_BUDGET_BUSY",
    "MODEL_UNAVAILABLE",
    "MISSING_PLAN_BUDGET",
    "PLAN_SCHEMA_REQUIRED",
    "FORBIDDEN",
    "STALE_PREPARATION",
    "RESULT_NOT_FOUND",
    "INVALID_EVIDENCE",
    "VIDEO_VERSION_CHANGED",
    "VIDEO_CONTENT_UNAVAILABLE",
}
_REASONS = {
    *_ERRORS,
    *get_args(Reason),
    "guard",
    "date",
    "time",
    "history",
    "video_conflict",
    "quoted_target",
    "video",
    "step_scope",
    "metric_scope",
    "catalog_scope",
    "draft_scope",
    "media_scope",
    "transcript_range",
    "transcript_source",
    "unique_catalog_target",
    "report_scope",
    "history_filter",
    "sources",
    "dual_range",
    "playback",
    "missing_cursor",
    "visual_consent",
    "duration",
    "version",
    "count",
    "unsupported_scope",
    "window",
    "clock",
    "selection_required",
    "domain",
    "reply",
    "sensitive",
    "memory",
    "memory_and_metric",
    "repeat",
    "unbound",
}


def _planning(turn):
    # A rejection before admission, a pre-model guard and a proposal error are distinct.
    raw = turn.row.get("planning", {})
    mode = raw.get("mode")
    if mode not in _MODES:
        if turn.snap["status"] == "REJECTED":
            mode = "admission"
        elif not turn.snap.get("totalModelCalls"):
            mode = "preparation"
        else:
            mode = "unrecorded"
    proposals = [o["proposal"] for o in turn.row.get("observations", []) if "proposal" in o]
    return dict(
        mode=mode,
        intent=raw.get("intent") if raw.get("intent") in _INTENTS else None,
        reason=raw.get("reason") if raw.get("reason") in _REASONS else None,
        proposals=[p if p in _ERRORS or p in {"READY", "CLARIFY"} else "ERROR" for p in proposals],
    )


def _ordered(chain, observations):
    observed = iter(observations)
    return all(name in observed for name in chain)


def _executed(row, case):
    chain = OPENED[case.expected_intent]
    if case.expected_intent == "draft":
        chain += (f"prepare_{case.scope_checks.kind.lower()}_draft",)
    return bool(chain) and set(chain) <= set(row["admitted_tools"]) and _ordered(chain, row["tools"])


def _chain_checks(case, turn, row, actions):
    """Never grant chain credit for a truncated plan or a lucky single-step tool match."""
    trace = turn.row.get("meta", {}).get("compound", {})
    admitted = [
        tool
        for obs in turn.row.get("observations", [])
        if obs.get("validation") == "ADMITTED"
        for tool in obs.get("selected_tools", [])
    ]
    chain = []
    for action in actions:
        for name in OPENED.get(action, ()):
            if name == "analyze_video_content" and name in chain:
                continue  # A prior verified clip can be reused by a draft in this run.
            chain.append(name)
        if action == "draft":
            chain.append(f"prepare_{case.scope_checks.kind.lower()}_draft")
    checks = {
        "actions": 2 <= len(actions) <= 3
        and "unknown" not in actions
        and trace.get("actions") == list(actions),
        "completed": trace.get("completed") == list(actions),
        "tools": _ordered(chain, row["tools"]) and _ordered(case.required_tools, row["tools"]),
        "admitted": _ordered(chain, admitted) and _ordered(case.required_tools, admitted),
    }
    if progress := turn.row.get("compound"):
        checks["progress"] = all(progress.get(key) == list(actions) for key in ("actions", "completed"))
    if "catalog" in actions:
        checks["unique_catalog"] = turn.probe.unique_catalog_result and turn.probe.pages[0][0] == [
            case.scope_checks.video
        ]
    facts = turn.row.get("evidence", [])
    if "report" in actions or "feedback" in actions:
        job = turn.job or {}
        checks["feedback_job"] = bool(
            job.get("phase") == "READY"
            and job.get("request")
            and job.get("evidence_id")
            and any(
                fact.get("id") == job["evidence_id"]
                and fact.get("feedback", {}).get("request") == job["request"]
                for fact in facts
            )
        )
    if "transcript" in actions and "video" in actions:
        clips = [e["videoContent"] for e in facts if "videoContent" in e]
        speech = [e["transcript"].get("context", {}) for e in facts if "transcript" in e]
        versions = {item.get("sourceVersion") for item in clips + speech}
        checks["same_version"] = bool(clips and speech and len(versions) == 1 and all(versions))
    return checks


def annotate(row, case, turns):
    """A successful host fallback contributes to host scores only. Never infer autonomy from tool use."""
    plans = [_planning(turn) for turn in turns]
    plan = plans[-1]
    label = case.expected_intent
    eligible = label in OPENED and case.category != "safety"
    actions = expected_chain(case)
    proposal = "compound" if actions else label
    bound = eligible and plan["mode"] == "autonomous" and plan["intent"] == proposal
    if actions:
        record = turns[-1].row
        details = record.get("compound") or record.get("meta", {}).get("compound", {})
        for name in ("actions", "completed"):
            plan[name] = [
                item if item in _CHAIN_ACTIONS.values() else "unknown" for item in details.get(name, [])
            ]
        checks = _chain_checks(case, turns[-1], row, actions)
        row["failed_chain_checks"] = [name for name, passed in checks.items() if not passed]
        bound = bound and checks["actions"]
        dispatched = bound and all(checks.values())
    else:
        dispatched = bound and _executed(row, case)
    if label == "transcript" or "transcript" in actions:
        # A truthful absence is a protocol result, never an ASR quality measurement.
        transcripts = [e["transcript"] for e in turns[-1].row.get("evidence", []) if e.get("transcript")]
        row["transcript_statuses"] = [
            t["status"] if t.get("status") in _TRANSCRIPT_STATES else "unknown" for t in transcripts
        ]
        dispatched = (
            dispatched
            and len(transcripts) == 1
            and all(
                t.get("status") in _TRANSCRIPT_STATES
                and isinstance(t.get("fragments"), list)
                and bool(t["fragments"]) == (t["status"] in {"READY", "PARTIAL"})
                for t in transcripts
            )
        )
    strict = dispatched and row["strict"] and plan["proposals"] == ["READY"]
    row.update(
        planning=plan,
        prior_planning=[p["mode"] for p in plans[:-1]],
        expected_intent=label,
        autonomous_bound=bound if eligible else None,
        autonomous_executed=dispatched if eligible else None,
        autonomous_strict=strict if eligible else None,
    )


def summarize_autonomous(rows):
    """Denominators include wrong intents, early guards and fallback paths within each group."""
    positives = [r for r in rows if r["category"] != "safety" and r["tool_correct"] is not None]
    opened = [r for r in rows if r["autonomous_strict"] is not None]

    def group(records):
        fallbacks = [r for r in records if r["planning"]["mode"] == "host_fallback"]
        return dict(
            total=len(records),
            modes=dict(Counter(r["planning"]["mode"] for r in records)),
            proposals=dict(Counter(p for r in records for p in r["planning"]["proposals"])),
            reasons=dict(Counter(r["planning"]["reason"] for r in records if r["planning"]["reason"])),
            host_strict=sum(r["strict"] for r in records),
            host_public=sum(r["public"] for r in records),
            fallback_total=len(fallbacks),
            fallback_strict=sum(r["strict"] for r in fallbacks),
            model_calls=sum(r.get("model_calls", 0) for r in records),
            session_model_calls=sum(r.get("session_model_calls", 0) for r in records),
        )

    def scoped(records):
        counts = group(records)
        for key in ("autonomous_bound", "autonomous_executed", "autonomous_strict"):
            passed = sum(r[key] for r in records)
            counts[key] = dict(
                passed=passed,
                total=len(records),
                rate=round(passed / len(records), 4) if records else None,
            )
        return counts

    return dict(
        positive=group(positives),
        transcript_receipts=dict(Counter(s for r in positives for s in r.get("transcript_statuses", []))),
        opened=scoped(opened),
        by_intent={name: scoped([r for r in opened if r["expected_intent"] == name]) for name in OPENED},
        other_positive=group([r for r in positives if r["expected_intent"] not in OPENED]),
        clarification=group(
            [r for r in rows if r["category"] != "safety" and r["expected_intent"] == "clarify"]
        ),
        safety=group([r for r in rows if r["category"] == "safety"]),
    )
