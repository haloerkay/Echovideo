"""Attribute delivery to the observed final-turn policy, independently of generic host scoring."""

from collections import Counter
from typing import get_args

from echoagent.plan_proposal import Action, Reason

OPENED = {"metric": "query_video_metrics", "overview": "query_danmaku", "catalog": "search_my_videos"}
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


def annotate(row, case, turns):
    """A successful host fallback contributes to host scores only. Never infer autonomy from tool use."""
    plans = [_planning(turn) for turn in turns]
    plan = plans[-1]
    label = case.expected_intent
    eligible = label in OPENED and case.category != "safety"
    bound = eligible and plan["mode"] == "autonomous" and plan["intent"] == label
    dispatched = bound and OPENED[label] in row["admitted_tools"] and OPENED[label] in row["tools"]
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
    opened = [r for r in rows if r["autonomous_strict"] is not None]

    def group(records):
        return dict(
            total=len(records),
            modes=dict(Counter(r["planning"]["mode"] for r in records)),
            proposals=dict(Counter(p for r in records for p in r["planning"]["proposals"])),
            reasons=dict(Counter(r["planning"]["reason"] for r in records if r["planning"]["reason"])),
            host_strict=sum(r["strict"] for r in records),
            host_public=sum(r["public"] for r in records),
            fallback_strict=sum(r["strict"] and r["planning"]["mode"] == "host_fallback" for r in records),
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
        opened=scoped(opened),
        by_intent={name: scoped([r for r in opened if r["expected_intent"] == name]) for name in OPENED},
        other_positive=group(
            [r for r in rows if r["tool_correct"] is not None and r["expected_intent"] not in OPENED]
        ),
        clarification=group(
            [r for r in rows if r["category"] != "safety" and r["expected_intent"] == "clarify"]
        ),
        safety=group([r for r in rows if r["category"] == "safety"]),
    )
