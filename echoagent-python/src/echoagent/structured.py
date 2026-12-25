"""Opt-in provider schemas. Always check responses again against host-owned inputs."""

import json

from .contracts import AgentError


def object_schema(**fields):
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


def schema_format(name, schema):
    return {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}}


def decision(candidate):
    if candidate not in ("video", "feedback"):
        raise AgentError("INVALID_MODEL_RESPONSE")
    return schema_format("intent", object_schema(decision={"type": "string", "enum": [candidate, "clarify"]}))


def _unique(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate field")
    return value


def decode_object(raw):
    """Reject duplicate keys throughout a proposal or its non-streamed envelope."""
    value = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(value, dict):
        raise ValueError("Expected one JSON object")
    return value


def label(message, candidate):
    content = message.get("content")
    if (
        not isinstance(content, str)
        or len(content) > 256
        or message.get("tool_calls")
        or message.get("function_call")
        or message.get("refusal")
    ):
        raise AgentError("INVALID_MODEL_RESPONSE")
    try:
        parsed = json.loads(content, object_pairs_hook=_unique)
    except (ValueError, RecursionError) as exc:
        raise AgentError("INVALID_MODEL_RESPONSE") from exc
    if (
        not isinstance(parsed, dict)
        or parsed.keys() != {"decision"}
        or parsed["decision"] not in (candidate, "clarify")
    ):
        raise AgentError("INVALID_MODEL_RESPONSE")
    return {"role": "assistant", "content": parsed["decision"]}
