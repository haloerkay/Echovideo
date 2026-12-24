"""Admission clock, relative dates, overview receipts, and no fallback on malformed filters."""

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from echoagent import query, windows
from echoagent.app import build_app
from echoagent.business import SHANGHAI
from echoagent.config import Settings
from echoagent.contracts import AgentError, Principal, Task
from echoagent.feedback.workflow import _range
from echoagent.native_plan import freeze

END = datetime(2026, 1, 8, 14, 32, 3)
TODAY = END.date()


def task(text):
    return Task(
        "r",
        "s",
        Principal("demo", "alice", "demo"),
        text,
        {},
        TODAY,
        requested_at=END.replace(tzinfo=SHANGHAI),
    )


@pytest.mark.parametrize(
    ("period", "start", "stop"),
    [
        ("过去两周", "2025-12-25T14:32:03", END.isoformat()),
        ("近三十天", "2025-12-09T14:32:03", END.isoformat()),
        ("过去半个月", "2025-12-24T14:32:03", END.isoformat()),
        ("本周", "2026-01-05T00:00:00", END.isoformat()),
        ("全部", "1970-01-01T00:00:00", END.isoformat()),
        ("过去7天", "2026-01-01T00:00:00", "2026-01-08T00:00:00"),
        ("最近七天", "2026-01-01T00:00:00", "2026-01-08T00:00:00"),
        ("最近一周", "2026-01-01T14:32:03", END.isoformat()),
        ("过去7天不含今天", "2026-01-01T00:00:00", "2026-01-08T00:00:00"),
        ("12月31日到1月2日", "2025-12-31T00:00:00", "2026-01-03T00:00:00"),
        ("2025年12月31日至今", "2025-12-31T00:00:00", END.isoformat()),
        ("2026-01-01 11:00到2026-01-02 15:01:20", "2026-01-01T11:00:00", "2026-01-02T15:01:20"),
    ],
)
async def test_same_window_for_feedback_and_native_query(period, start, stop):
    class Service:
        model = object()
        settings = Settings(model_first=True)

    t = task(f"统计视频1001在{period}的弹幕数")
    plan = await freeze(Service(), t, "query")
    assert plan.kind == "overview" and plan.conditions == {"video_id": 1001, "start": start, "end": stop}
    scope = _range(t, f"分析视频1001在{period}的弹幕和评论", "1001")
    assert (scope["start"], scope["end"]) == (start, stop)


@pytest.mark.parametrize(
    "period",
    [
        "本周和近7天",
        "本周一",
        "近31天",
        "过去零天",
        "近五周",
        "最近半天",
        "明天",
        "2026-01-07至2026-01-05",
        "从2025-12-08到2025-12-12",
        "2026-01-02 11:59",
        "2026-01-01 11:00至2026-01-09 11:00",
        "2025-12-25和2025-12-27",
        "过去7天和昨天",
        "从2026-01-03开始",
    ],
)
def test_rejects_ambiguous_future_reversed_or_expired_window(period):
    with pytest.raises(AgentError, match="INVALID_ANALYSIS_RANGE"):
        windows.parse(period, END)


def test_scope_is_not_silently_broadened_and_task_uses_receipts():
    with TestClient(build_app(Settings()), headers={"Authorization": "Bearer demo"}) as c:

        def ask(message, **kw):
            addr = (
                c.post("/api/agent/runs", json={"message": message, **kw})
                .raise_for_status()
                .headers["location"]
            )
            assert c.get(addr + "/events").text.count("event:DONE") == 1
            snap = c.get(addr).json()
            if snap["status"] != "SUCCEEDED":
                assert not snap["answer"]
                return snap, None
            eid = snap["answer"]["evidenceIds"][0]
            return snap, c.get(addr + "/evidence/" + eid).raise_for_status().json()

        missing, _ = ask("最近三天有多少条弹幕？")
        assert missing["status"] == "NEEDS_INPUT"
        result, ev = ask("1001", sessionId=missing["sessionId"], replyToRunId=missing["runId"])
        data = ev["analysis"]
        scope = data["query"]
        assert datetime.fromisoformat(scope["end"]) - datetime.fromisoformat(scope["start"]) == timedelta(
            days=3
        )
        assert (
            data["uniqueSenders"] == 35
            and data["totalMessages"] == sum(x["count"] for x in data["buckets"]) == 120
        )
        spec = result["task"]["specification"]
        assert spec["type"] == "danmaku.overview" and spec["conditions"]["start"] == scope["start"]
        bad, _ = ask("查询直播间1001过去31天的弹幕数")
        assert bad["status"] == "NEEDS_INPUT"
        all_time, ev = ask("查询直播间1001全部留存弹幕")
        assert (
            ev["analysis"]["query"]["start"] == "1970-01-01T00:00:00"
            and "全部留存" in all_time["answer"]["text"]
        )
        d = datetime.now(SHANGHAI).date() - timedelta(days=1)
        _, ev = ask(f"查询视频1001在{d.year}年{d.month}月{d.day}日的弹幕数")
        assert ev["data"]["date"] == str(d)
        video, ev = ask("分析视频1001第2秒到第6秒的画面")
        spec = video["task"]["specification"]
        assert spec["type"] == "video.content"
        assert spec["conditions"] == {"video_id": 1001, "start_ms": 2000, "end_ms": 6000}


def test_aggregate_evidence_rejects_wrong_totals_and_never_exposes_raw_profiles():
    scope = {"videoId": 1001, "start": "2026-01-01T00:00:00", "end": "2026-01-01T00:00:03"}
    buckets = [dict(index=i, count=str(int(i < 3))) for i in range(12)]
    valid = dict(
        query=scope,
        buckets=buckets,
        totalMessages="3",
        uniqueSenders="2",
        demo=False,
        audience={"interactions": [{"nickname": "PRIVATE"}]},
        source="mysql:bullet:danmaku-retained-v1",
        dataAsOf="2026-01-03T00:00:00Z",
    )
    receipt = query.dataset(valid, scope, False)
    assert receipt["uniqueSenders"] == 2 and "PRIVATE" not in str(receipt)
    for change in (
        dict(query={**scope, "videoId": "1002"}),
        dict(totalMessages=2),
        dict(uniqueSenders=5),
        dict(uniqueSenders=False),
        dict(buckets=buckets[::-1]),
        dict(buckets=buckets[:3]),
        dict(buckets=[*buckets[:-1], dict(index=11, count=1)], totalMessages=4),
    ):
        with pytest.raises(AgentError, match="INVALID_EVIDENCE"):
            query.dataset({**valid, **change}, scope, False)
