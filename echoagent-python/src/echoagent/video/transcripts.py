"""Read only published clips. A segment can never escape its entire input dependency."""

import asyncio
import re
import unicodedata
from typing import Literal
from uuid import NAMESPACE_URL, uuid5

from pydantic import BaseModel, ConfigDict, model_validator

from ..business import java_length
from ..contracts import AgentError
from .analysis import demo_caption, timed
from .bridge import changed, check, digest, encode, window

CITATION_ID = re.compile(r"ts:[a-f0-9-]{36}:[0-9]{1,4}:[a-f0-9]{64}")
MAX_EXCERPTS = 12


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sourceVersion: str
    mode: Literal["CURRENT", "INTERVAL"]
    anchorMs: int | None = None
    startMs: int | None = None
    endMs: int | None = None
    query: str | None = None

    @model_validator(mode="after")
    def bounds(self):
        if (
            not self.sourceVersion.strip()
            or java_length(self.sourceVersion) > 128
            or java_length((self.query or "").strip()) > 1000
        ):
            raise ValueError("Invalid source or query")
        a, b, c = self.startMs, self.endMs, self.anchorMs
        if self.mode == "CURRENT":
            if c is None or c < 0 or a is not None or b is not None:
                raise ValueError("Invalid anchor")
        elif c is not None or a is None or b is None or not 0 <= a < b <= a + 300000:
            raise ValueError("Invalid interval")
        return self


class Citation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    context: Query
    citationId: str | None = None


def scope(identity, q):
    changed(identity["asset"]["sourceVersion"] == q.sourceVersion)
    if q.mode == "CURRENT":
        start, end, allowed = max(0, q.anchorMs - 60000), q.anchorMs, 0
    else:
        start, end, allowed = q.startMs, q.endMs, q.startMs
    check(end <= identity["durationMs"], "INVALID_REQUEST")
    return start, end, allowed


def merge(start, end, ranges):
    done = []
    for a, b in sorted(ranges):
        if a >= b:
            continue
        if not done or done[-1]["endMs"] < a:
            done.append(window(a, b))
        else:
            done[-1]["endMs"] = max(done[-1]["endMs"], b)
    gaps = []
    cursor = start
    for r in done:
        if r["startMs"] > cursor:
            gaps.append(window(cursor, r["startMs"]))
        cursor = r["endMs"]
    if cursor < end:
        gaps.append(window(cursor, end))
    return done, gaps


def normalize(text):
    return unicodedata.normalize("NFKC", text).lower()


def choose(items, query, flags):
    query = normalize(query or "")
    terms = [word for word in re.findall(r"[\w.+-]{2,}", query)]
    terms.extend(re.findall("(?=([一-鿿]{2}))", query))
    terms = list(dict.fromkeys(terms))[:64]

    def rank(item):
        target = normalize(item["text"])
        return (-sum(term in target for term in terms), -item["endMs"], item["citationId"])

    found = {}
    used = 0
    for item in sorted(items, key=rank):
        key = item["startMs"], item["endMs"], item["text"]
        if key in found:
            continue
        size = java_length(item["text"])
        if len(found) >= MAX_EXCERPTS or used + size > 8000:
            flags.add("TEXT_LIMIT")
            continue
        used += size
        found[key] = item
    return sorted(found.values(), key=lambda item: (item["startMs"], item["citationId"]))


def namespace(v, identity):
    # Published public-source results may be shared only within one tenant, epoch and stage.
    return "video:" + digest([v.demo, identity, v.stage]), "transcript"


def receipt(v, identity, transcript):
    return {
        "schemaVersion": "content-transcript-v1",
        "stageVersion": v.stage,
        "identity": identity,
        "transcript": transcript,
    }


def demo_fixtures(v, identity):
    vid = identity["asset"]["videoId"]
    if vid != "1001":
        return {}
    result = {}
    for start in range(0, identity["durationMs"], 30000):
        end = min(start + 30000, identity["durationMs"])
        clip = timed({"text": demo_caption(vid, start)}, start, end)
        body = receipt(v, identity, clip)
        result[str(uuid5(NAMESPACE_URL, digest(body)))] = {"body": body, "digest": digest(body)}
    return result


