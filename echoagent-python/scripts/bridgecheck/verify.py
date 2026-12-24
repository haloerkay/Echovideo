"""Consume the raw bytes from the Java spool, without transforming any record."""

import asyncio
import json
from pathlib import Path

from echoagent.feedback.materials import Materials
from echoagent.feedback.reading import search_feedback
from echoagent.feedback.reports import build_report, playback, render
from echoagent.feedback.snapshot import verify
from echoagent.query import _verified


async def chunks(path):
    with path.open("rb") as stream:
        while part := stream.read(37):
            yield part


async def check(path):
    requests = json.loads((path / "requests.json").read_bytes())
    expected = {
        "both": (5, 4),
        "comments": (5, 0),
        "danmaku": (0, 4),
        "empty": (0, 0),
        "paged": (501, 0),
        "all": (6, 6),
    }
    assert requests.keys() == expected.keys()
    has_likes = path.name.startswith("with_likes")
    for case, request in requests.items():
        rows, receipt = await verify(chunks(path / f"{case}.ndjson"), request)
        assert (receipt.counts.comments, receipt.counts.danmaku) == expected[case], (case, receipt.counts)
        assert all((row.likeCount is not None) == has_likes for row in rows)
        if case == "paged":
            assert rows[0].id == "C:101" and rows[-1].id == "C:601" and rows[-1].ancestors[0]["id"] == "101"
            assert len({row.id for row in rows}) == 501
        if case == "both":
            data = {row.id: row for row in rows}
            assert receipt.counts.uniqueAudience == 2
            assert receipt.counts.authorComments == receipt.counts.authorDanmaku == 1
            assert data["D:1"].playbackMs == 0
            assert data["D:2"].playbackMs == 12345
            assert data["D:3"].playbackMs is data["D:4"].playbackMs is None
            assert data["C:1"].createdAt == data["D:1"].createdAt
            assert data["C:9007199254740993"].createdAt == data["D:3"].createdAt
            assert data["D:3"].createdAt.microsecond == 999999
            assert len(data["C:9007199254740993"].ancestors) == 2
            assert data["C:4"].ancestors == [{"id": "7", "parentUnavailable": True}]
            assert "😀" in data["C:1"].text and "[email]" in data["C:1"].authorNickname
            assert "[phone]" in data["C:3"].text
            assert search_feedback(rows, "区间外上级")["context_only_matches"] == 1
            if has_likes:
                assert data["D:1"].likeCount == 1 and data["C:1"].likeCount == 2
                assert data["C:9007199254740993"].likeCount == 1 and data["D:2"].likeCount == 0
            materials = Materials(rows)
            report = build_report(
                {"mode": "KEYWORDS", "request": request, "demo": False},
                rows,
                receipt,
                materials,
                materials.rule_topics(),
            )
            assert report["method"]["raw"] == 9 and report["method"]["eligible"] == 7
            assert "反馈报告" in render(report)
            trend = playback(rows)
            analysis = json.loads((path / "analysis.json").read_bytes())
            assert sum(int(b["count"]) for b in analysis["buckets"]) == int(analysis["totalMessages"]) == 4
            assert int(analysis["audience"]["unknownPlayback"]) == trend["omitted"] == 2
            assert sum(int(b["count"]) for b in analysis["audience"]["playback"]) == sum(trend["counts"]) == 2
    metrics = json.loads((path / "metrics.json").read_bytes())
    normalized = [_verified(row, str(row["videoId"]), row["date"], False) for row in metrics]
    assert [m["value"] for m in normalized] == [4, 2, 0]
    assert (type(metrics[0]["value"]) is int) == path.name.endswith("_numeric")
    print(
        path.name,
        "6 verified NDJSON, 3 verified metrics [4,2,0], Java distribution total=4 missing=2, Python report verified",
    )


async def main():
    for key in ("without_likes", "without_likes_numeric", "with_likes", "with_likes_numeric"):
        await check(Path(key))


asyncio.run(main())
