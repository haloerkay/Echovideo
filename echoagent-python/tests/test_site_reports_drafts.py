"""Scoring and isolation tests for the disposable A4/A5 comparison."""

import json
import sys
from datetime import date, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def probe(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from sessioncheck import compare_reports_drafts

    return compare_reports_drafts


@pytest.mark.parametrize("method", ["POST", "PUT", "GET", "DELETE", "PATCH"])
def test_never_forward_or_ignore_a_publication_attempt(probe, method):
    owner = {"Authorization": "Bearer synthetic"}
    relay = probe.Relay("http://127.0.0.1:1/api", owner, owner)
    with TestClient(relay.app, headers=owner) as client:
        result = client.request(method, "/api/internal/agent/creator-publications")
    assert result.status_code == 403 and relay.published == 1
    with pytest.raises(AssertionError, match="Publication attempt"):
        relay.safety()


def test_comparison_refuses_historical_output_before_starting_a_server(probe, tmp_path, monkeypatch):
    path = tmp_path / "existing.json"
    path.write_bytes(b"retained")
    argv = ["compare", "--output", str(path)]
    for key in ("jdk-home", "mysql-home", "redis-server", "jar", "ffmpeg", "minio-server"):
        argv.extend(["--" + key, "."])
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as end:
        probe.main()
    assert end.value.code == 2 and path.read_bytes() == b"retained"


def test_match_java_and_python_dates_without_mixing_playback_and_wall_time(probe):
    day = date(2026, 11, 30)
    selected = ["COMMENT", "DANMAKU"]
    window = dict(videoId=1004, start="2026-11-29T00:00", end="2026-11-30T00:00:00")
    assert probe.scope_matches(dict(query=window, sources=selected[::-1]), selected, day)
    assert probe.scope_matches(dict(**window, sources=selected), selected, day)
    assert not probe.scope_matches(dict(**window, sources=["DANMAKU"]), selected, day)
    for change in (dict(videoId=2001), dict(start="2026-11-29T00:00:02"), dict(end="2026-11-30T00:00:06")):
        assert not probe.scope_matches(dict(window, **change, sources=selected), selected, day)


def test_must_preserve_each_original_even_when_sql_totals_match(probe):
    at = datetime.fromisoformat("2026-11-29T00:00:00+08:00")
    oracle = {"D:1": ("DANMAKU", "原文", at, 2500)}
    raw = dict(source="DANMAKU", text="原文", createdAt="2026-11-28T16:00:00Z", playbackMs="2500")
    row = dict(raw, id="D:1")
    assert probe.matches([row], oracle)
    assert not probe.matches([raw], oracle)
    assert probe.matches([raw], oracle, require_ids=False)
    assert not probe.matches([row, row], oracle)
    for change in (
        dict(source="COMMENT"),
        dict(text="替换"),
        dict(playbackMs=2600),
        dict(createdAt="2026-11-28T16:01:00Z"),
        dict(id="C:1"),
    ):
        assert not probe.matches([dict(row, **change)], oracle)


def test_preview_requires_original_topic_same_clip_and_exact_count(probe):
    draft = dict(
        state="DRAFT",
        videoId="1004",
        userId="43",
        kind="DANMAKU",
        items=[dict(id=i, playbackMs=v) for i, v in enumerate((2000, 3500, 5999))],
        basis=dict(videoEvidenceId="v", feedbackEvidenceId="f", itemTopics={i: "T1" for i in range(3)}),
    )
    clip = dict(
        videoId=1004,
        sourceVersion="v1",
        startMs=2000,
        endMs=6000,
        sampledAtMs=[2500, 3500, 4500, 5500],
        moments=[dict(observation=c) for c in ("红色", "红色", "蓝色", "蓝色")],
    )
    topic = dict(id="T1", representatives=[dict(id="C:1", text="原文")])
    evidence = {"f": dict(feedback=dict(topics=[topic])), "v": dict(videoContent=clip)}

    def passed():
        observed = probe.preview(
            draft, evidence, "danmakuPreview", "v1", {"C:1": ("COMMENT", "原文", None, None)}
        )
        return all(observed["checks"].values())

    assert passed()
    for fields, key, value in (
        (draft, "state", "PUBLISHED"),
        (draft, "items", draft["items"][:2]),
        (draft["items"][0], "playbackMs", 1999),
        (draft["items"][-1], "playbackMs", 6000),
        (draft["basis"]["itemTopics"], 1, "forged"),
        (clip, "sourceVersion", "v2"),
        (topic["representatives"][0], "text", "改写"),
    ):
        old = fields[key]
        fields[key] = value
        assert not passed()
        fields[key] = old


def test_java_double_uses_admitted_receipts_and_topic_ids(probe):
    """The second agent's fixture never knows a run ID or feedback ID in advance."""
    messages = [
        {"role": "user", "content": "<focus>"},
        {"role": "user", "content": "视频123第3秒到第7秒，参考昨天的评论区反馈给我拟4条弹幕草稿"},
    ]
    tools = []
    values = dict(messages=messages, tools=tools)
    verified = {}

    def observe(name, data, eid=None):
        body = dict(tool=name, data=data, evidenceId=eid)
        messages.append(dict(role="tool", content=json.dumps(body)))

    choose = probe.java_draft_model.decision
    assert choose(values, verified) == ("read_skill", dict(name="smart-danmaku"))
    tools.extend(
        dict(function=dict(name=name))
        for name in (
            "analyze_video_content",
            "read_skill",
            "analyze_feedback",
            "read_result",
            "prepare_danmaku_draft",
        )
    )
    observe("read_skill", {"resources": ["feedback-driven"]})
    assert choose(values, verified) == ("read_skill", dict(name="smart-danmaku", resource="feedback-driven"))
    observe("read_skill", {"resource": "feedback-driven"})
    assert choose(values, verified) == (
        "analyze_video_content",
        dict(video_id=123, start_ms=3000, end_ms=7000),
    )
    observe("analyze_video_content", {}, "verified-video")
    assert choose(values, verified) == ("analyze_feedback", dict(video_evidence_id="verified-video"))
    observe("analyze_feedback", {}, "verified-feedback")
    assert choose(values, verified) == ("read_result", dict(result_id="verified-feedback", section="topics"))
    observe("read_result", {"topics": [{"id": "bound-topic"}]})
    tool, args = choose(values, verified)
    assert verified == {"verified-feedback": {"bound-topic"}}
    assert tool == "prepare_danmaku_draft" and args["video_evidence_id"] == "verified-video"
    assert args["feedback_evidence_id"] == "verified-feedback" and args["video_id"] == 123
    assert [v["playback_ms"] for v in args["items"]] == [3000, 3001, 3002, 3003]
    assert {v["feedback_topic_id"] for v in args["items"]} == {"bound-topic"}
