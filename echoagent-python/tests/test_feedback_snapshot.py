import json
from datetime import UTC, datetime

import httpx
import pytest

from echoagent.business import Business
from echoagent.contracts import AgentError, Principal
from echoagent.feedback.materials import Materials
from echoagent.feedback.reading import original_text, ranked, search_feedback
from echoagent.feedback.reports import playback
from echoagent.feedback.snapshot import MAX_LINE, Unit, compact, export, verify

QUERY = {
    "videoId": 7,
    "sources": ["COMMENT", "DANMAKU"],
    "start": "2026-02-15T00:00:00",
    "end": "2026-02-16T00:00:00",
}
CREATED = "2026-02-14T16:00:00Z"
COMMENT = {
    "id": "C:7",
    "originalId": "7",
    "source": "COMMENT",
    "createdAt": CREATED,
    "text": "这段字幕太小😀",
    "author": False,
    "userId": "2",
    "replyContext": "",
    "likeCount": "0",
}
BULLET = {**COMMENT, "id": "D:7", "source": "DANMAKU", "playbackMs": "0", "likeCount": None}
RECEIPT = {
    "receipt": {
        "dataAsOf": CREATED,
        "counts": {
            "comments": "1",
            "danmaku": 1,
            "authorComments": "0",
            "authorDanmaku": 0,
            "uniqueAudience": 1,
        },
    }
}


async def stream(*frames):
    data = b"\n".join(compact(frame) for frame in frames)
    for i in range(0, len(data), 7):
        yield data[i : i + 7]


async def test_mixed_sources_unknown_likes_and_shanghai_boundary():
    rows, receipt = await verify(stream({"unit": COMMENT}, {"unit": BULLET}, RECEIPT), QUERY)
    assert receipt.counts.uniqueAudience == 1
    assert [r.id for r in ranked(rows[::-1])] == ["C:7", "D:7"]
    assert [r.likeCount for r in rows] == [0, None]
    assert playback(rows)["counts"] == [1]
    assert original_text(rows, "C:7", 6, 1)["text"] == "😀"
    with pytest.raises(AgentError, match="RESULT_NOT_FOUND"):
        original_text(rows, "C:7", members=["D:7"])


@pytest.mark.parametrize(
    "frames",
    [
        [{"unit": COMMENT}],
        [{"unit": COMMENT}, RECEIPT],
        [RECEIPT, RECEIPT],
        [{"unit": COMMENT}, {"unit": BULLET}, RECEIPT, {"unit": COMMENT}],
        [{"unit": COMMENT}, {"unit": BULLET}, {"unit": COMMENT}, RECEIPT],
        [{"unit": COMMENT, "receipt": RECEIPT}],
        [{"unknown": COMMENT}],
        [],
        [{"unit": {**COMMENT, "createdAt": "2026-02-15T16:00:00Z"}}, {"unit": BULLET}, RECEIPT],
        [{"unit": {**COMMENT, "createdAt": "2026-02-15T00:00:00"}}, {"unit": BULLET}, RECEIPT],
        [{"unit": {**COMMENT, "playbackMs": 1}}, {"unit": BULLET}, RECEIPT],
        [{"unit": {**COMMENT, "likeCount": True}}, {"unit": BULLET}, RECEIPT],
        [{"unit": {**COMMENT, "likeCount": "-1"}}, {"unit": BULLET}, RECEIPT],
        [{"unit": {**COMMENT, "id": "D:1"}}, {"unit": BULLET}, RECEIPT],
        [{"unit": {**COMMENT, "replyContext": '[{"id":"7","text":"cycle"}]'}}, {"unit": BULLET}, RECEIPT],
        [
            {"unit": COMMENT},
            {"unit": BULLET},
            {"receipt": {**RECEIPT["receipt"], "dataAsOf": "9999-01-01T00:00:00Z"}},
        ],
    ],
)
async def test_invalid_export_never_publishes(frames):
    with pytest.raises(AgentError, match="INVALID_EVIDENCE"):
        await verify(stream(*frames), QUERY)


