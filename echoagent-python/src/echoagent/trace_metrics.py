"""Trace Studio attribution. Never copy provider messages or call arguments into an observation."""

import json
import re
from contextlib import contextmanager
from contextvars import ContextVar

from .catalog import TOOLS

# Match the fixed slot names understood by the existing Trace Studio client.
# The category keys retain their more precise meaning for API consumers.
SLOTS = {
    "system": "system_prompt",
    "tools": "tool_catalog",
    "history": "current_context",
    "digest": "execution_context",
    "memory": "memory_context",
    "evidence": "reference_context",
    "user": "focus",
}
_HISTORY = {
    "NONE",
    "FORMAT",
    "TOPIC",
    "EXAMPLE",
    "CLARIFICATION",
    "REWRITE",
    "RECAP",
    "CONTINUE",
    "COMPACT",
    "STORY",
    "EXCERPT",
    "RECENT",
    "DIGEST",
    "DIGEST_REUSED",
    "GENERATIVE",
    "GENERATIVE_REUSED",
    "DIGEST_INPUT",
}
_STAGE = re.compile(r"proposal|confirmation|writing|classify-[0-9]{1,2}|merge-[0-9]{1,2}-[0-9]{1,2}")
inputs = ContextVar("trace_inputs", default=None)


@contextmanager
def observed(**metadata):
    """Pass host-side attribution to this call only. No extra fields on the wire."""
    token = inputs.set(metadata)
    try:
        yield
    finally:
        inputs.reset(token)


def _size(value):
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return len(value.encode("utf-8"))


def measure(payload, *, digest=False):
    """Count raw content bytes and compact structured fields, excluding role/id wrappers."""
    hints = inputs.get() or {}
    sizes = dict.fromkeys(SLOTS, 0)
    messages = payload["messages"]
    current = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=-1)
    for i, msg in enumerate(messages):
        n = _size(msg.get("content") or "")
        role = msg.get("role")
        if role in ("system", "developer"):
            sizes["system"] += n
        elif role == "tool":
            sizes["evidence"] += n
        elif digest:
            sizes["history"] += n
        elif role == "user" and i == current:
            evidence = min(n, hints.get("evidence", 0))
            sizes["evidence"] += evidence
            sizes["user"] += n - evidence
        elif i == hints.get("memory_index"):
            sizes["memory"] += n
        else:
            summarized = min(n, hints.get("digest_bytes", 0)) if i == 1 else 0
            sizes["digest"] += summarized
            sizes["history"] += n - summarized
        if msg.get("tool_calls"):
            sizes["history"] += _size(msg["tool_calls"])
    if payload.get("tools"):
        sizes["tools"] = _size(payload["tools"])
    if payload.get("response_format"):
        sizes["system"] += _size(payload["response_format"])
    result = dict(
        sizes=sizes,
        request=_size(payload),
        mode="DIGEST_INPUT" if digest else hints.get("chatMode", "NONE"),
        pairs=hints.get("chatPairs", 0),
        summarized=hints.get("chatSummaryPairs", 0),
        omitted=hints.get("omitted", 0),
    )
    if stage := hints.get("stage"):
        result.update(stage=stage, parents=list(hints["parents"]))
    return result


def context_attributes(receipt):
    """Rebuild the public projection from bounded numbers and a fixed vocabulary."""
    if not isinstance(receipt, dict):
        return {}
    sizes = receipt.get("sizes")
    if not isinstance(sizes, dict) or sizes.keys() != SLOTS.keys():
        return {}
    counts = [receipt.get(k) for k in ("request", "pairs", "summarized", "omitted")]
    mode = receipt.get("mode")
    if (
        not isinstance(mode, str)
        or mode not in _HISTORY
        or any(type(n) is not int or not 0 <= n < 2**31 for n in (*sizes.values(), *counts))
    ):
        return {}
    total = sum(sizes.values())
    attrs = {
        "context.schema_version": "1.0",
        "context.projection_version": "content-utf8-v1",
        "context.request_bytes": receipt["request"],
        "context.input_bytes": total,
        "context.history_mode": mode,
        "context.history_pairs": receipt["pairs"],
        "context.summary_pairs": receipt["summarized"],
        "context.omitted_turns": receipt["omitted"],
        "context.compaction_segments": int(bool(sizes["digest"])),
        "context.present_slots": [slot for name, slot in SLOTS.items() if sizes[name]],
        "context.slot_bytes": [f"{slot}:{sizes[name]}" for name, slot in SLOTS.items() if sizes[name]],
    }
    for name in SLOTS:
        attrs[f"context.{name}_bytes"] = sizes[name]
        attrs[f"context.{name}_share"] = sizes[name] / total if total else 0.0
    return attrs


