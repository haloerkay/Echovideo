"""Trace Studio attribution. Never copy provider messages or call arguments into an observation."""

from .catalog import TOOLS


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
