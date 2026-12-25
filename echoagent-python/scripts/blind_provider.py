"""Model transports for synthetic evaluation only. No access to evaluation fixtures or scores."""

import json
import os
import re
from itertools import count
from urllib.parse import urlsplit

import httpx
from shadow_stub import propose

from echoagent.config import Settings
from echoagent.local_provider import endpoint
from echoagent.service import Service


def _remote(base, model, key_env):
    if not isinstance(key_env, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", key_env):
        raise ValueError("--api-key-env must name an environment variable")
    secret = os.getenv(key_env, "")
    if not secret or not secret.isascii() or not secret.isprintable() or any(c.isspace() for c in secret):
        raise ValueError("Missing or invalid API key in the named environment variable")
    try:
        parsed = urlsplit(base)
        url = httpx.URL(base)
        safe = (
            parsed.hostname
            and parsed.hostname == url.host
            and parsed.port != 0
            and (
                parsed.scheme == "https"
                or (parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "::1", "localhost"})
            )
            and not re.search(r"[\s\\?#@]", base)
            and base.isprintable()
            and not parsed.username
            and not parsed.password
            and secret not in base
            and secret not in model
        )
    except (ValueError, httpx.InvalidURL):
        safe = False
    if not safe:
        raise ValueError(
            "Use an HTTPS API base without credentials, query or fragment (HTTP only on loopback)"
        )
    return base.rstrip("/"), secret


class _Provider(httpx.AsyncBaseTransport):
    """Authenticate only the one selected completion endpoint. No proxy, redirect or request log."""

    def __init__(self, base, key):
        self.url = httpx.URL(base + "/chat/completions")
        self._key = key
        self._transport = httpx.AsyncHTTPTransport(trust_env=False)

    async def handle_async_request(self, request):
        request.headers.pop("authorization", None)
        if request.method != "POST" or request.url != self.url:
            raise httpx.RequestError("Unexpected blind evaluation request", request=request)
        if self._key:
            request.headers["authorization"] = "Bearer " + self._key
        try:
            return await self._transport.handle_async_request(request)
        finally:
            request.headers.pop("authorization", None)

    async def aclose(self):
        await self._transport.aclose()


def make_service(mode, *, model=None, local_port=None, base_url=None, api_key_env=None, mock=False):
    """Return an isolated demo service. The caller owns start() and close()."""
    if mode not in {"standard", "guided", "structured", "autonomous"}:
        raise ValueError("Unknown model policy")
    if mock:
        if any(v is not None for v in (model, local_port, base_url, api_key_env)):
            raise ValueError("Mock mode cannot use a model, endpoint or credentials")
        base, model = "https://offline.invalid/v1", "mock-strong-v1"
        transport = httpx.MockTransport(MockStrongModel())
    else:
        if (
            not isinstance(model, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,255}", model)
            or "://" in model
        ):
            raise ValueError("Provide a valid model identifier")
        if local_port is not None:
            if base_url is not None or api_key_env is not None:
                raise ValueError("Local port cannot use a custom endpoint or credentials")
            base, key = endpoint(local_port, model), None
        elif isinstance(base_url, str) and base_url:
            base, key = _remote(base_url, model, api_key_env)
        else:
            raise ValueError("Choose a local port or API base")
        transport = _Provider(base, key)
    settings = Settings(
        model_url=base,
        model_name=model,
        model_token="transport-managed",
        model_first=True,
        model_guided=mode != "standard",
        model_structured=mode in {"structured", "autonomous"},
        autonomous=mode == "autonomous",
    )
    return Service(settings, transport)


def _draft_items(schema):
    fields = schema["items"]["properties"]
    if "feedback_topic_id" in fields and not fields["feedback_topic_id"].get("enum"):
        return None
    items = []
    for index in range(schema.get("minItems", 1)):
        item = {"text": f"建议 {index + 1}，这里能再举个例子吗？"}
        if "playback_ms" in fields:
            bounds = fields["playback_ms"]
            item["playback_ms"] = min(bounds["minimum"] + index, bounds["maximum"])
        if "feedback_topic_id" in fields:
            item["feedback_topic_id"] = fields["feedback_topic_id"]["enum"][0]
        items.append(item)
    return items


def _receipts(messages):
    names, receipts = {}, {}
    for msg in messages:
        if msg["role"] == "assistant":
            names.update((call["id"], call["function"]["name"]) for call in msg.get("tool_calls", []))
        if msg["role"] == "tool":
            result = json.loads(msg["content"])
            if "error_code" not in result:
                receipts.setdefault(names[msg["tool_call_id"]], []).append(result)
    return receipts