async def test_stream_limits_and_filters():
    async def oversize():
        yield b"x" * MAX_LINE
        yield b"x"

    with pytest.raises(AgentError, match="FULL_ANALYSIS_TOO_LARGE"):
        await verify(oversize(), QUERY)
    with pytest.raises(AgentError, match="INVALID_EVIDENCE"):
        await verify(stream({"unit": COMMENT}, {"unit": BULLET}, RECEIPT), {**QUERY, "sources": ["COMMENT"]})


@pytest.mark.parametrize(
    "status,code,error",
    [
        (401, None, "WAITING_AUTH"),
        (403, None, "FORBIDDEN"),
        (422, "COMMENT_CONTEXT_TOO_DEEP", "COMMENT_CONTEXT_TOO_DEEP"),
        (422, "UNTRUSTED", "INVALID_EVIDENCE"),
        (503, None, "BUSINESS_UNAVAILABLE"),
        (200, None, "BUSINESS_UNAVAILABLE"),
    ],
)
async def test_transport_does_not_fall_back_to_demo(status, code, error):
    def send(request):
        assert request.headers["authorization"] == "Bearer user"
        if request.url.path.endswith("/authorize"):
            return httpx.Response(200, json={"videoIds": ["7"]})
        assert request.url.path == "/internal/agent/feedback-snapshot"
        assert json.loads(request.content) == QUERY
        return httpx.Response(status, json={"code": code})

    async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as client:
        with pytest.raises(AgentError, match=error):
            await export(Business("https://web.example", client), Principal("t", "2", "user"), QUERY)


def test_search_separates_body_and_ancestor_and_does_not_match_metadata():
    parent = Unit.model_validate({**COMMENT, "text": "字幕 C++"})
    reply = Unit.model_validate(
        {
            **COMMENT,
            "id": "C:8",
            "originalId": "8",
            "text": "同意这个观点",
            "replyContext": '[{"id":"7","author":false,"text":"字幕 C++"}]',
        }
    )
    rows = [parent, reply]
    first = search_feedback(rows, "c++", limit=1)
    assert first["direct_text_matches"] == first["context_only_matches"] == 1
    assert first["top_direct_matches"][0]["thread_reply_count"] == 1
    assert first["next_offset"] == 1
    assert search_feedback(rows, "字幕", offset=1)["matches"][0]["match_source"] == "REPLY_CONTEXT_ONLY"
    assert search_feedback(rows, "author")["matched_records"] == 0
    assert search_feedback(rows, "字幕", include_context=False)["matched_records"] == 1


def test_invalid_references_and_report_threshold():
    def make(n):
        return Materials(
            [
                Unit(
                    id=f"C:{i}",
                    source="COMMENT",
                    originalId=str(i),
                    author=False,
                    text="一条新留言",
                    replyContext="",
                    createdAt=datetime.now(UTC),
                )
                for i in range(1, n + 1)
            ]
        )

    assert make(9).confirm([]) == ([], set())
    with pytest.raises(AgentError, match="REPORT_NO_TOPICS"):
        make(10).confirm([])
    for ids in (["C:9"], ["C:1", "C:1"]):
        with pytest.raises(AgentError, match="INVALID_ANALYSIS"):
            make(2).parse_topics(
                json.dumps(
                    {
                        "topics": [
                            {"title": "测试", "observation": "观察", "recommendation": "", "members": ids}
                        ]
                    }
                )
            )


def test_direct_budget_and_sealed_selection():
    first = Unit.model_validate(COMMENT)
    other = Unit.model_validate(BULLET)
    initial = Materials([first]).projection()[0]
    text = first.text + "a" * (32768 - initial)
    direct = Materials([first.model_copy(update={"text": text})])
    assert direct.projection()[0] == 32768 and len(direct.projection()[1]) == 1
    assert Materials([first.model_copy(update={"text": text + "b"})]).projection() == (32769, [])
    with pytest.raises(AgentError, match="INVALID_ANALYSIS"):
        Materials([first, other]).parse_topics(
            json.dumps(
                {
                    "topics": [
                        {
                            "title": "小字",
                            "members": ["D:7"],
                            "observation": "看不清",
                            "recommendation": "放大",
                        }
                    ]
                }
            ),
            selected=["C:7"],
        )
