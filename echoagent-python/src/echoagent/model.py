"""Bounded OpenAI-compatible model adapter. Never sends website credentials."""

import asyncio
import json
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import monotonic_ns, time_ns

import httpx

from . import structured
from .contracts import AgentError
from .stream import assemble, validate_finish
from .trace_metrics import measure, response_metrics

MAX_CALLS = 16
TOKEN_LIMIT = 64000
MAX_TURNS = 8
MODEL_TIMEOUT = 30


@dataclass
class Usage:
    calls: int = 0
    tokens: int = 0
    observations: list = field(default_factory=list)
    checkpoint: object = None
    final_stream: str | None = None
    publish: object = None
    audit: object = None
    preparing: bool = False
    proposal_active: bool = False
    active_requests: int = 0


usage: ContextVar[Usage | None] = ContextVar("usage", default=None)


class Model:
    def __init__(self, client, settings, limit=3072):
        self.limit = limit
        self.stream = settings.model_stream
        self.structured = getattr(settings, "model_structured", False)
        self.live_chat = settings.live_chat
        self.client = client
        self.url = settings.model_url + "/chat/completions"
        self.name = settings.model_name
        self.key = settings.model_token

    async def classify(self, instruction: str, text: str, candidate: str):
        spec = structured.decision(candidate)
        guide = instruction.removesuffix(f"只输出 {candidate} 或 clarify。")
        guide += f"仅输出 JSON，decision 只能是 {candidate} 或 clarify，条件不明确时选 clarify。"
        msg = await self.invoke(
            [{"role": "system", "content": guide}, {"role": "user", "content": text}],
            response_format=spec,
            limit=64,
        )
        return structured.label(msg, candidate)

    async def propose(self, prep_input, *, joint_recheck=None):
        """One metered preparation stage. An optional joint repair shares its lock and deadline."""
        from .plan_proposal import parse_proposal, proposal_format, proposal_messages

        meter = usage.get()
        if meter is None:
            raise AgentError("MISSING_PLAN_BUDGET")
        if meter.preparing or meter.proposal_active or meter.active_requests:
            raise AgentError("PLAN_BUDGET_BUSY")
        if not self.structured:
            raise AgentError("PLAN_SCHEMA_REQUIRED")
        meter.preparing = meter.proposal_active = True
        index = len(meter.observations)
        decision = "ERROR"
        try:
            async with asyncio.timeout(MODEL_TIMEOUT):
                if joint_recheck is not None:
                    from .joint_recognition import recognize

                    result = await recognize(self, meter, prep_input, joint_recheck)
                else:
                    msg = await self._invoke(
                        meter,
                        proposal_messages(prep_input),
                        response_format=proposal_format(prep_input),
                        limit=1024,
                        _proposal=True,
                    )
                    result = parse_proposal(msg, prep_input)
            decision = "CLARIFY" if result.needs_clarification else "READY"
            return result
        except TimeoutError:
            decision = "ADAPTER_TIMEOUT"
            raise AgentError("ADAPTER_TIMEOUT") from None
        except AgentError as exc:
            decision = exc.code
            raise
        finally:
            meter.preparing = meter.proposal_active = False
            if len(meter.observations) > index:
                meter.observations[-1]["proposal"] = decision

    async def summarize(self, messages, schema, recheck):
        """One optional structured call on the current run, with room left for its answer."""
        meter = usage.get()
        if not meter or meter.preparing or meter.proposal_active or meter.active_requests:
            raise AgentError("DIGEST_UNAVAILABLE")
        meter.active_requests += 1
        try:
            return await self._invoke(
                meter, messages, response_format=schema, limit=768, digest=True, recheck=recheck
            )
        finally:
            meter.active_requests -= 1

    async def invoke(
        self,
        messages,
        tools=None,
        *,
        live=False,
        required=False,
        response_format=None,
        limit=None,
        recheck=None,
    ):
        # A checkpoint or audit can yield before the first observation has been recorded.
        # Reserve the entire request to prevent a parallel proposal sharing its Usage.
        count = usage.get() or Usage()
        if count.proposal_active:
            raise AgentError("PLAN_BUDGET_BUSY")
        count.active_requests += 1
        try:
            return await self._invoke(
                count,
                messages,
                tools,
                live=live,
                required=required,
                response_format=response_format,
                limit=limit,
                recheck=recheck,
            )
        finally:
            count.active_requests -= 1

    async def _invoke(
        self,
        count,
        messages,
        tools=None,
        *,
        live=False,
        required=False,
        response_format=None,
        limit=None,
        _proposal=False,
        joint_attempt=None,
        digest=False,
        recheck=None,
    ):
        if live and (tools is not None or not self.stream or not self.live_chat):
            raise AgentError("INVALID_LIVE_REQUEST")
        reserved = self.limit if limit is None else min(self.limit, limit)
        payload = {
            "model": self.name,
            "messages": messages,
            "max_tokens": reserved,
            "stream": self.stream and not (_proposal or digest),
        }
        if response_format:
            if not (self.structured or digest) or tools or live:
                raise AgentError("INVALID_MODEL_RESPONSE")
            payload["response_format"] = response_format
        if required:
            if not tools or live:
                raise AgentError("INVALID_TOOL_CALL")
            payload["tool_choice"] = "required"
            if self.structured:
                payload["parallel_tool_calls"] = False
        if tools:
            payload["tools"] = tools
        cost = len(json.dumps(payload, ensure_ascii=False).encode()) + reserved
        if joint_attempt == 1:
            # Leave at least one foreground turn, its input and the pinned output reservation.
            if count.calls + 2 > MAX_CALLS or count.tokens + cost + 32000 + self.limit > TOKEN_LIMIT:
                raise AgentError("INVALID_PLAN_PROPOSAL")
        # Reserve the pinned model's completion limit as well as the chat input.
        if digest and (count.calls + 2 > MAX_CALLS or count.tokens + cost + 32000 + self.limit > TOKEN_LIMIT):
            raise AgentError("DIGEST_UNAVAILABLE")
        if count.calls >= MAX_CALLS:
            raise AgentError("MODEL_CALL_BUDGET_EXCEEDED")
        if count.tokens + cost > TOKEN_LIMIT:
            raise AgentError("MODEL_TOKEN_BUDGET_EXCEEDED")
        if count.checkpoint:
            await count.checkpoint()
        count.final_stream = None
        span = {"model": self.name, "start": time_ns(), "state": "UNKNOWN", "result": "ERROR"}
        span["context"] = measure(payload, digest=digest)
        if digest:
            span["digest"] = True
        if recheck:
            span["dispatched"] = False
        count.observations.append(span)
        count.calls += 1
        count.tokens += cost
        if count.audit:
            await count.audit(count)
        # The durable reservation can include a database wait. Measure the
        # transport separately so response time and TTFT share one origin.
        started = monotonic_ns()

        def first_token():
            span["first_ms"] = (monotonic_ns() - started) / 1e6

        def on_finish(reason, reported):
            # Count a billed completion even if the result is unusable. Never
            # record an arbitrary provider string or release a partial tool.
            if reason in ("length", "stop", "content_filter", "tool_calls"):
                span["finish_reason"] = reason
            billed = (reported or {}).get("total_tokens")
            if type(billed) is int and billed > 0:
                span.update(state="REPORTED", total=billed)
                for key in ("prompt_tokens", "completion_tokens"):
                    v = reported.get(key)
                    if type(v) is int and v >= 0:
                        span[key] = v
                count.tokens += billed - cost
                if count.tokens > TOKEN_LIMIT:
                    raise AgentError("MODEL_TOKEN_BUDGET_EXCEEDED")

        try:
            if recheck:
                await recheck()
                started = monotonic_ns()
                span["dispatched"] = True
            async with self.client.stream(
                "POST",
                self.url,
                json=payload,
                timeout=MODEL_TIMEOUT,
                headers={"Authorization": "Bearer " + self.key},
            ) as response:
                span["http_status"] = response.status_code
                response.raise_for_status()
                span["streaming"] = payload["stream"] and response.headers.get(
                    "content-type", ""
                ).lower().startswith("text/event-stream")
                if span["streaming"]:
                    raw = await assemble(
                        response,
                        count.publish if live else None,
                        first_token=first_token,
                        on_finish=on_finish,
                    )
                else:
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        data.extend(chunk)
                        if len(data) > 1024 * 1024:
                            raise AgentError("INVALID_MODEL_RESPONSE")
                    raw = structured.decode_object(data) if _proposal or digest else json.loads(data)
                    on_finish(raw["choices"][0].get("finish_reason"), raw.get("usage"))
                    if digest and len(raw["choices"]) != 1:
                        raise AgentError("INVALID_MODEL_RESPONSE")
                    if _proposal and len(raw["choices"]) != 1:
                        raise AgentError("INVALID_PLAN_PROPOSAL")
            span["response_ms"] = (monotonic_ns() - started) / 1e6
            choice = raw["choices"][0]
            msg = choice.get("message")
            if joint_attempt is not None:
                if (
                    any(
                        isinstance(part, dict) and part.get("refusal") is not None
                        for part in (raw, choice, msg)
                    )
                    or choice.get("finish_reason") == "content_filter"
                ):
                    raise AgentError("MODEL_REFUSAL")
                if choice.get("finish_reason") != "stop" or any(
                    part.get(field) is not None
                    for part in (raw, choice)
                    for field in ("tool_calls", "function_call")
                ):
                    raise AgentError("INVALID_PLAN_PROPOSAL")
            if digest and (
                choice.get("finish_reason") != "stop"
                or not isinstance(msg, dict)
                or any(
                    part.get(field) is not None
                    for part in (raw, choice, msg)
                    for field in ("refusal", "tool_calls", "function_call")
                )
            ):
                raise AgentError("INVALID_MODEL_RESPONSE")
            if _proposal and choice.get("finish_reason") == "content_filter":
                raise AgentError("MODEL_REFUSAL")
            if (
                _proposal
                and isinstance(msg, dict)
                and (msg.get("tool_calls") is not None or msg.get("function_call") is not None)
            ):
                raise AgentError("INVALID_PLAN_PROPOSAL")
            # Some legacy JSON providers omit the marker. SSE always requires it.
            if not span["streaming"] and "finish_reason" in choice:
                validate_finish(
                    choice["finish_reason"], isinstance(msg, dict) and bool(msg.get("tool_calls"))
                )
            if not isinstance(msg, dict) or msg.get("role") != "assistant":
                raise AgentError("INVALID_MODEL_RESPONSE")
            if live and (msg.get("tool_calls") or msg.get("function_call")):
                raise AgentError("INVALID_TOOL_CALL")
            if self.stream and tools and not msg.get("tool_calls") and isinstance(msg.get("content"), str):
                count.final_stream = msg["content"].strip()
            response_metrics(span, msg, raw.get("usage"), tools)
            span["result"] = "OK"
            return msg
        except httpx.TimeoutException:
            raise AgentError("ADAPTER_TIMEOUT") from None
        except httpx.HTTPError:
            raise AgentError("MODEL_UNAVAILABLE", 503) from None
        except (KeyError, ValueError, TypeError, IndexError, AttributeError, RecursionError):
            raise AgentError("INVALID_MODEL_RESPONSE") from None

        finally:
            if joint_attempt is not None and not span.get("dispatched"):
                # Keep the audited attempt, but release the unused reservation only
                # when the local pre-dispatch check is known to have stopped it.
                count.tokens -= cost
                span["state"] = "NOT_DISPATCHED"
            span["end"] = time_ns()
            if count.audit:
                await count.audit(count)

    async def complete(self, system: str, user: str, *, response_format=None) -> str:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        if response_format is None:
            msg = await self.invoke(messages)
        else:
            msg = await self.invoke(messages, response_format=response_format, limit=1024)
            if msg.get("refusal") or msg.get("function_call"):
                raise AgentError("INVALID_MODEL_RESPONSE")
        if msg.get("tool_calls") or not isinstance(msg.get("content"), str) or not msg["content"].strip():
            raise AgentError("INVALID_MODEL_RESPONSE")
        return msg["content"].strip()
