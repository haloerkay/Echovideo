"""Authenticated access to the website's Java bridge and isolated demo fixtures."""

import asyncio
import json
import re
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Request

from .contracts import AgentError, Principal

router = APIRouter()
SHANGHAI = ZoneInfo("Asia/Shanghai")
MAX_LONG = 2**63 - 1
_DEMO_OWNERS = {
    "demo": ("creator", {"1001", "1002"}),
    "other": ("other", {"2001"}),
    "demo-alice": ("alice", {"1001"}),
    "demo-bob": ("bob", {"1002"}),
}
_DEMO_VIDEOS = {
    "1001": ("小鸭日常 · 演示视频", 75000),
    "1002": ("小鸭日常 · 第二集", 31000),
    "2001": ("晨间小记", 31000),
}


def demo_video(p, vid):
    # Match Java's two single-video accounts. The extended Python fixtures
    # exercise longer overlapping ranges and title disambiguation independently.
    if p.user in {"alice", "bob"}:
        return "小鸭日常 · 演示视频", 31000
    return _DEMO_VIDEOS[vid]


def java_length(text: str) -> int:
    return len(text.encode("utf-16-le", errors="surrogatepass")) // 2


def valid_id(value: object) -> bool:
    return (
        isinstance(value, str)
        and re.fullmatch(r"[1-9][0-9]{0,18}", value) is not None
        and int(value) <= MAX_LONG
    )


def count(value: object) -> int:
    # JsonConfig serializes Java long as a decimal string in the full website.
    if isinstance(value, str) and re.fullmatch(r"0|[1-9][0-9]{0,18}", value):
        value = int(value)
    if type(value) is not int or not 0 <= value <= MAX_LONG:
        raise AgentError("INVALID_EVIDENCE")
    return value


def instant(value: object) -> str:
    if isinstance(value, str):
        try:
            if datetime.fromisoformat(value).tzinfo is not None:
                return value
        except ValueError:
            pass
    raise AgentError("INVALID_EVIDENCE")


def _unique(pairs: list[tuple]) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate field")
    return obj


def _raise_status(status: int, path: str, obj: dict) -> None:
    code = obj.get("code")
    if (
        path == "/creator-publications"
        and status in (400, 409, 422)
        and code in ("INVALID_DRAFT", "DRAFT_CONFLICT")
    ):
        raise AgentError(code, 409 if code == "DRAFT_CONFLICT" else 400)
    if status == 409 and path in (
        "/content-identity",
        "/video-source",
        "/video-content-media",
        "/video-content-frame",
    ):
        raise AgentError("VIDEO_VERSION_CHANGED", 409)
    if status == 422 and code in (
        "FULL_ANALYSIS_TOO_LARGE",
        "COMMENT_CONTEXT_TOO_DEEP",
        "INVALID_COMMENT_CONTEXT",
        "FEEDBACK_UNIT_TOO_LARGE",
    ):
        raise AgentError(code)
    if status != 200:
        raise AgentError("BUSINESS_UNAVAILABLE", 503)


