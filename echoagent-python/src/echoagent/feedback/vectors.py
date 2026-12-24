"""Optional provider-backed selection. Only the kept IDs can be cited by a model."""

import asyncio
import json
import math
import os
import re
from dataclasses import dataclass, field

import httpx

from .materials import DIRECT_BYTES, Materials
from .snapshot import Unit, compact
from .stores import persist

SCREEN_LIMIT = 100
BATCH = 20


@dataclass(frozen=True)
class Provider:
    url: str
    model: str
    token: str = field(repr=False)
    revision: str = ""
    dimensions: int = 0

    @classmethod
    def configured(cls, kind: str):
        prefix = "ECHO_FEEDBACK_" + kind + "_"
        url, model, token = (os.getenv(prefix + k, "") for k in ("URL", "MODEL", "API_KEY"))
        if not url:
            return None
        endpoint = httpx.URL(url)
        if (
            not endpoint.host
            or endpoint.userinfo
            or endpoint.query
            or endpoint.fragment
            or not (
                endpoint.scheme == "https"
                or endpoint.scheme == "http"
                and endpoint.host in ("localhost", "127.0.0.1")
            )
            or not endpoint.path.endswith("/embeddings" if kind == "EMBEDDING" else "/rerank")
            or not re.fullmatch(r"[A-Za-z0-9_./:-]{1,120}", model)
            or not re.fullmatch(r"[!-~]{1,8192}", token)
        ):
            raise ValueError("invalid feedback provider configuration")
        if kind == "RERANK":
            return cls(url, model, token)
        revision = os.getenv(prefix + "REVISION", "")
        dimensions = int(os.getenv(prefix + "DIMENSIONS", "0"))
        if not 1 <= dimensions <= 4096 or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", revision):
            raise ValueError("invalid embedding revision or dimensions")
        return cls(url, model, token, revision, dimensions)

    async def post(self, client: httpx.AsyncClient, body: dict) -> dict:
        payload = compact({"model": self.model, **body})
        if len(payload) > (65536 if self.dimensions else 32768):
            raise ValueError("request exceeds budget")
        raw = bytearray()
        async with client.stream(
            "POST",
            self.url,
            content=payload,
            follow_redirects=False,
            timeout=5,
            headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"},
        ) as resp:
            resp.raise_for_status()
            async for part in resp.aiter_bytes(65536):
                raw.extend(part)
                if len(raw) > (4194304 if self.dimensions else 65536):
                    raise ValueError("response exceeds budget")
        result = json.loads(raw)
        if (
            not isinstance(result, dict)
            or result.get("model", self.model if not self.dimensions else None) != self.model
        ):
            raise ValueError("response model mismatch")
        return result

    async def embed(self, client, texts):
        response = await self.post(
            client, {"input": texts, "dimensions": self.dimensions, "encoding_format": "float"}
        )
        rows = _ordered(response.get("data"), len(texts))
        vectors = []
        for row in rows:
            vector = row.get("embedding")
            if (
                not isinstance(vector, list)
                or len(vector) != self.dimensions
                or not all(map(_finite, vector))
            ):
                raise ValueError("invalid embedding")
            norm = math.hypot(*vector)
            if norm == 0 or not math.isfinite(norm):
                raise ValueError("invalid vector length")
            vectors.append([v / norm for v in vector])
        return vectors

    async def rerank(self, client, center, documents):
        response = await self.post(
            client,
            {"query": center, "documents": documents, "return_documents": False, "top_n": len(documents)},
        )
        rows = _ordered(response.get("results"), len(documents))
        if not all(_finite(row.get("relevance_score")) for row in rows):
            raise ValueError("invalid relevance score")
        return sorted(range(len(rows)), key=lambda i: -rows[i]["relevance_score"])


def _finite(x):
    return type(x) in (float, int) and math.isfinite(x)


def _ordered(rows, size):
    if not isinstance(rows, list) or len(rows) != size:
        raise ValueError("missing provider results")
    result = [None] * size
    for row in rows:
        i = row.get("index") if isinstance(row, dict) else None
        if type(i) is not int or not 0 <= i < size or result[i] is not None:
            raise ValueError("invalid provider result index")
        result[i] = row
    return result


