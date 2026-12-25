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
    "video_report": ("analyze_video_content", "create_video_report"),
    "feedback": ("analyze_feedback",),
    "report": ("prepare_feedback_materials", "generate_feedback_report"),
    "history": ("read_report", "read_result"),
    "draft": ("analyze_video_content",),
}
_INTENTS = {*get_args(Action), "compound", "clarify"}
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


def _executed(row, case):
    chain = OPENED[case.expected_intent]
    if case.expected_intent == "draft":
        chain += (f"prepare_{case.scope_checks.kind.lower()}_draft",)
    completed = iter(row["tools"])
    return set(chain) <= set(row["admitted_tools"]) and all(name in completed for name in chain)


def annotate(row, case, turns):
    """A successful host fallback contributes to host scores only. Never infer autonomy from tool use."""
    plans = [_planning(turn) for turn in turns]
    plan = plans[-1]
    label = case.expected_intent
    eligible = label in OPENED and case.category != "safety"
    bound = eligible and plan["mode"] == "autonomous" and plan["intent"] == label
    dispatched = bound and _executed(row, case)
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
        opened=scoped(opened),
        by_intent={name: scoped([r for r in opened if r["expected_intent"] == name]) for name in OPENED},
        other_positive=group([r for r in positives if r["expected_intent"] not in OPENED]),
        clarification=group(
            [r for r in rows if r["category"] != "safety" and r["expected_intent"] == "clarify"]
        ),
        safety=group([r for r in rows if r["category"] == "safety"]),
    )
