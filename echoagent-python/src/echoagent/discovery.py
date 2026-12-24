"""Bounded model discovery, separate from admission and token accounting."""

import asyncio
import json
import re
import time
from urllib.parse import urlsplit

import httpx


def limit(value):
    return value if type(value) is int and 0 < value < 2**63 else None


def parse(raw, host):
    rows = json.loads(raw)["data"]
    if not isinstance(rows, list) or len(rows) > 256:
        raise ValueError
    provider = "deepseek" if host.endswith(".deepseek.com") else "compatible"
    now = time.time_ns() // 1_000_000
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        ident = row.get("id")
        if (
            not isinstance(ident, str)
            or not re.fullmatch("[a-zA-Z0-9_.:/-]{1,100}", ident)
            or ident in result
        ):
            continue
        name = row.get("name")
        name = name.strip() if isinstance(name, str) else None
        if not name or len(name) > 160 or not name.isprintable():
            name = None
        result[ident] = dict(
            provider=provider,
            model=ident,
            name=name,
            fetchedAtEpochMs=now,
            contextWindow=limit(row.get("context_window")),
            maxOutputTokens=limit(row.get("max_output_tokens")),
        )
    return list(result.values())


class Discovery:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.entries = []
        self.source = None
        self.until = 0

    async def list(self, registry):
        if not registry.settings.model_discovery:
            return []
        async with self.lock:
            registry.reload()
            if not registry.default:
                return []
            choice, model = registry.current[registry.default]
            if self.source == choice and time.monotonic() < self.until:
                return self.entries
            url = model.url.removesuffix("/chat/completions") + "/models"
            try:
                async with (
                    asyncio.timeout(3),
                    registry.client.stream(
                        "GET", url, headers={"Authorization": "Bearer " + model.key}
                    ) as response,
                ):
                    if response.status_code != 200:
                        raise ValueError
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(raw) + len(chunk) > 131072:
                            raise ValueError
                        raw.extend(chunk)
                    rows = parse(raw, urlsplit(url).hostname)
                seconds = 600
            except (TimeoutError, ValueError, KeyError, TypeError, RecursionError, httpx.HTTPError):
                rows, seconds = [], 30
            self.source, self.entries, self.until = choice, rows, time.monotonic() + seconds
            return rows