def checked_clip(v, identity, row):
    """Treat malformed durable results like a missing object, never partial proof."""
    try:
        body = row["body"]
        clip = body["transcript"]
        check(row["digest"] == digest(body) and body == receipt(v, identity, clip))
        a, b = clip["clipStartMs"], clip["clipEndMs"]
        check(type(a) is int and type(b) is int and 0 <= a < b <= identity["durationMs"])
        segments = clip["segments"]
        check(isinstance(segments, list) and len(segments) <= 2048)
        check(clip["state"] == ("AVAILABLE" if segments else "NO_TRANSCRIPT"))
        check(isinstance(clip["rawText"], str) and java_length(clip["rawText"]) <= 12000)
        check(segments or not clip["rawText"].strip())
        check(clip["precision"] in ("CLIP", "SEGMENT"))
        previous = a
        total = 0
        for segment in segments:
            start, end = segment["startMs"], segment["endMs"]
            check(type(start) is int and type(end) is int and previous <= start < end <= b)
            check(isinstance(segment["text"], str) and segment["text"].strip())
            if clip["precision"] == "CLIP":
                check(len(segments) == 1 and (start, end) == (a, b))
            previous = start
            total += java_length(segment["text"])
        check(total <= 12000)
        return clip
    except (AgentError, KeyError, ValueError, TypeError, RecursionError):
        raise AgentError("CONTENT_RESULT_UNAVAILABLE", 503) from None


async def read(v, p, vid, q, citation=None):
    if v.queries.locked():
        raise AgentError("CONTENT_QUERY_BUSY", 429)
    try:
        async with v.queries, asyncio.timeout(15):
            return await _read(v, p, vid, q, citation)
    except TimeoutError:
        raise AgentError("CONTENT_QUERY_TIMEOUT", 504) from None


async def _read(v, p, vid, q, citation):
    identity = await v.identity(p, vid)
    start, end, allowed = scope(identity, q)
    key = namespace(v, identity)
    jobs = demo_fixtures(v, identity) if v.demo else {}
    if citation is not None:
        check(
            CITATION_ID.fullmatch(citation),
            "CONTENT_CITATION_NOT_FOUND",
            404,
        )
        job = citation.split(":")[1]
        row = jobs.get(job) or await v.svc.store.get(*key, job)
        jobs = {job: row} if row else {}
    else:
        jobs.update(await v.svc.store.scan(*key))
    ranges = []
    flags = set()
    items = []
    budget = 4_194_304
    candidates = []
    for job, row in jobs.items():
        try:
            clip = row["body"]["transcript"]
            a, b = clip["clipStartMs"], clip["clipEndMs"]
            if type(a) is not int or type(b) is not int:
                raise ValueError
        except (KeyError, TypeError, ValueError):
            check(citation is None, "CONTENT_RESULT_UNAVAILABLE", 503)
            flags.add("RESULT_UNAVAILABLE")
            continue
        if a < end and b > start:
            candidates.append((a, job, b, row))
    if len(candidates) > 128:
        flags.add("CANDIDATE_LIMIT")
    for a, job, b, row in sorted(candidates)[:128]:
        if a < allowed or b > end:
            flags.add("DEPENDENCY_OUTSIDE_WINDOW")
            continue
        size = len(encode(row["body"]))
        if size > min(budget, 2_000_000):
            flags.add("READ_LIMIT")
            break
        try:
            clip = checked_clip(v, identity, row)
        except AgentError:
            budget -= min(budget, 2_000_000)
            check(citation is None, "CONTENT_RESULT_UNAVAILABLE", 503)
            flags.add("RESULT_UNAVAILABLE")
            continue
        budget -= size
        ranges.append((max(a, start), min(b, end)))
        if clip["state"] == "NO_TRANSCRIPT":
            flags.add("NO_TRANSCRIPT")
        for i, s in enumerate(clip["segments"]):
            if s["startMs"] >= end or s["endMs"] <= start or not a <= s["startMs"] < s["endMs"] <= b:
                continue
            ref = f"ts:{job}:{i}:{row['digest']}"
            if citation is None or ref == citation:
                items.append(
                    {
                        "citationId": ref,
                        "precision": clip["precision"],
                        "text": s["text"],
                        **window(s["startMs"], s["endMs"]),
                    }
                )
    changed(await v.identity(p, vid) == identity)
    if citation is not None:
        check(len(items) == 1, "CONTENT_CITATION_NOT_FOUND", 404)
        return items[0]
    excerpts = choose(items, q.query, flags)
    done, gaps = merge(start, end, ranges)
    if excerpts:
        status = "PARTIAL" if gaps or flags else "READY"
    elif flags & {"READ_LIMIT", "TEXT_LIMIT", "CANDIDATE_LIMIT"}:
        status = "LIMITED"
    else:
        status = "NOT_READY" if gaps or not done else "NO_TEXT"
    return {
        "identity": identity,
        "mode": q.mode,
        "requested": window(start, end),
        "status": status,
        "excerpts": excerpts,
        "processedRanges": done,
        "missingRanges": gaps,
        "limitations": sorted(flags),
    }


async def prepare_transcript(svc, p, vid, *, request_id, source_version, start, end, anchor):
    """Compatibility entry point that waits for publication. No viewer query submits work."""
    from .production import submit

    return await submit(
        svc,
        p,
        vid,
        request_id=request_id,
        source_version=source_version,
        start=start,
        end=end,
        anchor=anchor,
        wait=True,
    )