class Business:
    def __init__(self, base_url: str | None, client: httpx.AsyncClient):
        self.client = client
        self.base_url = None
        if base_url is not None:
            url = httpx.URL(base_url)
            if (
                url.scheme not in ("http", "https")
                or not url.host
                or url.userinfo
                or url.query
                or url.fragment
            ):
                raise ValueError("Expected a Java bridge URL without credentials or query")
            base = base_url.rstrip("/")
            self.base_url = base if base.endswith("/internal/agent") else base + "/internal/agent"

    async def demo_metric(self, day: str) -> int:
        """Identical daily values exercise the evidence/date binding, not a real website."""
        if self.base_url is not None:
            raise AgentError("BUSINESS_UNAVAILABLE", 503)
        return 128

    async def request(
        self,
        p: Principal,
        path: str,
        *,
        params: dict | None = None,
        body: dict | None = None,
        max_bytes: int = 65536,
        timeout: float = 10,
    ) -> dict:
        if self.base_url is None:
            raise AgentError("BUSINESS_UNAVAILABLE", 503)
        try:
            async with (
                asyncio.timeout(timeout),
                self.client.stream(
                    "POST" if body is not None else "GET",
                    self.base_url + path,
                    headers={"Authorization": "Bearer " + p.token},
                    params=params,
                    json=body,
                    timeout=timeout,
                    follow_redirects=False,
                ) as response,
            ):
                if response.status_code == 401:
                    raise AgentError("UNAUTHORIZED", 401)
                if response.status_code == 403:
                    raise AgentError("FORBIDDEN", 403)
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(data) + len(chunk) > max_bytes:
                        raise AgentError("BUSINESS_UNAVAILABLE", 503)
                    data.extend(chunk)
                obj = json.loads(data, object_pairs_hook=_unique)
                if not isinstance(obj, dict):
                    raise AgentError("BUSINESS_UNAVAILABLE", 503)
                _raise_status(response.status_code, path, obj)
                return obj
        except (httpx.TimeoutException, TimeoutError):
            raise AgentError("BUSINESS_TIMEOUT", 503) from None
        except (httpx.HTTPError, ValueError, RecursionError):
            raise AgentError("BUSINESS_UNAVAILABLE", 503) from None

    async def principal(self, token: str) -> Principal:
        if not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,8192}", token):
            raise AgentError("UNAUTHORIZED", 401)
        if self.base_url is None:
            if token not in _DEMO_OWNERS:
                raise AgentError("UNAUTHORIZED", 401)
            return Principal("demo", _DEMO_OWNERS[token][0], token)
        raw = await self.request(Principal("", "", token), "/principal")
        tenant, user = raw.get("tenantId"), raw.get("userId")
        if (
            not isinstance(tenant, str)
            or not re.fullmatch(r"[\w-]{1,64}", tenant, re.ASCII)
            or not valid_id(user)
        ):
            raise AgentError("BUSINESS_UNAVAILABLE", 503)
        return Principal(tenant, user, token)

    @staticmethod
    def _demo_videos(p: Principal) -> set[str]:
        entry = _DEMO_OWNERS.get(p.token)
        if not entry or p.tenant != "demo" or p.user != entry[0]:
            raise AgentError("UNAUTHORIZED", 401)
        return entry[1]

    async def allowed(self, p: Principal, video_id: str, readable: bool = False) -> bool:
        if not valid_id(video_id):
            raise AgentError("INVALID_REQUEST")
        if self.base_url is None:
            return video_id in self._demo_videos(p) or (
                readable and p.token in ("demo", "other") and video_id in ("1001", "2001")
            )
        raw = await self.request(
            p, "/authorize-readable" if readable else "/authorize", body={"videoIds": [int(video_id)]}
        )
        ids = raw.get("videoIds")
        if not isinstance(ids, list) or any(str(value) != video_id for value in ids):
            raise AgentError("BUSINESS_UNAVAILABLE", 503)
        return bool(ids)

    async def require(self, p: Principal, video_id: str, readable: bool = False) -> None:
        if not await self.allowed(p, video_id, readable):
            raise AgentError("FORBIDDEN", 403)

    async def search(
        self,
        p: Principal,
        query: str = "",
        offset: int = 0,
        limit: int = 10,
        before: str | None = None,
        start: date | None = None,
        end: date | None = None,
    ) -> dict:
        if (
            java_length(query) > 120
            or not 0 <= offset <= 1000
            or not 1 <= limit <= 20
            or before is not None
            and (not valid_id(before) or offset or query.strip())
            or (start is None) != (end is None)
            or start is not None
            and start >= end
        ):
            raise AgentError("INVALID_REQUEST")
        params = {"query": query.strip(), "offset": offset, "limit": limit}
        if before:
            params["beforeVideoId"] = before
        if start:
            params.update(startDate=start.isoformat(), endDate=end.isoformat())
        if self.base_url is None:
            day = datetime.now(SHANGHAI).date() - timedelta(days=7)
            published = datetime.combine(day, datetime.min.time(), SHANGHAI)
            ids = self._demo_videos(p)
            matches = [
                {
                    "videoId": vid,
                    "title": demo_video(p, vid)[0],
                    "durationMs": demo_video(p, vid)[1],
                    "publishedAt": published.astimezone(UTC).isoformat().replace("+00:00", "Z"),
                }
                for vid in sorted(ids, key=int, reverse=True)
                if (before is None or (before in ids and int(vid) < int(before)))
                and params["query"] in demo_video(p, vid)[0]
                and (start is None or start <= day < end)
            ]
            rows = matches[offset : offset + limit]
            return {
                "items": rows,
                "nextOffset": min(1000, offset + len(rows)),
                "hasMore": offset + len(rows) < len(matches),
            }
        result = await self.request(p, "/my-videos", params=params)
        rows, more = result.get("items"), result.get("hasMore")
        if (
            not isinstance(rows, list)
            or len(rows) > limit
            or type(more) is not bool
            or count(result.get("nextOffset")) != offset + len(rows)
        ):
            raise AgentError("INVALID_EVIDENCE")
        items = []
        seen = set()
        for row in rows:
            if not isinstance(row, dict):
                raise AgentError("INVALID_EVIDENCE")
            vid, title = row.get("videoId"), row.get("title")
            if (
                not valid_id(vid)
                or vid in seen
                or vid == before
                or not isinstance(title, str)
                or java_length(title) > 300
            ):
                raise AgentError("INVALID_EVIDENCE")
            seen.add(vid)
            items.append(
                {
                    "videoId": vid,
                    "title": title,
                    "durationMs": count(row.get("durationMs")),
                    "publishedAt": instant(row.get("publishedAt")),
                }
            )
        next_offset = offset + len(rows)
        return {
            "items": items,
            "nextOffset": min(1000, next_offset),
            "hasMore": more and offset < next_offset <= 1000,
        }

    async def publish(self, p: Principal, batch: dict) -> None:
        if self.base_url is None:
            await self.require(p, batch["videoId"])
            return  # isolated fixture, never reaches the website
        result = await self.request(p, "/creator-publications", body=batch)
        if result.get("published") is not True:
            raise AgentError("PUBLICATION_UNAVAILABLE", 503)


@router.get("/capabilities")
async def capabilities(request: Request, videoId: str | None = None):
    svc = request.app.state.service
    p = await svc.authenticate(request)
    readable = creator = False
    if videoId is not None:
        try:
            readable = await svc.bridge.allowed(p, videoId, readable=True)
            creator = readable and await svc.bridge.allowed(p, videoId)
        except AgentError as exc:
            if exc.code != "FORBIDDEN":
                raise
            readable = False
    return {"chat": True, "creatorTools": creator, "videoContext": readable}


@router.get("/videos/{video_id}/access")
async def access(request: Request, video_id: str):
    svc = request.app.state.service
    await svc.bridge.require(await svc.authenticate(request), video_id)
    return {"videoId": video_id, "allowed": True}


@router.get("/videos/mine")
async def mine(request: Request, query: str = "", offset: int = 0, limit: int = 10):
    svc = request.app.state.service
    return await svc.bridge.search(await svc.authenticate(request), query, offset, limit)


@router.get("/videos/mine/history")
async def history(request: Request, beforeVideoId: str):
    svc = request.app.state.service
    return await svc.bridge.search(await svc.authenticate(request), before=beforeVideoId)
