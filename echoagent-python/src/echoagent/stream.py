"""Read bounded chat-completions SSE, including fragmented tool calls."""

import json

from .contracts import AgentError


async def assemble(response):
    calls = {}
    content = []
    reasoning = []
    finish = None
    usage = None
    seen = 0
    ended = False
    async for line in response.aiter_lines():
        seen += len(line.encode()) + 1
        if seen > 1024 * 1024:
            raise AgentError("INVALID_MODEL_RESPONSE")
        if not line or line.startswith((":", "event:", "id:")):
            continue
        if not line.startswith("data:"):
            raise AgentError("INVALID_MODEL_RESPONSE")
        payload = line[5:].lstrip()
        if payload == "[DONE]":
            ended = True
            break
        part = json.loads(payload)
        if part.get("usage"):
            usage = part["usage"]
        choices = part.get("choices", [])
        if not choices:
            continue
        item = choices[0]
        if len(choices) != 1 or item.get("index", 0) != 0 or finish:
            raise AgentError("INVALID_MODEL_RESPONSE")
        delta = item.get("delta") or {}
        if delta.get("content"):
            content.append(delta["content"])
        if delta.get("reasoning_content"):
            reasoning.append(delta["reasoning_content"])
        for fragment in delta.get("tool_calls") or []:
            index = fragment["index"]
            if type(index) is not int or not 0 <= index < 4 or fragment.get("type", "function") != "function":
                raise AgentError("INVALID_TOOL_CALL")
            call = calls.setdefault(
                index, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
            )
            if fragment.get("id"):
                if call["id"] and call["id"] != fragment["id"]:
                    raise AgentError("INVALID_TOOL_CALL")
                call["id"] = fragment["id"]
            for key in ("name", "arguments"):
                call["function"][key] += (fragment.get("function") or {}).get(key) or ""
        finish = item.get("finish_reason")
    if not ended or finish not in ("stop", "tool_calls") or bool(calls) != (finish == "tool_calls"):
        raise AgentError("INCOMPLETE_MODEL_RESPONSE")
    msg = {"role": "assistant", "content": "".join(content)}
    if reasoning:
        msg["reasoning_content"] = "".join(reasoning)
    if calls:
        msg["tool_calls"] = [calls[i] for i in range(len(calls))]
    return {"choices": [{"message": msg, "finish_reason": finish}], "usage": usage}
