"""Bailian's final-sentence adapter for explicitly provisioned processing jobs."""

import asyncio
import json

import httpx

from ..contracts import AgentError
from .bridge import check, wav, window

MODEL = "qwen-audio-3.0-asr-flash"
STAGE = "bailian-qwen-audio-3.0-asr-flash-wav16k-v1"
HOST = {"beijing": "dashscope.aliyuncs.com", "singapore": "dashscope-intl.aliyuncs.com"}
PATH = "/api/v1/services/aigc/multimodal-generation/generation"
INVALID = "INVALID_TRANSCRIPT_TIMING"


def parse(response, start, end):
    from .analysis import timed

    check(isinstance(response, dict) and isinstance(response.get("output"), dict), INVALID)
    output = response["output"]
    if isinstance(output.get("output"), dict):
        output = output["output"]
    sentence = output.get("sentence")
    check(isinstance(sentence, dict) and sentence.get("sentence_end") is True, INVALID)
    text = sentence.get("text")
    check(isinstance(text, str), INVALID)
    if not text.strip():
        return timed({}, start, end)

    def bounds(row, left, right):
        check(isinstance(row, dict) and isinstance(row.get("text"), str), INVALID)
        a, b = row.get("begin_time"), row.get("end_time")
        check(type(a) is int and type(b) is int and left <= a < b <= right, INVALID)
        return a, b

    a, b = bounds(sentence, 0, end - start)
    words = sentence.get("words")
    check(isinstance(words, list) and 1 <= len(words) <= 2048, INVALID)
    previous = a
    for word in words:
        _, previous = bounds(word, previous, b)
    clip = timed({"text": text}, start, end)
    clip["precision"] = "SEGMENT"
    clip["segments"] = [{**window(start + a, start + b), "text": text}]
    return clip


def distinct(pairs):
    result = dict(pairs)
    check(len(result) == len(pairs), INVALID)
    return result


async def transcribe_bailian(v, media):
    if not wav(media, exact=True, skip_silence=True):
        from .analysis import timed

        return timed({}, media["startMs"], media["endMs"])
    item = {"type": "input_audio", "input_audio": {"data": "data:audio/wav;base64," + media["audioBase64"]}}
    try:
        async with (
            asyncio.timeout(60),
            v.svc.client.stream(
                "POST",
                "https://" + HOST[v.asr_region] + PATH,
                timeout=60,
                follow_redirects=False,
                headers={"Authorization": "Bearer " + v.asr_key},
                json={
                    "model": MODEL,
                    "input": {"messages": [{"role": "user", "content": [item]}]},
                    "parameters": {"format": "wav", "sample_rate": 16000},
                },
            ) as response,
        ):
            if response.status_code == 429 or response.status_code >= 500:
                raise AgentError("VIDEO_MODEL_UNAVAILABLE", 503)
            check(response.status_code == 200, "VIDEO_TRANSCRIPTION_REJECTED")
            buf = bytearray()
            async for chunk in response.aiter_bytes():
                check(len(buf) + len(chunk) <= 131072, INVALID)
                buf.extend(chunk)
            return parse(json.loads(buf, object_pairs_hook=distinct), media["startMs"], media["endMs"])
    except (TimeoutError, httpx.TimeoutException):
        raise AgentError("VIDEO_MODEL_TIMEOUT", 503) from None
    except httpx.HTTPError:
        raise AgentError("VIDEO_MODEL_UNAVAILABLE", 503) from None
    except (ValueError, RecursionError):
        raise AgentError(INVALID) from None
