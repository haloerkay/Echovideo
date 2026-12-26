"""Read and verify one repeatable-read export from the Java business bridge."""

import asyncio
import json
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

import httpx
from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from ..contracts import AgentError, Principal

SHANGHAI = ZoneInfo("Asia/Shanghai")
MAX_LINE = 256 * 1024
MAX_BYTES = 64 * 1024 * 1024
MAX_ROWS = 20_000


def _natural(value):
    # JsonConfig serializes primitive and boxed Java Long as decimal strings.
    if isinstance(value, str) and re.fullmatch(r"0|[1-9][0-9]{0,18}", value):
        return int(value)
    return value


def _instant(value):
    return datetime.fromisoformat(value) if isinstance(value, str) else value


Long = Annotated[int, Field(ge=0, le=2**63 - 1), BeforeValidator(_natural)]
Instant = Annotated[AwareDatetime, BeforeValidator(_instant)]
Id = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,18}$")]


class Wire(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Counts(Wire):
    comments: Long
    danmaku: Long
    authorComments: Long
    authorDanmaku: Long
    uniqueAudience: Long


class Receipt(Wire):
    dataAsOf: Instant
    counts: Counts


class Unit(Wire):
    id: str
    source: Literal["COMMENT", "DANMAKU"]
    originalId: Id
    text: str
    replyContext: str
    author: bool
    playbackMs: Long | None = None
    userId: Id | None = None
    createdAt: Instant
    likeCount: Long | None = None
    authorNickname: str = ""
    reply: bool = False

    @property
    def ancestors(self) -> list[dict]:
        return json.loads(self.replyContext, object_pairs_hook=_unique) if self.replyContext else []

    @model_validator(mode="after")
    def check(self):
        if self.id != self.source[0] + ":" + self.originalId:
            raise ValueError("feedback ID/source mismatch")
        if len(self.text.encode("utf-16-le")) > 32768 or len(self.replyContext.encode("utf-16-le")) > 131072:
            raise ValueError("oversize unit")
        if self.source == "DANMAKU" and (self.replyContext or self.reply):
            raise ValueError("danmaku cannot have a parent")
        if self.source == "COMMENT" and self.playbackMs is not None:
            raise ValueError("comment cannot have a playback position")
        chain = self.ancestors
        if not isinstance(chain, list) or len(chain) > 64:
            raise ValueError("invalid parent chain")
        seen = {self.originalId}
        for parent in chain:
            if not isinstance(parent, dict) or not isinstance(parent.get("id"), str) or parent["id"] in seen:
                raise ValueError("missing or cyclic parent")
            if parent.get("parentUnavailable") is not True and not isinstance(parent.get("text"), str):
                raise ValueError("missing parent text")
            seen.add(parent["id"])
        return self


def counts(rows: list[Unit]) -> Counts:
    return Counts(
        comments=sum(u.source == "COMMENT" for u in rows),
        danmaku=sum(u.source == "DANMAKU" for u in rows),
        authorComments=sum(u.author and u.source == "COMMENT" for u in rows),
        authorDanmaku=sum(u.author and u.source == "DANMAKU" for u in rows),
        uniqueAudience=len({u.userId for u in rows if not u.author and u.userId}),
    )


def compact(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()


async def _lines(stream: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    # Bound the pending line even when a misbehaving sender never sends a newline.
    size = 0
    pending = bytearray()
    async for chunk in stream:
        size += len(chunk)
        if size > MAX_BYTES:
            raise AgentError("FULL_ANALYSIS_TOO_LARGE")
        start = 0
        while start < len(chunk):
            end = chunk.find(b"\n", start)
            pending.extend(chunk[start:] if end < 0 else chunk[start:end])
            if len(pending) > MAX_LINE:
                raise AgentError("FULL_ANALYSIS_TOO_LARGE")
            if end < 0:
                break
            yield bytes(pending)
            pending.clear()
            start = end + 1
    if pending:
        yield bytes(pending)


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate field")
    return obj


async def verify(stream: AsyncIterator[bytes], request: dict) -> tuple[list[Unit], Receipt]:
    rows = []
    seen = set()
    receipt = None
    start, end = (datetime.fromisoformat(request[key]).replace(tzinfo=SHANGHAI) for key in ("start", "end"))
    try:
        async for line in _lines(stream):
            frame = json.loads(line.decode(), object_pairs_hook=_unique)
            if receipt or not isinstance(frame, dict) or len(frame) != 1:
                raise ValueError("invalid frame order")
            if "receipt" in frame:
                receipt = Receipt.model_validate(frame["receipt"])
                continue
            if "unit" not in frame:
                raise ValueError("unknown frame")
            if len(rows) >= MAX_ROWS:
                raise AgentError("FULL_ANALYSIS_TOO_LARGE")
            unit = Unit.model_validate(frame["unit"])
            if unit.id in seen or unit.source not in request["sources"] or not start <= unit.createdAt < end:
                raise ValueError("invalid member")
            seen.add(unit.id)
            rows.append(unit)
            if len(rows) % 100 == 0:
                await asyncio.sleep(0)  # let a cancellation or an expired deadline interrupt large exports
        if (
            not receipt
            or receipt.dataAsOf > datetime.now(UTC) + timedelta(seconds=5)
            or receipt.counts != counts(rows)
        ):
            raise ValueError("invalid receipt")
        return rows, receipt
    except (ValueError, OverflowError, RecursionError) as exc:
        raise AgentError("INVALID_EVIDENCE") from exc


async def _demo(request: dict):
    end = datetime.fromisoformat(request["end"]).replace(tzinfo=SHANGHAI)
    start = datetime.fromisoformat(request["start"]).replace(tzinfo=SHANGHAI)
    examples = (
        ("DANMAKU", "字幕有点小", 15000, 2, False),
        ("DANMAKU", "这一段讲得太快", 15400, 1, False),
        ("DANMAKU", "这段例子很清楚", None, None, False),
        ("DANMAKU", "哈哈哈", 27000, 0, False),
        ("COMMENT", "手机上字幕太小，建议放大一点", None, 24, False),
        ("COMMENT", "例子很实用，可以分享源码吗？", None, 16, False),
        ("COMMENT", "希望下一期讲慢一点", None, 12, False),
        ("COMMENT", "谢谢大家的建议！", None, 3, True),
    )
    rows = []
    for index, (source, text, position, likes, author) in enumerate(examples):
        if source not in request["sources"]:
            continue
        key = str(index % 4 + 1)
        unit = Unit(
            id=source[0] + ":" + key,
            source=source,
            text=text,
            originalId=key,
            author=author,
            userId="99" if author else key,
            playbackMs=position,
            likeCount=likes,
            replyContext="",
            createdAt=(start + (end - start) * (index + 1) / 9).astimezone(UTC),
        )
        rows.append(unit)
        yield compact({"unit": unit.model_dump(mode="json")}) + b"\n"
    yield compact(
        {"receipt": {"counts": counts(rows).model_dump(), "dataAsOf": datetime.now(UTC).isoformat()}}
    )


async def export(bridge, principal: Principal, request: dict) -> tuple[list[Unit], Receipt]:
    await bridge.require(principal, str(request["videoId"]))
    if bridge.base_url is None:
        return await verify(_demo(request), request)
    try:
        async with (
            asyncio.timeout(90),
            bridge.client.stream(
                "POST",
                bridge.base_url.rstrip("/") + "/feedback-snapshot",
                json=request,
                follow_redirects=False,
                headers={"Authorization": "Bearer " + principal.token, "Accept": "application/x-ndjson"},
                timeout=90,
            ) as response,
        ):
            if response.status_code == 401:
                raise AgentError("WAITING_AUTH")
            if response.status_code == 403:
                raise AgentError("FORBIDDEN", 403)
            if response.status_code == 422:
                data = await anext(response.aiter_bytes(4096), b"")
                try:
                    code = json.loads(data)["code"]
                except (TypeError, KeyError, ValueError):
                    code = None
                if code in (
                    "FULL_ANALYSIS_TOO_LARGE",
                    "FEEDBACK_UNIT_TOO_LARGE",
                    "COMMENT_CONTEXT_TOO_DEEP",
                    "INVALID_COMMENT_CONTEXT",
                ):
                    raise AgentError(code)
                raise AgentError("INVALID_EVIDENCE")
            mime = response.headers.get("Content-Type", "").partition(";")[0].lower()
            if response.status_code != 200 or mime != "application/x-ndjson":
                raise AgentError("BUSINESS_UNAVAILABLE", 503)
            return await verify(response.aiter_bytes(65536), request)
    except (TimeoutError, httpx.TimeoutException) as exc:
        raise AgentError("BUSINESS_TIMEOUT", 503) from exc
    except httpx.HTTPError as exc:
        raise AgentError("BUSINESS_UNAVAILABLE", 503) from exc
