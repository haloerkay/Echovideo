"""Version-addressed vector reuse. A cached vector is never a source of evidence."""

import asyncio
import hashlib
import json
import math
import os
import re
import struct
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC
from weakref import WeakValueDictionary

import httpx

from .materials import normalized
from .snapshot import _unique, compact

CACHE = "feedback_vectors"
BATCH = 16
MAX_BYTES = 4 * 1024 * 1024


class IndexUnavailable(ValueError):
    """The vector store failed before or after embedding, not the model itself."""


@contextmanager
def index_operation():
    try:
        yield
    except (ValueError, httpx.HTTPError, OverflowError, RecursionError, TimeoutError) as exc:
        raise IndexUnavailable from exc


def framed(*parts):
    digest = hashlib.sha256()
    for part in parts:
        data = str(part).encode() if part is not None else None
        digest.update(struct.pack(">i", -1 if data is None else len(data)))
        if data:
            digest.update(data)
    return digest.hexdigest()


def validate(vector, dimensions):
    if (
        not isinstance(vector, list)
        or len(vector) != dimensions
        or not all(type(n) in (int, float) and math.isfinite(n) for n in vector)
    ):
        raise ValueError("invalid embedding")
    length = math.hypot(*vector)
    if not length or not math.isfinite(length):
        raise ValueError("invalid embedding magnitude")
    return [n / length for n in vector]


def version(provider):
    # Deliberately distinct from an upstream full-text embedding.
    return framed("normalized-300-v2", provider.url, provider.model, provider.revision, provider.dimensions)


def reference(principal, video, unit, revision):
    scope = framed(principal.tenant, principal.user, video, unit.source, revision)
    content = framed(
        unit.source,
        normalized(unit.text),
        unit.replyContext,
        str(unit.author).lower(),
        unit.playbackMs,
        unit.userId,
        unit.createdAt.astimezone(UTC).isoformat(),
    )
    return {
        "scope_key": scope,
        "record_id": unit.id,
        "content_version": content,
        "id": framed(scope, unit.id, content),
    }


def checked(rows, refs, dimensions):
    if not isinstance(rows, list) or len(rows) > len(refs):
        raise ValueError("invalid vector result count")
    expected = {r["id"]: r for r in refs}
    hits = {}
    for row in rows:
        key = row.get("id") if isinstance(row, dict) else None
        if (
            not isinstance(key, str)
            or key not in expected
            or key in hits
            or any(row.get(k) != v for k, v in expected[key].items())
        ):
            raise ValueError("invalid vector reference")
        origin = row.get("origin", "UNKNOWN")
        if origin not in ("PREWARM", "REPORT_ANALYSIS", "UNKNOWN"):
            raise ValueError("invalid vector origin")
        hits[key] = (validate(row.get("vector"), dimensions), origin)
    return hits


def _identity(ref, scope, prefix):
    if (
        not isinstance(ref, dict)
        or not isinstance(scope, str)
        or not re.fullmatch("[0-9a-f]{64}", scope)
        or ref.get("scope_key") != scope
        or not isinstance(ref.get("record_id"), str)
        or not re.fullmatch("[CD]:[1-9][0-9]{0,18}", ref["record_id"])
        or ref["record_id"][0] != prefix
        or not isinstance(ref.get("content_version"), str)
        or not re.fullmatch("[0-9a-f]{64}", ref["content_version"])
        or ref.get("id") != framed(scope, ref["record_id"], ref["content_version"])
    ):
        raise ValueError("invalid vector identity")
    return ref["id"]


def _delete_ids(scope, prefix, refs):
    if not 1 <= len(refs) <= 128:
        raise ValueError("invalid deletion batch")
    return sorted({_identity(ref, scope, prefix) for ref in refs})


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def checked_neighbors(rows, seed, limit):
    if not isinstance(rows, list) or len(rows) > limit:
        raise ValueError("invalid neighbor count")
    seen = set()
    for row in rows:
        key = _identity(row, seed["scope_key"], seed["record_id"][0])
        score = row.get("distance")
        if key in seen or type(score) not in (float, int) or not -1.0001 <= score <= 1.0001:
            raise ValueError("invalid neighbor")
        seen.add(key)
    return sorted(rows, key=lambda row: (-row["distance"], row["record_id"]))


