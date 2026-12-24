"""Opt-in consumer of the site's fenced vector-work queue."""

import asyncio
import json
import logging
import os
import re
from datetime import datetime, timedelta

import httpx
from pydantic import Field

from ..business import valid_id
from ..contracts import AgentError, Principal
from .index import configured_index, encode, retire
from .materials import exclusion
from .snapshot import SHANGHAI, Long, Wire, _unique, verify
from .vectors import Provider

log = logging.getLogger(__name__)


class Lease(Wire):
    token: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,128}$")
    tenantId: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    ownerId: str | None
    videoId: Long = Field(gt=0)
    generation: Long = Field(gt=0)


class Warmer:
    def __init__(self, svc):
        self.svc = svc
        self.provider = Provider.configured("EMBEDDING")
        self.token = os.getenv("ECHO_FEEDBACK_WARM_TOKEN", "")
        self.interval = int(os.getenv("ECHO_FEEDBACK_WARM_POLL_MS", "5000"))
        self.deadline = int(os.getenv("ECHO_FEEDBACK_WARM_TIMEOUT", "600"))
        self.max_calls = int(os.getenv("ECHO_FEEDBACK_WARM_MAX_CALLS", "1500"))
        site = httpx.URL(svc.bridge.base_url or "")
        if (
            not self.provider
            or not configured_index(svc, "_")
            or not (
                site.scheme == "https" or site.scheme == "http" and site.host in ("localhost", "127.0.0.1")
            )
            or not re.fullmatch("[!-~]{32,256}", self.token)
            or not 1000 <= self.interval <= 60000
            or not 30 <= self.deadline <= 600
            or not 1 <= self.max_calls <= 1500
        ):
            raise ValueError("invalid warm worker configuration")
        self.url = svc.bridge.base_url + "/vector-work/"

    def request(self, endpoint, body, timeout=5):
        return self.svc.client.stream(
            "POST",
            self.url + endpoint,
            json=body,
            follow_redirects=False,
            timeout=timeout,
            headers={"X-Vector-Work-Token": self.token},
        )

    async def claim(self):
        async with asyncio.timeout(5), self.request("claim", {}) as response:
            if response.status_code == 204:
                return None
            if response.status_code != 200:
                raise ValueError("claim rejected")
            raw = bytearray()
            async for chunk in response.aiter_bytes(8192):
                raw.extend(chunk)
                if len(raw) > 8192:
                    raise ValueError("oversize lease")
            lease = Lease.model_validate(json.loads(raw, object_pairs_hook=_unique))
            if lease.ownerId is not None and not valid_id(lease.ownerId):
                raise ValueError("invalid owner")
            return lease

    async def process(self, lease):
        if lease.ownerId is None:
            return {}
        async with self.request("snapshot", lease.model_dump(), 60) as response:
            if (
                response.status_code != 200
                or response.headers.get("content-type", "").split(";")[0].lower() != "application/x-ndjson"
            ):
                raise ValueError("warm snapshot rejected")
            request = {
                "videoId": lease.videoId,
                "sources": ["COMMENT", "DANMAKU"],
                "start": "1970-01-01T00:00:00",
                "end": (datetime.now(SHANGHAI).replace(tzinfo=None) + timedelta(seconds=5)).isoformat(),
            }
            rows, _ = await verify(response.aiter_bytes(65536), request)
        principal = Principal(lease.tenantId, lease.ownerId, "")
        index = configured_index(self.svc, principal.owner)
        if index is None:
            raise ValueError("warm store unavailable")
        stats = {"embedding_calls": 0}

        async def reserve(charge):
            if charge:
                if stats["embedding_calls"] >= self.max_calls:
                    raise AgentError("EMBEDDING_CALL_BUDGET_EXCEEDED")
                stats["embedding_calls"] += 1

        eligible = [u for u in rows if not u.reply and not u.replyContext and not exclusion(u)]
        # Avoid retaining the entire snapshot's vectors at once.
        totals = {}
        for offset in range(0, len(eligible), 16):
            await encode(
                self.svc,
                self.provider,
                index,
                principal,
                lease.videoId,
                eligible[offset : offset + 16],
                stats,
                reserve,
                warm=True,
            )
            for key, value in stats.items():
                if key.startswith("vector_"):
                    totals[key] = totals.get(key, 0) + value
        if os.getenv("ECHO_FEEDBACK_VECTOR_PRUNE") == "1":
            totals["vector_retired"] = await retire(
                self.svc, principal, lease.videoId, self.provider, index, rows
            )
        return {**stats, **totals}

    async def poll(self):
        lease = await self.claim()
        if lease is None:
            return None
        success = False
        try:
            async with asyncio.timeout(self.deadline):
                stats = await self.process(lease)
            success = True
            return stats
        finally:
            # Never acknowledge more than the generation the site gave this lease.
            try:
                async with (
                    asyncio.timeout(5),
                    self.request("complete", {"lease": lease.model_dump(), "success": success}) as reply,
                ):
                    if reply.status_code != 200:
                        raise ValueError("completion rejected")
            except (ValueError, TimeoutError, httpx.HTTPError):
                if success:
                    raise
                log.warning("Feedback warm completion unconfirmed")

    async def run(self):
        while True:
            try:
                await self.poll()
            except Exception as exc:
                log.warning("Feedback warm failed [%s]", type(exc).__name__)
            await asyncio.sleep(self.interval / 1000)


def start_warmer(svc):
    if os.getenv("ECHO_FEEDBACK_WARM_ENABLED") != "1":
        return None
    worker = Warmer(svc)
    return svc.spawn(worker.run())