def feedback_dependencies(span, receipt, prior):
    """Link measured model stages only. Cache hits have no synthetic predecessor."""
    if not isinstance(receipt, dict):
        return
    stage, parents = receipt.get("stage"), receipt.get("parents")
    if (
        not isinstance(parents, list)
        or len(parents) > 4
        or any(not isinstance(s, str) or not _STAGE.fullmatch(s) for s in (stage, *parents))
    ):
        return
    attrs = span["attributes"]
    refs = [prior[p] for p in parents if p in prior]
    attrs.update(
        {
            "analysis.job_id": attrs["run.id"],
            "analysis.phase": stage.split("-")[0].upper(),
            "analysis.predecessor_span_ids": refs,
            "analysis.dependencies_complete": len(refs) == len(parents),
        }
    )
    if span["status"] == "OK":
        prior[stage] = span["spanId"]


def response_metrics(span, msg, usage, tools):
    if isinstance(usage, dict):
        for source, target in (
            ("prompt_cache_hit_tokens", "cache_hit_tokens"),
            ("prompt_cache_miss_tokens", "cache_miss_tokens"),
        ):
            value = usage.get(source)
            if type(value) is int and 0 <= value < 2**53:
                span[target] = value
    if not tools:
        return
    calls = msg.get("tool_calls")
    if isinstance(calls, list) and 1 <= len(calls) <= 4:
        selected = []
        for call in calls:
            function = call.get("function") if isinstance(call, dict) else None
            name = function.get("name") if isinstance(function, dict) else None
            if not isinstance(name, str) or name not in TOOLS:
                return
            selected.append(name)
        # A proposal is not evidence of successful execution.
        span.update(decision="CALL_TOOL", selected_tools=selected)
    elif not calls and not msg.get("function_call") and isinstance(msg.get("content"), str):
        span["decision"] = "FINAL_ANSWER"


def usage_summary(items, attempts):
    """Only complete input/output pairs contribute to a combined total. Preserve partial coverage."""
    reported = [
        item
        for item in items
        if item.get("prompt_tokens") is not None and item.get("completion_tokens") is not None
    ]
    complete = bool(reported) and len(reported) == attempts == len(items)
    data = {
        "usage.scope": "RUN",
        "usage.attempted_calls": attempts,
        "usage.reported_calls": len(reported),
        "usage.unreported_calls": max(0, attempts - len(reported)),
        "usage.complete": complete,
        "usage.state": "REPORTED" if complete else "PARTIAL" if reported else "NOT_REPORTED",
    }
    if reported:
        data["usage.input_tokens"] = sum(item["prompt_tokens"] for item in reported)
        data["usage.output_tokens"] = sum(item["completion_tokens"] for item in reported)
        data["usage.total_tokens"] = data["usage.input_tokens"] + data["usage.output_tokens"]
    for key in ("cache_hit_tokens", "cache_miss_tokens"):
        values = [item[key] for item in items if key in item]
        if values:
            data["usage." + key] = sum(values)
    return data


def model_attributes(item):
    done = "end" in item
    result = item["result"] if done else "UNSET"
    fields = {
        **context_attributes(item.get("context")),
        "span.type": "llm_inference",
        "node.type": "MODEL",
        "node.status": {"ERROR": "FAILED", "OK": "SUCCEEDED", "UNSET": "RUNNING"}[result],
        "model.name": item["model"],
        "model.dispatched": item.get("dispatched", True),
        "model.usage_state": item["state"],
        "model.input_tokens": item.get("prompt_tokens"),
        "model.output_tokens": item.get("completion_tokens"),
        "model.total_tokens": item.get("total"),
    }
    if item.get("decision") == "PREPARATION":
        for key in ("candidate_count", "alternative_count", "repair_count"):
            if type(item.get(key)) is int and 0 <= item[key] <= 32:
                fields["model." + key] = item[key]
        if item.get("emotion") in ("POSITIVE", "NEGATIVE", "NEUTRAL", "UNKNOWN"):
            fields["model.emotion"] = item["emotion"]
            fields["model.emotion_degraded"] = item.get("emotion_degraded") is True
    for key in (
        "digest",
        "streaming",
        "cache_hit_tokens",
        "cache_miss_tokens",
        "http_status",
        "finish_reason",
        "decision",
        "selected_tools",
        "expected_tool",
        "validation",
        "issues",
    ):
        if key in item:
            fields["model." + key] = item[key]
    if "first_ms" in item:
        fields["model.first_token_ms"] = item["first_ms"]
    if "response_ms" in item:
        fields["model.response_ms"] = item["response_ms"]
    elif done and result == "OK":
        # Legacy/video observations only provide the complete client-side interval.
        fields["model.response_ms"] = max(0, item["end"] - item["start"]) / 1e6
    return fields, result
