"""Read bounded chat-completions SSE, including fragmented tool calls."""

import json
from time import monotonic

from .contracts import AgentError


def validate_finish(reason, has_calls: bool):
    if reason not in ("stop", "tool_calls") or has_calls != (reason == "tool_calls"):
        raise AgentError("INCOMPLETE_MODEL_RESPONSE")


async def bounded_lines(response):
    # Reject a missing line terminator at the byte boundary. HTTPX's line
    # iterator would otherwise buffer until an entire line arrives.
    data = bytearray()
    seen = 0
    skip_lf = False
    async for chunk in response.aiter_bytes():
        seen += len(chunk)
        if seen > 1024 * 1024:
            raise AgentError("INVALID_MODEL_RESPONSE")
        for byte in chunk:
            if skip_lf and byte == 10:
                skip_lf = False
                continue
            skip_lf = byte == 13
            if byte in (10, 13):
                yield data.decode("utf-8")
                data.clear()
            else:
                data.append(byte)
    if data:
        yield data.decode("utf-8")


async def assemble(response, publish=None, *, first_token=None, on_finish=None):
    pending = ""
    emitted = 0
    last = None
    calls = {}
    content = []
    reasoning = []
    finish = None
    usage = None
    ended = False
    async for line in bounded_lines(response):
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
        if publish and (delta.get("tool_calls") or delta.get("function_call")):
            raise AgentError("INVALID_TOOL_CALL")
        if first_token and (delta.get("content") or delta.get("reasoning_content")):
            first_token()
            first_token = None
        if piece := delta.get("content"):
            if not isinstance(piece, str):
                raise AgentError("INVALID_MODEL_RESPONSE")
            content.append(piece)
            if publish:
                pending += piece
                now = monotonic()
                if emitted < 395 and (last is None or now - last >= 0.075 or len(pending) >= 768):
                    await publish(pending)
                    emitted += 1
                    pending = ""
                    last = now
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
                piece = (fragment.get("function") or {}).get(key) or ""
                if first_token and piece:
                    first_token()
                    first_token = None
                call["function"][key] += piece
        finish = item.get("finish_reason")
    # A complete event stream can still be truncated by the provider.
    if ended and on_finish:
        on_finish(finish, usage)
    if not ended:
        raise AgentError("INCOMPLETE_MODEL_RESPONSE")
    validate_finish(finish, bool(calls))
    if publish and pending:
        await publish(pending)
    msg = {"role": "assistant", "content": "".join(content)}
    if reasoning:
        msg["reasoning_content"] = "".join(reasoning)
    if calls:
        msg["tool_calls"] = [calls[i] for i in range(len(calls))]
    return {"choices": [{"message": msg, "finish_reason": finish}], "usage": usage}
