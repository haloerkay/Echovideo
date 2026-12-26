"""Optional provider-backed selection. Only the kept IDs can be cited by a model."""

import asyncio
import json
import math
import os
import re
from dataclasses import dataclass, field

import httpx

from ..contracts import AgentError
from .index import IndexUnavailable, configured_index, cosine, encode, reference, validate, version
from .materials import DIRECT_BYTES, Materials, normalized
from .snapshot import Unit, _unique, compact
from .stores import persist

SCREEN_LIMIT = 100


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
        result = json.loads(raw, object_pairs_hook=_unique)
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
        return [validate(row.get("embedding"), self.dimensions) for row in rows]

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


def screen(materials: Materials, limit=SCREEN_LIMIT) -> list[Unit]:
    groups = materials.members
    entries = [group[0] for key, group in groups.items() if key not in materials.parent]
    if len(entries) <= limit:
        return entries
    comments = [u for u in entries if u.source == "COMMENT"]
    bullets = [u for u in entries if u.source == "DANMAKU"]
    liked = sorted(comments, key=lambda u: -(u.likeCount or 0))[: limit * 4 // 10]
    repeated = sorted(bullets, key=lambda u: -len(groups[u.id]))[: limit * 3 // 10]
    long = sorted((u for u in comments if not u.likeCount), key=lambda u: -len(u.text))[: limit * 2 // 10]
    recent = sorted(entries, key=lambda u: u.createdAt, reverse=True)
    return list({u.id: u for u in liked + repeated + long + recent}.values())[:limit]


def transform(vectors):
    """Task-local FeedbackVectorTransform. Never mutate provider or index vectors."""
    count = len(vectors)
    if count < 20:
        return vectors, "TOO_FEW_EXPRESSIONS"
    means = [math.fsum(column) / count for column in zip(*vectors, strict=True)]
    if not means or not all(map(math.isfinite, means)):
        raise ValueError("Invalid embeddings")
    norms = [math.dist(v, means) for v in vectors]
    if math.hypot(*norms) / math.sqrt(count) < 0.01:
        return vectors, "LOW_VARIANCE"
    usable = sum(n >= 0.001 for n in norms)
    if usable < 2:
        return vectors, "TOO_FEW_RESIDUALS"
    if count - usable > count * 0.20:
        return vectors, "TOO_MANY_NEAR_MEAN"
    centered = [
        [(x - mean) / norm for x, mean in zip(row, means, strict=True)] if norm >= 0.001 else None
        for row, norm in zip(vectors, norms, strict=True)
    ]
    return centered, "NONE"


_STOP = frozenset(
    "报告 观众 评论 弹幕 留言 专门 大家 帮我 给我 结合 画面 视频 原片 片子 反馈 整理 梳理 总结 "
    "分析 看看 一下 这个 那个 这里 那里 什么 怎么 如何 哪些 多少 有没有 是不是 不要 不用 专题 专项 "
    "重点 聚焦 围绕 针对 关心 想知道 只想看 部分 地方".split()
)


def focus_recall(materials, focus, covered):
    """Local recall across the eligible snapshot, including unscreened groups."""
    phrase = normalized(focus).casefold()
    terms = set()
    for token in re.split(r"[\s,，、;；:：/|+·和与及或的了在对于]+", phrase):
        if len(token) < 2 or token in _STOP:
            continue
        terms.update(re.findall(r"[a-z0-9][a-z0-9.+_-]{1,24}", token))
        for run in re.findall(r"[\u3400-\u9fff]{2,}", token):
            terms.add(run)
            terms.update(run[i : i + 2] for i in range(len(run) - 1))
    terms.difference_update(_STOP)
    hits = []
    if not terms:
        return hits
    for key, group in materials.members.items():
        if key in covered:
            continue
        unit = group[0]
        context = [p["text"] for p in unit.ancestors if not p.get("parentUnavailable")]
        text = normalized("\n".join([unit.text, *context])).casefold()
        matches = sum(term in text for term in terms)
        if matches:
            hits.append((-matches, phrase not in text, unit.likeCount is None, -(unit.likeCount or 0), key))
    return [materials.members[item[-1]][0] for item in sorted(hits)[:14]]


def buckets(vectors, units=None, *, threshold=0.90):
    """Greedy cosine assignment to at most five actual, cited expressions."""
    groups = []
    for i, vector in enumerate(vectors):
        if vector is None:
            continue
        best = None
        score = threshold
        for group in groups:
            if units is not None and not compatible(units[i], units[group[0]]):
                continue
            similarity = sum(a * b for a, b in zip(vector, vectors[group[0]]))
            if similarity >= score:
                best, score = group, similarity
        if best is not None:
            best.append(i)
        elif len(groups) < 5:
            groups.append([i])
    return groups


def compatible(a, b):
    if a.source != b.source or a.author != b.author:
        return False
    if a.source == "COMMENT":
        return a.replyContext == b.replyContext
    return a.playbackMs is not None and b.playbackMs is not None and abs(a.playbackMs - b.playbackMs) <= 15000


async def neighbors(index, provider, principal, video, units, vectors, checkpoint, stats, *, centered=None):
    """Scoped star clusters. The index orders candidates but cannot create members."""
    revision = version(provider)
    refs = [reference(principal, video, u, revision) for u in units]
    positions = {ref["id"]: i for i, ref in enumerate(refs)}
    pool = list(zip(refs, vectors, strict=True))
    used, groups = set(), []
    for i, (seed, vector) in enumerate(pool):
        if i in used or centered is not None and centered[i] is None:
            continue
        await checkpoint(False)
        stats["neighbor_calls"] += 1
        hits = await index.search(seed, vector, pool)
        # Even a well-formed Strong search can return only superseded versions.
        # Empty intersection is not evidence that this seed has no peers.
        if hits and not any(hit["id"] in positions for hit in hits):
            stats["neighbor_outside_snapshot"] += len(hits)
            raise ValueError("no neighbor belongs to this snapshot")
        group = [i]
        used.add(i)
        for hit in hits:
            candidate = positions.get(hit["id"])
            if candidate is None:
                stats["neighbor_outside_snapshot"] += 1
                continue
            if (
                candidate not in used
                and hit["distance"] >= 0.90
                and compatible(units[i], units[candidate])
                and cosine(vector, vectors[candidate]) >= 0.90
                and (
                    centered is None
                    or centered[candidate] is not None
                    and cosine(centered[i], centered[candidate]) >= 0.30
                )
            ):
                used.add(candidate)
                group.append(candidate)
        groups.append(group)
        if len(groups) == 5:
            break
    return groups


def _bounded_items(selected, materials, *, budget=DIRECT_BYTES):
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
        if size + cost <= budget:
            items.append(item)
            size += cost
    return size, items


def direct_focus(materials, focus):
    """A specific low-ranked reply can still matter after direct root selection."""
    if not focus or not materials.parent:
        return []
    roots = materials.members.keys() - materials.parent.keys()
    extra = focus_recall(materials, focus, roots)
    return _bounded_items(extra, materials, budget=4096 + 8192)[1]


_FAILURES = (ValueError, httpx.HTTPError, OverflowError, RecursionError, TimeoutError)


async def select(svc, principal, job: dict, materials: Materials) -> tuple[int, list[dict]]:
    """Reserve before network I/O. A lost response is never automatically retried."""
    if "selected" in job:
        units = [materials.members[key][0] for key in job["selected"]]
        return _bounded_items(units, materials)
    if job.get("degraded_reason"):
        return 0, []
    if job.get("vector_reserved"):
        raise AgentError("OPERATION_RESULT_UNKNOWN")
    try:
        embedding = Provider.configured("EMBEDDING")
        reranker = Provider.configured("RERANK")
        index = configured_index(svc, principal.owner)
        max_calls = int(os.getenv("ECHO_FEEDBACK_MAX_EMBEDDING_CALLS", "125"))
        screen_limit = int(os.getenv("ECHO_FEEDBACK_SCREEN_LIMIT", "100"))
        if not 1 <= max_calls <= 125 or not 1 <= screen_limit <= 2000:
            raise ValueError("invalid embedding budget")
    except (ValueError, httpx.InvalidURL):
        job["degraded_reason"] = "VECTOR_CONFIGURATION_INVALID"
        return 0, []
    if not embedding:
        job["degraded_reason"] = "DIRECT_BUDGET_EXCEEDED"
        return 0, []
    await svc.bridge.require(principal, str(job["request"]["videoId"]))
    # Bound Python float storage too. A list entry plus float costs more than Java float[].
    units = screen(
        materials, min(screen_limit, max_calls * 16, (32 * 1024 * 1024) // (32 * embedding.dimensions))
    )
    texts = [normalized(u.text)[:300] for u in units]
    stats = {
        "revision": embedding.revision,
        "model": embedding.model,
        "dimensions": embedding.dimensions,
        "groups": len(materials.members),
        "embedding_call_limit": max_calls,
        "screened": len(units),
        "embedding_calls": 0,
        "rerank_calls": 0,
        "rerank_degraded": False,
        "forced_refresh": bool(job.get("force_refresh")),
        "neighbor_degraded": False,
        "neighbor_calls": 0,
        "neighbor_outside_snapshot": 0,
    }
    job.update(vector_reserved=True, selection=stats)
    await persist(svc.store, principal.owner, job)

    async def checkpoint(charge):
        await svc.bridge.require(principal, str(job["request"]["videoId"]))
        if charge:
            if stats["embedding_calls"] >= max_calls:
                raise ValueError("embedding budget exhausted")
            stats["embedding_calls"] += 1
        await persist(svc.store, principal.owner, job)

    try:
        async with asyncio.timeout(30):
            vectors = await encode(
                svc,
                embedding,
                index,
                principal,
                job["request"]["videoId"],
                units,
                stats,
                checkpoint,
                force=stats["forced_refresh"],
            )
    except _FAILURES as exc:
        job["degraded_reason"] = (
            "VECTOR_INDEX_UNAVAILABLE" if isinstance(exc, IndexUnavailable) else "EMBEDDING_UNAVAILABLE"
        )
        await persist(svc.store, principal.owner, job)
        return 0, []
    transformed, fallback = transform(vectors)
    centered = fallback == "NONE"
    stats.update(
        vector_metric="TASK_CENTERED_COSINE" if centered else "RAW_COSINE",
        vector_fallback=fallback,
        excluded_near_mean=sum(row is None for row in transformed),
    )
    groups = None
    if index is not None and os.getenv("ECHO_FEEDBACK_NEIGHBORS") == "1":
        try:
            async with asyncio.timeout(5):
                groups = await neighbors(
                    index,
                    embedding,
                    principal,
                    job["request"]["videoId"],
                    units,
                    vectors,
                    checkpoint,
                    stats,
                    centered=transformed if centered else None,
                )
        except _FAILURES:
            stats["neighbor_degraded"] = True
    if groups is None:
        groups = buckets(
            transformed, units if stats["neighbor_degraded"] else None, threshold=0.30 if centered else 0.90
        )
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
                    await checkpoint(False)
                    order = await reranker.rerank(svc.client, texts[center], [texts[i] for i in candidates])
                    candidates = [candidates[i] for i in order]
            except _FAILURES:
                stats["rerank_degraded"] = True
        return list(dict.fromkeys([center, *high, *candidates]))[:5]

    await svc.bridge.require(principal, str(job["request"]["videoId"]))
    await persist(svc.store, principal.owner, job)
    pending = [asyncio.create_task(choose(group)) for group in groups]
    try:
        indices = await asyncio.gather(*pending)
    finally:
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
    await svc.bridge.require(principal, str(job["request"]["videoId"]))
    selected = [units[i] for group in indices for i in group]
    singles = [units[group[0]] for group in groups if len(group) == 1]
    unique = {u.id: u for u in selected}
    if job.get("analysis") == "review":
        for u in sorted(
            (
                row
                for row in units
                if row.source == "COMMENT" and len(row.text) >= 80 and row.id not in unique
            ),
            key=lambda row: -len(row.text),
        )[:5]:
            unique[u.id] = u
            singles.append(u)
    recalled = focus_recall(materials, job.get("focus", ""), unique)
    singles.extend(recalled)
    size, payload = _bounded_items([*unique.values(), *recalled], materials)
    job["selected"] = [item["id"] for item in payload]
    seen = set(job["selected"])
    job["independent"] = [u.id for u in singles if u.id in seen]
    stats["focus_recalled"] = sum(u.id in seen for u in recalled)
    stats["representatives"] = len(payload)
    await persist(svc.store, principal.owner, job)
    return size, payload
