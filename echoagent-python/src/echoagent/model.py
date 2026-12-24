"""Bounded OpenAI-compatible model adapter. Never sends website credentials."""

import json
from contextvars import ContextVar
from dataclasses import dataclass

import httpx

from .contracts import AgentError


@dataclass
class Usage:
    calls: int = 0
    tokens: int = 0


usage: ContextVar[Usage | None] = ContextVar("usage", default=None)


class Model:
    def __init__(self, client, settings):
        self.client = client
        self.url = settings.model_url + "/chat/completions"
        self.name = settings.model_name
        self.key = settings.model_token

    async def invoke(self, messages, tools=None):
        count = usage.get() or Usage()
        payload = {"model": self.name, "messages": messages, "max_tokens": 3072, "stream": False}
        if tools:
            payload["tools"] = tools
        cost = len(json.dumps(payload, ensure_ascii=False).encode()) + 3072
        if count.calls >= 16:
            raise AgentError("MODEL_CALL_BUDGET_EXCEEDED")
        if count.tokens + cost > 64000:
            raise AgentError("MODEL_TOKEN_BUDGET_EXCEEDED")
        count.calls += 1
        count.tokens += cost
        try:
            async with self.client.stream(
                "POST", self.url, json=payload, timeout=30, headers={"Authorization": "Bearer " + self.key}
            ) as response:
                response.raise_for_status()
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > 1024 * 1024:
                        raise AgentError("INVALID_MODEL_RESPONSE")
            raw = json.loads(data)
            msg = raw["choices"][0]["message"]
            billed = (raw.get("usage") or {}).get("total_tokens")
            if type(billed) is int and billed > 0:
                count.tokens += billed - cost
                if count.tokens > 64000:
                    raise AgentError("MODEL_TOKEN_BUDGET_EXCEEDED")
            if not isinstance(msg, dict) or msg.get("role") != "assistant":
                raise AgentError("INVALID_MODEL_RESPONSE")
            return msg
        except httpx.TimeoutException:
            raise AgentError("ADAPTER_TIMEOUT") from None
        except httpx.HTTPError:
            raise AgentError("MODEL_UNAVAILABLE", 503) from None
        except (KeyError, ValueError, TypeError, IndexError, AttributeError, RecursionError):
            raise AgentError("INVALID_MODEL_RESPONSE") from None

    async def complete(self, system: str, user: str) -> str:
        msg = await self.invoke([{"role": "system", "content": system}, {"role": "user", "content": user}])
        if msg.get("tool_calls") or not isinstance(msg.get("content"), str) or not msg["content"].strip():
            raise AgentError("INVALID_MODEL_RESPONSE")
        return msg["content"].strip()