def screen(materials: Materials) -> list[Unit]:
    groups = materials.members
    entries = [group[0] for group in groups.values()]
    if len(entries) <= SCREEN_LIMIT:
        return entries
    comments = [u for u in entries if u.source == "COMMENT"]
    bullets = [u for u in entries if u.source == "DANMAKU"]
    liked = sorted(comments, key=lambda u: -(u.likeCount or 0))[:40]
    repeated = sorted(bullets, key=lambda u: -len(groups[u.id]))[:30]
    long = sorted((u for u in comments if not u.likeCount), key=lambda u: -len(u.text))[:20]
    recent = sorted(entries, key=lambda u: u.createdAt, reverse=True)
    return list({u.id: u for u in liked + repeated + long + recent}.values())[:SCREEN_LIMIT]


def buckets(vectors):
    """Greedy cosine assignment to at most five actual, cited expressions."""
    groups = []
    for i, vector in enumerate(vectors):
        best = None
        score = 0.90
        for group in groups:
            similarity = sum(a * b for a, b in zip(vector, vectors[group[0]]))
            if similarity >= score:
                best, score = group, similarity
        if best is not None:
            best.append(i)
        elif len(groups) < 5:
            groups.append([i])
    return groups


def _bounded_items(selected, materials):
    size, items = 4096, []
    for unit in selected:
        item = {
            "id": unit.id,
            "text": unit.text[:300],
            "source": unit.source,
            "playbackMs": unit.playbackMs,
            "excerpt": len(unit.text) > 300,
            "count": len(materials.members[unit.id]),
        }
        cost = len(compact(item)) + 48
        if size + cost <= DIRECT_BYTES:
            items.append(item)
            size += cost
    return size, items


_FAILURES = (ValueError, httpx.HTTPError, OverflowError, RecursionError, TimeoutError)


async def select(svc, principal, job: dict, materials: Materials) -> tuple[int, list[dict]]:
    """Reserve before network I/O. A lost response is never automatically retried."""
    if "selected" in job:
        units = [materials.members[key][0] for key in job["selected"]]
        return _bounded_items(units, materials)
    if job.get("vector_reserved"):
        job["degraded_reason"] = "VECTOR_RESULT_UNKNOWN"
        return 0, []
    try:
        embedding = Provider.configured("EMBEDDING")
        reranker = Provider.configured("RERANK")
    except (ValueError, httpx.InvalidURL):
        job["degraded_reason"] = "VECTOR_CONFIGURATION_INVALID"
        return 0, []
    if not embedding:
        job["degraded_reason"] = "DIRECT_BUDGET_EXCEEDED"
        return 0, []
    await svc.bridge.require(principal, str(job["request"]["videoId"]))
    units = screen(materials)
    texts = [u.text[:300] for u in units]
    stats = {
        "revision": embedding.revision,
        "model": embedding.model,
        "dimensions": embedding.dimensions,
        "screened": len(units),
        "embedding_calls": 0,
        "rerank_calls": 0,
        "rerank_degraded": False,
    }
    job.update(vector_reserved=True, selection=stats)
    await persist(svc.store, principal.owner, job)
    vectors = []
    try:
        async with asyncio.timeout(30):
            for i in range(0, len(texts), BATCH):
                stats["embedding_calls"] += 1
                vectors.extend(await embedding.embed(svc.client, texts[i : i + BATCH]))
    except _FAILURES:
        job["degraded_reason"] = "EMBEDDING_UNAVAILABLE"
        return 0, []
    groups = buckets(vectors)
    stats["buckets"] = len(groups)
    limit = asyncio.Semaphore(2)
    deadline = asyncio.get_running_loop().time() + 5

    async def choose(group):
        center, candidates = group[0], group[1:21]
        high = sorted((i for i in candidates if units[i].likeCount), key=lambda i: -units[i].likeCount)[:2]
        if reranker and len(candidates) >= 2:
            try:
                async with asyncio.timeout_at(deadline), limit:
                    stats["rerank_calls"] += 1
                    order = await reranker.rerank(svc.client, texts[center], [texts[i] for i in candidates])
                    candidates = [candidates[i] for i in order]
            except _FAILURES:
                stats["rerank_degraded"] = True
        return list(dict.fromkeys([center, *high, *candidates]))[:5]

    await svc.bridge.require(principal, str(job["request"]["videoId"]))
    await persist(svc.store, principal.owner, job)
    indices = await asyncio.gather(*(choose(group) for group in groups))
    size, payload = _bounded_items([units[i] for group in indices for i in group], materials)
    job["selected"] = [item["id"] for item in payload]
    stats["representatives"] = len(payload)
    await persist(svc.store, principal.owner, job)
    return size, payload