@dataclass
class SQLIndex:
    store: object
    owner: str

    async def get(self, refs):
        async with self.store.transaction() as tx:
            rows = [await tx.get(self.owner, CACHE, ref["id"]) for ref in refs]
        return [row for row in rows if row is not None]

    async def put(self, rows):
        async with self.store.transaction() as tx:
            for row in rows:
                await tx.put(self.owner, CACHE, row["id"], row)

    async def delete(self, scope, prefix, refs):
        ids = _delete_ids(scope, prefix, refs)
        async with self.store.transaction() as tx:
            for key in ids:
                await tx.delete(self.owner, CACHE, key)

    async def search(self, seed, vector, candidates, limit=32):
        # Vectors were validated by encode; never scan the entire owner's SQL cache.
        hits = [
            {**ref, "distance": cosine(vector, value)}
            for ref, value in candidates
            if ref["scope_key"] == seed["scope_key"]
        ]
        return checked_neighbors(hits, seed, len(hits))[:limit]


@dataclass
class Milvus:
    """REST v2 using a pre-provisioned Java-compatible five-field collection."""

    client: httpx.AsyncClient
    url: str
    database: str
    collection: str
    token: str = field(repr=False)

    @classmethod
    def configured(cls, client):
        url, db, collection, token = (
            os.getenv("ECHO_FEEDBACK_MILVUS_" + key, default)
            for key, default in (("URL", ""), ("DATABASE", "default"), ("COLLECTION", ""), ("TOKEN", ""))
        )
        parsed = httpx.URL(url)
        if (
            not parsed.host
            or parsed.userinfo
            or parsed.query
            or parsed.fragment
            or parsed.path != "/"
            or not (
                parsed.scheme == "https"
                or parsed.scheme == "http"
                and parsed.host in ("localhost", "127.0.0.1")
            )
            or not all(re.fullmatch("[A-Za-z_][A-Za-z0-9_]{0,127}", value) for value in (db, collection))
            or not re.fullmatch("[!-~]{1,8192}", token)
        ):
            raise ValueError("invalid feedback Milvus configuration")
        return cls(client, url.rstrip("/"), db, collection, token)

    async def post(self, action, **values):
        body = compact({"collectionName": self.collection, "dbName": self.database, **values})
        if len(body) > MAX_BYTES:
            raise ValueError("vector request too large")
        async with (
            asyncio.timeout(5),
            self.client.stream(
                "POST",
                self.url + "/v2/vectordb/entities/" + action,
                content=body,
                headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"},
                timeout=5,
                follow_redirects=False,
            ) as response,
        ):
            response.raise_for_status()
            raw = bytearray()
            async for part in response.aiter_bytes(65536):
                if len(raw) + len(part) > MAX_BYTES:
                    raise ValueError("vector response too large")
                raw.extend(part)
        result = json.loads(raw, object_pairs_hook=_unique)
        if not isinstance(result, dict) or type(result.get("code")) is not int or result["code"] != 0:
            raise ValueError("Milvus rejected operation")
        return result.get("data")

    async def get(self, refs):
        return await self.post(
            "get",
            id=sorted(ref["id"] for ref in refs),
            consistencyLevel="Strong",
            outputFields=["id", "scope_key", "record_id", "content_version", "vector"],
        )

    async def put(self, rows):
        data = [{key: v for key, v in row.items() if key != "origin"} for row in rows]
        result = await self.post("upsert", data=data)
        if (
            not isinstance(result, dict)
            or type(result.get("upsertCount")) is not int
            or result["upsertCount"] != len(data)
        ):
            raise ValueError("Milvus rejected upsert")

    async def search(self, seed, vector, candidates, limit=32):
        scope = seed["scope_key"]
        _identity(seed, scope, seed["record_id"][0])
        if type(limit) is not int or not 1 <= limit <= 256:
            raise ValueError("invalid neighbor limit")
        hits = await self.post(
            "search",
            data=[vector],
            annsField="vector",
            limit=limit,
            filter=f'scope_key == "{scope}"',
            consistencyLevel="Strong",
            searchParams={"metricType": "COSINE", "params": {}},
            outputFields=["id", "scope_key", "record_id", "content_version"],
        )
        return checked_neighbors(hits, seed, limit)

    async def delete(self, scope, prefix, refs):
        ids = _delete_ids(scope, prefix, refs)
        await self.post("delete", filter=f'scope_key == "{scope}" and id in {compact(ids).decode()}')