def _next(plan, results):
    """Script the ordinary function-calling policy from host bindings and completed tool messages."""
    kind = plan.get("intent")
    if kind in ("chat", "knowledge"):
        return None
    if "read_skill" not in results:
        return "read_skill", {"name": plan["skill"]}
    scope = plan["confirmed_conditions"]
    if kind == "metric":
        for day in scope["dates"]:
            if day not in {r["date"] for r in results.get("query_video_metrics", [])}:
                return "query_video_metrics", dict(
                    video_id=scope["video_id"], metric=scope["metric"], date=day
                )
    if kind == "overview":
        return "query_danmaku", scope
    if kind == "history":
        return "read_history", scope if scope["query"] else {}
    if kind == "report" and "read_report" not in results:
        return "read_report", scope
    if kind == "catalog" and "search_my_videos" not in results:
        return "search_my_videos", {}
    if kind == "transcript":
        return "read_video_transcript", {}
    vision = results.get("analyze_video_content", [{}])[0].get("evidence_id")
    if (kind in ("video", "draft") or scope.get("vision")) and not vision:
        return "analyze_video_content", {
            k: scope[k] for k in ("video_id", "start_ms", "end_ms") if k in scope
        }
    if kind == "video" and scope["report"]:
        return "create_video_report", {"evidence_id": vision}
    source = {"video_evidence_id": vision} if vision else {}
    if kind == "feedback":
        if scope["report"]:
            if "prepare_feedback_materials" not in results:
                return "prepare_feedback_materials", {}
            mid = results["prepare_feedback_materials"][0]["materials_id"]
            return "generate_feedback_report", dict(materials_id=mid, **source)
        return "analyze_feedback", source
    if kind == "draft":
        if scope["feedback"]:
            if "analyze_feedback" not in results:
                return "analyze_feedback", source
            source["feedback_evidence_id"] = results["analyze_feedback"][0]["evidence_id"]
        return f"prepare_{scope['kind'].lower()}_draft", dict(video_id=scope["video_id"], **source)
    return None


def _text(payload, system):
    """The proposal stub receives only the candidate labels and fact projection sent on the wire."""
    schema = payload.get("response_format", {}).get("json_schema", {})
    if schema.get("name") == "plan_v1":
        visible = json.loads(payload["messages"][-1]["content"])
        facts = {f["ref"]: f["value"] for f in visible["facts"]}
        return json.dumps(propose(facts, visible["candidates"], extended=True), ensure_ascii=False)
    if schema.get("name") == "intent":
        label = schema["schema"]["properties"]["decision"]["enum"][0]
        return json.dumps({"decision": label})
    if match := re.search(r"只输出 (video|feedback) 或 clarify", system):
        return match[1]
    if schema.get("name") == "feedback_topics" or '"topics"' in system:
        rows = json.loads(payload["messages"][-1]["content"])
        topics = [
            dict(
                title="观众反馈",
                observation="见所引留言。",
                recommendation="核对原文后回复。",
                members=[r["id"]],
            )
            for r in rows[:1]
        ]
        return json.dumps({"topics": topics}, ensure_ascii=False)
    return "请说明希望处理的内容。"


class MockStrongModel:
    """Protocol double using only visible planning facts, bindings and tool receipts."""

    def __init__(self):
        self._calls = count(1)

    def __call__(self, request):
        data = json.loads(request.content)
        system = data["messages"][0]["content"]
        tools = {t["function"]["name"]: t["function"]["parameters"] for t in data.get("tools", [])}
        if not tools:
            message = {"content": _text(data, system)}
        else:
            if data.get("tool_choice") == "required":
                step = json.loads(system.rsplit("\n", 1)[-1])
                action = step["name"], step["arguments"]
            else:
                plan = json.loads(system[system.index("{") :])
                action = _next(plan, _receipts(data["messages"]))
            if action:
                name, args = action
                if name not in tools:
                    name, args = "ask_clarification", {"question": "请确认任务所需条件。"}
                if name in ("prepare_comment_draft", "prepare_danmaku_draft"):
                    items = _draft_items(tools[name]["properties"]["items"])
                    if items:
                        args["items"] = items
                    else:
                        name, args = "ask_clarification", {"question": "请提供可引用的反馈主题。"}
                function = {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}
                call = {"type": "function", "id": f"mock_{next(self._calls)}", "function": function}
                message = {"tool_calls": [call]}
            else:
                message = {"content": "请根据本轮可核验材料作答。"}
        finish = "tool_calls" if "tool_calls" in message else "stop"
        choice = {"message": dict(role="assistant", **message), "finish_reason": finish}
        return httpx.Response(200, json={"choices": [choice]})
