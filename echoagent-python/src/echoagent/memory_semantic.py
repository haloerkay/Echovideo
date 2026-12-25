"""Optional, per-request preference matching against a local embedding service."""

import asyncio
import json
import re

import httpx

TIMEOUT = 0.8
MAX_CANDIDATES = 12
MAX_INPUT_BYTES = 8192
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MIN_COSINE = 0.90
MIN_GAP = 0.05


def validate_config(port, model):
    """Use a fixed loopback host and path. Never accept addresses from chat input."""
    if port is None and model is None:
        return
    if (
        type(port) is not int
        or not 1 <= port <= 65535
        or not isinstance(model, str)
        or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_:./-]{0,119}", model)
        or ".." in model
        or "//" in model
    ):
        raise ValueError("Expected a local memory embedding port and model name")


async def _request(port, body):
    # A separate client cannot inherit credentials or cookies from a website,
    # feedback or chat provider. Do not honor environment proxies or redirects.
    url = f"http://127.0.0.1:{port}/v1/embeddings"
    headers = {"Content-Type": "application/json", "Accept-Encoding": "identity", "Cache-Control": "no-store"}
    raw = bytearray()
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=TIMEOUT) as client:
        async with client.stream("POST", url, content=body, headers=headers) as response:
            response.raise_for_status()
            if response.headers.get("content-encoding", "identity") != "identity":
                raise ValueError("Unexpected compression")
            async for chunk in response.aiter_raw():
                if len(raw) + len(chunk) > MAX_RESPONSE_BYTES:
                    raise ValueError("Embedding response too large")
                raw.extend(chunk)
    return raw


def vectors(raw, model, count, dimensions=None):
    from .feedback.index import validate
    from .feedback.snapshot import _unique
    from .feedback.vectors import _ordered

    data = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(data, dict) or data.get("model") != model:
        raise ValueError("Unexpected embedding model")
    rows = _ordered(data.get("data"), count)
    first = rows[0].get("embedding")
    if not isinstance(first, list) or not 2 <= len(first) <= 4096:
        raise ValueError("Unexpected embedding dimensions")
    if dimensions is not None and len(first) != dimensions:
        raise ValueError("Embedding dimensions changed")
    return [validate(r.get("embedding"), len(first)) for r in rows]


def best(vectors, minimum, *, verify_topic=False):
    from .feedback.index import cosine

    split = 2 if verify_topic else 1
    winner = None
    for query in vectors[:split]:
        scores = [cosine(query, candidate) for candidate in vectors[split:]]
        ranked = sorted(range(len(scores)), key=scores.__getitem__, reverse=True)
        if not ranked or (winner is not None and winner != ranked[0]):
            return None
        winner = ranked[0]
        if scores[winner] < minimum or (len(scores) > 1 and scores[winner] - scores[ranked[1]] < MIN_GAP):
            return None
    return winner


def payload(model, inputs):
    data = {"model": model, "input": inputs, "encoding_format": "float"}
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()


async def match(port, model, question, texts, minimum=MIN_COSINE, *, topic=None):
    """Return only an index into this call's eligible list. Never store vectors."""
    if not texts or len(texts) > MAX_CANDIDATES:
        return None
    try:
        validate_config(port, model)
        if port is None:
            return None
        queries = [question] if topic is None else [question, topic]
        inputs = [*queries, *texts]
        body = payload(model, inputs)
        if len(body) > MAX_INPUT_BYTES:
            return None
        async with asyncio.timeout(TIMEOUT):
            raw = await _request(port, body)
        return best(vectors(raw, model, len(inputs)), minimum, verify_topic=topic is not None)
    except (TimeoutError, httpx.HTTPError, OSError, ValueError, OverflowError, RecursionError):
        # Degrade only the optional matching step. Cancellation, access and
        # memory-version errors are handled by the same host as lexical recall.
        return None