def configured_index(svc, owner):
    kind = os.getenv("ECHO_FEEDBACK_VECTOR_STORE", "off")
    if kind == "off":
        return None
    if kind == "sql":
        return SQLIndex(svc.store, owner)
    if kind == "milvus":
        return Milvus.configured(svc.client)
    raise ValueError("unsupported feedback vector store")


def flight(svc, key):
    """One writer process. Waiters recheck the index and their own authorization."""
    if not hasattr(svc, "_feedback_locks"):
        svc._feedback_locks = WeakValueDictionary()
    return svc._feedback_locks.setdefault(key, asyncio.Lock())


def _inventory(index, scope):
    # A separate inventory per backend and model prevents retiring someone else's data.
    backend = framed(index.url, index.database, index.collection) if isinstance(index, Milvus) else "sql"
    return framed("feedback-inventory", backend, scope)


async def retire(svc, principal, video, provider, index, rows):
    """Only a fully verified site export may establish the absence of an old version."""
    revision = version(provider)
    current = {reference(principal, video, unit, revision)["id"] for unit in rows}
    deleted = 0
    key = ("vectors", principal.owner, str(video), revision)
    async with flight(svc, key):
        for source in ("COMMENT", "DANMAKU"):
            scope = framed(principal.tenant, principal.user, video, source, revision)
            namespace = _inventory(index, scope)
            tracked = await svc.store.scan(principal.owner, namespace)
            stale = []
            for name, ref in tracked.items():
                if _identity(ref, scope, source[0]) != name:
                    raise ValueError("invalid vector inventory")
                if name not in current:
                    stale.append(ref)
            for offset in range(0, len(stale), 128):
                batch = stale[offset : offset + 128]
                await index.delete(scope, source[0], batch)
                # Idempotent if we crash between remote deletion and this commit.
                async with svc.store.transaction() as tx:
                    for ref in batch:
                        await tx.delete(principal.owner, namespace, ref["id"])
                deleted += len(batch)
    return deleted


async def encode(
    svc, provider, index, principal, video, units, stats, checkpoint, *, warm=False, force=False
):
    revision = version(provider)
    origin = "PREWARM" if warm else "REPORT_ANALYSIS"
    stats.update(
        vector_cache_hits=0,
        vector_generated=0,
        vector_prewarm_hits=0,
        vector_report_hits=0,
        vector_unknown_hits=0,
    )
    vectors = []
    for offset in range(0, len(units), BATCH):
        batch = units[offset : offset + BATCH]
        refs = [reference(principal, video, unit, revision) for unit in batch]
        # Different snapshots can intersect without having the same batch boundaries.
        key = ("vectors", principal.owner, str(video), revision) if index else object()
        async with flight(svc, key):
            await checkpoint(False)
            found = {}
            if index and not force:
                with index_operation():
                    found = checked(await index.get(refs), refs, provider.dimensions)
            for _, source in found.values():
                stats["vector_cache_hits"] += 1
                counter = {"PREWARM": "prewarm", "REPORT_ANALYSIS": "report", "UNKNOWN": "unknown"}[source]
                stats[f"vector_{counter}_hits"] += 1
            missing = [
                (ref, normalized(unit.text)[:300]) for ref, unit in zip(refs, batch) if ref["id"] not in found
            ]
            if missing:
                await checkpoint(True)
                result = await provider.embed(svc.client, [text for _, text in missing])
                entries = []
                for (ref, _), vector in zip(missing, result, strict=True):
                    found[ref["id"]] = (vector, origin)
                    entries.append({**ref, "vector": vector, "origin": origin})
                stats["vector_generated"] += len(entries)
                if index:
                    await checkpoint(False)
                    if os.getenv("ECHO_FEEDBACK_VECTOR_PRUNE") == "1":
                        # Track only versions submitted by this process, never foreign search hits.
                        async with svc.store.transaction() as tx:
                            for ref, _ in missing:
                                await tx.put(
                                    principal.owner, _inventory(index, ref["scope_key"]), ref["id"], ref
                                )
                    with index_operation():
                        await index.put(entries)
            vectors.extend(found[ref["id"]][0] for ref in refs)
    return vectors
