"""Bounded references to authorized clips. The SQL cache remains the evidence source."""

from time import monotonic

from .bridge import digest


def policy():
    return {"revision": "duration-bands-v1", "shortFrames": 6, "mediumFrames": 8}


def family(v, p, source):
    return [p.owner, source, policy(), v.demo, v.endpoint, v.model, v.asr]


def cache_id(v, p, source, start, end, screen=False):
    # Preserve existing cache keys across a rolling upgrade.
    key = digest([*family(v, p, source), start, end, screen])
    return digest(["independent-av-v1", key]) if v.parallel else key


def valid(entry, key, source, start, end, model):
    if not isinstance(entry, dict) or entry.get("key") != key:
        return False
    facts = entry.get("facts")
    if not isinstance(facts, dict) or digest(facts) != entry.get("digest"):
        return False
    return valid_facts(facts, source, start, end, model)


def valid_facts(facts, source, start, end, model):
    """Shared by cache admission and delivery, independent of cache storage."""
    samples = facts.get("sampledAtMs")
    rows = facts.get("moments")
    segments = facts.get("transcriptSegments")
    return (
        facts.get("kind") == "video-content-v1"
        and facts.get("videoId") == source["videoId"]
        and facts.get("sourceVersion") == source["sourceVersion"]
        and facts.get("sampling") == policy()
        and facts.get("model") == model
        and (facts.get("startMs"), facts.get("endMs")) == (start, end)
        and isinstance(samples, list)
        and 0 < len(samples) <= 12
        and all(type(t) is int and start <= t < end for t in samples)
        and samples == sorted(set(samples))
        and isinstance(rows, list)
        and len(rows) <= 12
        and all(
            isinstance(row, dict)
            and type(row.get("atMs")) is int
            and row["atMs"] in samples
            and isinstance(row.get("observation"), str)
            for row in rows
        )
        and isinstance(facts.get("summary"), str)
        and isinstance(facts.get("transcript"), str)
        and isinstance(segments, list)
        and len(segments) <= 2048
        and facts.get("transcriptPrecision") in ("CLIP", "SEGMENT")
        and all(
            isinstance(row, dict)
            and type(row.get("startMs")) is int
            and type(row.get("endMs")) is int
            and start <= row["startMs"] < row["endMs"] <= end
            and isinstance(row.get("text"), str)
            for row in segments
        )
    )


def namespace(v, p, source):
    return digest([family(v, p, source), v.parallel])


def remember(v, p, source, key, start, end):
    group = namespace(v, p, source)
    clock = monotonic()
    expiry, entries = v.recent.pop(group, (0, []))
    previous = [row for row in entries if row[0] != key] if expiry > clock else []
    v.recent[group] = (clock + 1800, [(key, start, end), *previous[:7]])
    if len(v.recent) > 128:
        v.recent.popitem(last=False)


async def candidate(v, p, source, start, end):
    group = namespace(v, p, source)
    expiry, entries = v.recent.get(group, (0, []))
    if expiry <= monotonic():
        v.recent.pop(group, None)
        return None
    for key, a, b in sorted(entries, key=lambda x: x[2], reverse=True):
        if a < max(0, end - 90_000) or a > start or b > end or b - start < 15_000:
            continue
        if key != cache_id(v, p, source, a, b):
            continue
        entry = await v.svc.store.get(p.owner, "video_cache", key)
        if valid(entry, key, source, a, b, v.model):
            return entry["facts"]
    return None
