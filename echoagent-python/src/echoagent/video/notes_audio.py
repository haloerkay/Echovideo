"""Evidence for silent notes units. An absent track or blank ASR text is not PCM proof."""

from struct import pack

from .bridge import changed, check, digest, wav

POLICY = "notes-zero-pcm-s16le-16k-v1"
UNAVAILABLE = "CONTENT_AUDIO_UNAVAILABLE"
PCM = pack("<HHIIHH", 1, 1, 16_000, 32_000, 2, 16)


def proof(identity, unit):
    start, end = unit["owned"]["startMs"], unit["owned"]["endMs"]
    return dict(
        state="NO_SPEECH",
        policy=POLICY,
        sourceDigest=digest([identity, unit]),
        clipStartMs=start,
        clipEndMs=end,
        sampleCount=(end - start) * 16,
    )


def _samples(raw, length):
    # wave.open validates the first PCM stream. Require a single unambiguous,
    # complete data chunk as well, including alignment and all trailing chunks.
    offset = 12
    data = None
    fmt = False
    while offset < len(raw):
        check(offset + 8 <= len(raw), UNAVAILABLE)
        name = raw[offset : offset + 4]
        size = int.from_bytes(raw[offset + 4 : offset + 8], "little")
        offset += 8
        if name == b"fmt ":
            # wave rounds e.g. 15-bit samples up to two bytes. Validate the
            # exact bit depth, byte rate, alignment and any extension too.
            check(not fmt and raw[offset : offset + size] in (PCM, PCM + b"\x00\x00"), UNAVAILABLE)
            fmt = True
        if name == b"data":
            check(fmt and data is None and size == length, UNAVAILABLE)
            data = memoryview(raw)[offset : offset + size]
        offset += size + size % 2
    check(offset == len(raw) and data is not None, UNAVAILABLE)
    return data


def silence(identity, unit, media):
    asset, dep, owned = identity["asset"], unit["dependency"], unit["owned"]
    start, end = dep["startMs"], dep["endMs"]
    changed(
        media["source"]
        == dict(
            videoId=int(asset["videoId"]),
            durationMs=identity["durationMs"],
            sourceVersion=asset["sourceVersion"],
        )
    )
    check(
        media["startMs"] == start
        and media["endMs"] == end
        and 0 <= start <= owned["startMs"] < owned["endMs"] <= end <= identity["durationMs"]
    )
    samples = _samples(wav(media, exact=True), (end - start) * 32)
    # A neighbor's voice in the dependency overlap must never be attributed
    # to an entirely silent owned interval. One non-zero sample rules this out.
    left, right = (owned["startMs"] - start) * 32, (owned["endMs"] - start) * 32
    return None if any(samples[left:right]) else proof(identity, unit)


def coverage(job, unit):
    entry = job["calls"]["audio:" + unit["id"]]
    check(entry["state"] == "COMMITTED")
    if "localEvidence" not in entry:
        # Removing the marker on a local receipt cannot turn it into speech.
        if job.get("localAudioPolicy"):
            check(entry["digest"] != digest(proof(job["identity"], unit)))
        return "TRANSCRIBED"
    check(
        job.get("localAudioPolicy") == entry["localEvidence"] == POLICY
        and entry["digest"] == digest(proof(job["identity"], unit))
    )
    return "NO_SPEECH"
