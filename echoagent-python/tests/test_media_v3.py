"""V3 text-source/visual consent and versioned, transcript-only execution."""

from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from test_autonomous_v1 import run
from test_autonomous_v2 import agent as agent
from test_autonomous_v2 import ask, no_output
from test_autonomous_v2 import fake as fake
from test_plan_proposal import payload

from echoagent.business import SHANGHAI
from echoagent.contracts import AgentError
from echoagent.feedback import scope
from echoagent.video import chat, transcripts
from echoagent.video.bridge import video


def delivered(row, intent):
    assert row["snapshot"]["status"] == "SUCCEEDED", (row["snapshot"].get("errorCode"), row.get("planning"))
    assert row["planning"] == dict(mode="autonomous", intent=intent, reason=None)
    assert row["snapshot"]["preparationCalls"] == 1
    assert row["snapshot"]["answer"]["evidenceIds"] == [row["evidence"][0]["id"]]
    return row["evidence"][0]


@pytest.mark.parametrize(
    ("sources", "expected"),
    [
        ("只看评论", ["COMMENT"]),
        ("仅用评论和弹幕", ["COMMENT", "DANMAKU"]),
        ("只看弹幕", ["DANMAKU"]),
        ("排除评论", ["DANMAKU"]),
        ("排除弹幕", ["COMMENT"]),
    ],
)
async def test_source_choice_and_visual_supplement_are_independent(agent, sources, expected):
    svc, p, _ = agent
    message = f"视频1001前天的反馈，{sources}，结合第2秒至第6秒的画面做反馈报告"
    row = await ask(agent, "report", message)
    facts = delivered(row, "report")["feedback"]
    job = await svc.store.get(p.owner, "feedback_jobs", row["snapshot"]["runId"])
    req = facts["request"]
    assert req == job["manifest"]["request"] == job["request"]
    assert req["sources"] == expected
    today = datetime.fromisoformat(row["snapshot"]["createdAt"]).astimezone(SHANGHAI).date()
    assert [req["start"], req["end"]] == [f"{today - timedelta(days=n)}T00:00:00" for n in (2, 1)]
    assert job["video_interval"] == [2000, 6000]
    assert job["video"]["sourceVersion"] == job["required_version"]
    assert job["include_visual"] and job["require_visual"]
    assert row["tools"].count("analyze_video_content") == 1


@pytest.mark.parametrize(
    ("source", "selected"),
    [("仅看评论", "COMMENT"), ("只看弹幕", "DANMAKU"), ("排除评论", "DANMAKU")],
)
async def test_source_and_supplement_without_a_report(agent, source, selected):
    row = await ask(agent, "feedback", f"视频1001，{source}，结合2秒到6秒的画面")
    facts = delivered(row, "feedback")["feedback"]
    assert facts["request"]["sources"] == [selected]
    assert "analyze_video_content" in row["tools"] and "analyze_feedback" in row["tools"]
    assert not any("report" in name for name in row["tools"])


@pytest.mark.parametrize(
    ("intent", "message"),
    [
        ("feedback", "视频1001昨天的弹幕数，结合2秒到6秒的画面"),
        ("draft", "视频1001仅文字，结合第2秒到第6秒的画面给我拟两条弹幕草稿"),
        ("video", "视频1001只看文字，结合第2秒到第6秒画面"),
    ],
)
async def test_other_intents_cannot_override_exclusions_or_switch_a_count_to_feedback(agent, intent, message):
    row = await ask(agent, intent, message)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not agent[2].calls
    await no_output(agent)


@pytest.mark.parametrize(
    "prohibit",
    [
        "不看画面",
        "不要读取画面",
        "排除画面",
        "仅文字",
        "只看文字",
        "仅用纯文本",
        "画面不要看",
        "只看弹幕",
        "排除评论",
        "同时参考弹幕",
    ],
)
async def test_visual_or_text_conflict_stops_before_read(agent, monkeypatch, prohibit):
    svc, _, provider = agent
    media = video(svc)
    source, sample = AsyncMock(), AsyncMock()
    monkeypatch.setattr(media, "source", source)
    monkeypatch.setattr(media, "sample", sample)
    message = f"给视频1001做反馈报告，仅看评论，{prohibit}，结合第2秒至第6秒画面"
    row = await ask(agent, "report", message)
    assert row["snapshot"]["status"] == "NEEDS_INPUT"
    assert not provider.calls and not row.get("toolSpans")
    source.assert_not_awaited()
    sample.assert_not_awaited()
    await no_output(agent)


def test_legacy_conflict_preserved_and_quoted_request_never_grants_vision():
    request = "仅用前天发送的评论和弹幕，并结合第2秒到第7秒画面"
    assert scope.parse(request).conflict
    result = scope.parse(request, orthogonal=True)
    assert result.sources == ("COMMENT", "DANMAKU") and result.visual and not result.conflict
    for message in ("只看评论，包含“结合画面”", "仅看评论，观众吐槽画面不清楚"):
        selected = scope.parse(message, orthogonal=True)
        assert selected.sources == ("COMMENT",) and selected.visual is False


@pytest.mark.parametrize(
    ("prompt", "bounds", "count"),
    [
        ("读视频1001全片语音转写", (0, 75000), 3),
        ("只读视频1001整段转写，别分析画面", (0, 75000), 3),
        ("找视频1001第三十秒至第六十秒的转写", (30000, 60000), 1),
        # Reclassify the original v2 fallback example under v3's live-source binding.
        ("请查看视频1001第2秒到第6秒的转写", (2000, 6000), 0),
        ("视频1001，查第2秒到第8秒的转写原文", (2000, 8000), 0),
        ("视频1001第1.05秒到第1.55秒的转写", (1050, 1550), 0),
    ],
)
async def test_published_transcript_reads_only_verified_complete_clips(
    agent, monkeypatch, prompt, bounds, count
):
    svc, p, provider = agent
    media = video(svc)
    sample = AsyncMock()
    monkeypatch.setattr(media, "sample", sample)
    row = await ask(agent, "transcript", prompt)
    facts = delivered(row, "transcript")["transcript"]
    assert facts["kind"] == "audio-transcript-v1" and facts["context"]["domain"] == "public"
    assert facts["context"]["sourceVersion"] == (await media.source(p, "1001"))["sourceVersion"]
    assert facts["requested"] == {"startMs": bounds[0], "endMs": bounds[1]}
    assert len(facts["fragments"]) == count
    for item in facts["fragments"]:
        assert item["citationId"].startswith("ts:")
        assert bounds[0] <= item["startMs"] < item["endMs"] <= bounds[1]
        assert item["text"] in row["snapshot"]["answer"]["text"]
    if not count:
        assert "无法确认对白" in row["snapshot"]["answer"]["text"] and facts["missingRanges"]
    assert provider.calls == [("read_skill", {"name": "video-content"}), ("read_video_transcript", {})]
    assert provider.offered <= {"read_skill", "read_video_transcript", "ask_clarification"}
    sample.assert_not_awaited()


@pytest.mark.parametrize(
    ("prompt", "limits"), [("全片语音转写", (0, 31000)), ("第8秒至第13秒的转写", (8000, 13000))]
)
async def test_silent_source_only_permits_an_owner_track_status_check(agent, monkeypatch, prompt, limits):
    svc, p, _ = agent
    media = video(svc)
    with pytest.raises(AgentError, match="FORBIDDEN"):
        await media.identity(p, "1002")
    read, identity, sample = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(media, "identity", identity)
    monkeypatch.setattr(media, "sample", sample)
    monkeypatch.setattr(chat, "read", read)
    row = await ask(agent, "transcript", "查看视频1002" + prompt)
    facts = delivered(row, "transcript")["transcript"]
    assert facts["kind"] == "transcript-availability-v1" and facts["status"] == "NO_AUDIO_TRACK"
    assert facts["context"]["sourceVersion"] == (await media.source(p, "1002"))["sourceVersion"]
    assert facts["context"]["domain"] == "owner" and row["meta"]["readable"] is False
    assert facts["requested"] == dict(startMs=limits[0], endMs=limits[1])
    assert "没有音轨" in row["snapshot"]["answer"]["text"] and not facts["fragments"]
    other = await svc.bridge.principal("other")
    with pytest.raises(AgentError, match="FORBIDDEN"):
        await svc.check_meta(other, row["meta"])
    for mock in (sample, read, identity):
        mock.assert_not_awaited()


async def test_current_transcript_never_reads_past_cursor(agent):
    svc, p, _ = agent
    source = await video(svc).source(p, "1001")
    ctx = dict(videoId="1001", playbackMs=75000, sourceVersion=source["sourceVersion"])
    row = await ask(agent, "transcript", "读当前播放位置的转写", context=ctx)
    facts = delivered(row, "transcript")["transcript"]
    assert facts["context"]["mode"] == "CURRENT"
    assert facts["requested"] == {"startMs": 15000, "endMs": 75000}
    assert all(f["endMs"] <= ctx["playbackMs"] for f in facts["fragments"])


@pytest.mark.parametrize(
    "message",
    [
        "读视频1001的转写",
        "读视频1001第2秒到第76秒的语音转写",
        "视频1001第1秒到第302秒的转写",
        "视频1001第9秒到第9秒转写",
        "视频1001第10秒至第5秒的转写",
        "视频1001全片第10秒到第20秒的转写",
        "视频1001第1秒到第5秒及第9秒到第20秒的转写",
        "不要读视频1001全片的转写",
        "视频1001全片不要转写",
        "视频1001第2秒到第8秒的转写和画面",
        "只读视频1001全片的画面字幕",
        "视频1001全片不要看画面字幕",
    ],
)
async def test_unbound_or_unrequested_transcript_never_reaches_tool(agent, monkeypatch, message):
    read = AsyncMock()
    monkeypatch.setattr(chat, "read", read)
    row = await ask(agent, "transcript", message)
    assert row["snapshot"]["status"] == "NEEDS_INPUT", row.get("planning")
    assert not agent[2].calls and not row["evidence"]
    read.assert_not_awaited()


@pytest.mark.parametrize(
    "fault",
    ["missing_source", "unversioned_cursor", "over_duration", "long", "disabled", "forbidden", "changed"],
)
async def test_transcript_preflight_enforces_source_and_permission(agent, monkeypatch, fault):
    svc, p, provider = agent
    media = video(svc)
    source = await media.source(p, "1001")
    ctx = dict(videoId="1001", sourceVersion=source["sourceVersion"])
    prompt = "读取视频1001全片转写"
    if fault == "missing_source":
        source.pop("sourceVersion")
        monkeypatch.setattr(media, "source", AsyncMock(return_value=source))
    elif fault in {"over_duration", "unversioned_cursor"}:
        prompt = "查当前播放位置的转写"
        ctx["playbackMs"] = 76000
        if fault == "unversioned_cursor":
            ctx["playbackMs"] = 19000
            ctx.pop("sourceVersion")
    elif fault == "long":
        source["durationMs"] = 300001
        monkeypatch.setattr(media, "source", AsyncMock(return_value=source))
    elif fault == "disabled":
        media.transcript_chat = False
    elif fault == "forbidden":
        monkeypatch.setattr(media, "identity", AsyncMock(side_effect=AgentError("FORBIDDEN", 403)))
    elif fault == "changed":
        ctx["sourceVersion"] = "c" * 64
    row = await ask(agent, "transcript", prompt, context=ctx)
    expected = {
        "disabled": "VIDEO_CONTENT_UNAVAILABLE",
        "forbidden": "FORBIDDEN",
        "changed": "VIDEO_VERSION_CHANGED",
    }
    if fault in expected:
        assert row["snapshot"]["errorCode"] == expected[fault]
    else:
        assert row["snapshot"]["status"] == "NEEDS_INPUT", row.get("planning")
    assert not provider.calls and not row["evidence"]


async def test_300_second_boundary_is_inclusive(agent, monkeypatch):
    svc, p, _ = agent
    media = video(svc)
    source = await media.source(p, "1001")
    source["durationMs"] = 300000
    monkeypatch.setattr(media, "_demo_source", lambda viewer, vid: source)
    monkeypatch.setattr(transcripts, "demo_fixtures", lambda *_: {})
    row = await ask(agent, "transcript", "读视频1001第0秒到第300秒的转写")
    facts = delivered(row, "transcript")["transcript"]
    assert facts["requested"] == dict(startMs=0, endMs=300000)
    assert facts["status"] == "NOT_READY" and not facts["fragments"]


async def test_public_transcript_with_non_owner_read_access(agent):
    row = await ask(agent, "transcript", "查看视频2001全片的语音转写")
    facts = delivered(row, "transcript")["transcript"]
    assert facts["context"]["videoId"] == "2001"
    assert facts["context"]["domain"] == "public" and row["meta"]["readable"] is True
    assert not facts["fragments"] and "无法确认对白" in row["snapshot"]["answer"]["text"]


@pytest.mark.parametrize("fault", ["epoch", "citation", "bounds", "injected_text", "forged_link"])
async def test_transcript_rechecks_epoch_citations_and_original_request(agent, monkeypatch, fault):
    svc, _, _ = agent
    media = video(svc)
    if fault == "epoch":
        identity = media.identity
        calls = 0

        async def changed(*args):
            nonlocal calls
            data = await identity(*args)
            calls += 1
            if calls > 1:
                data["asset"]["revocationEpoch"] += 1
            return data

        monkeypatch.setattr(media, "identity", changed)
    elif fault == "citation":
        original = chat.read

        async def altered(*args):
            data = await original(*args)
            if len(args) == 5:
                data["text"] = "forged"
            return data

        monkeypatch.setattr(chat, "read", altered)
    else:
        answer = chat.transcript_answer

        async def wrong(*args):
            result = await answer(*args)
            facts = result.evidence[0]["transcript"]
            if fault == "bounds":
                facts["context"]["startMs"] += 1
            elif fault == "injected_text":
                result.text += "虚构对白"
            else:
                facts["fragments"][0]["citationId"] = "ts:forged"
            return result

        monkeypatch.setattr(chat, "transcript_answer", wrong)
    row = await ask(agent, "transcript", "提取视频1001全片的语音转写")
    expected = "VIDEO_VERSION_CHANGED" if fault in {"epoch", "citation"} else "INVALID_EVIDENCE"
    assert row["snapshot"]["errorCode"] == expected
    assert not row["snapshot"].get("answer") and not row["evidence"]


@pytest.mark.parametrize("fault", ["text", "fragments", "domain", "source_version"])
async def test_unavailable_receipt_cannot_authenticate_dialogue_or_a_public_grant(agent, monkeypatch, fault):
    original = chat.silent_source_answer

    async def forged(*args):
        result = await original(*args)
        facts = result.evidence[0]["transcript"]
        if fault == "text":
            result.text = "编造的台词"
        elif fault == "fragments":
            facts["fragments"].append({"text": "字幕"})
        elif fault == "domain":
            facts["context"]["domain"] = "public"
        else:
            facts["context"]["sourceVersion"] = "a" * 64
        return result

    monkeypatch.setattr(chat, "silent_source_answer", forged)
    row = await ask(agent, "transcript", "视频1002全片的转写")
    assert row["snapshot"]["errorCode"] == "INVALID_EVIDENCE"
    assert not row["snapshot"].get("answer") and not row["evidence"]


@pytest.mark.parametrize(("vid", "status"), [("1001", "READY"), ("1002", "NO_AUDIO_TRACK")])
async def test_paired_transcript_and_frames_retain_separate_bound_receipts(agent, vid, status):
    _, _, provider = agent
    provider.plan = payload("transcript", "video")
    row = await run(agent, f"提取视频{vid}第0秒到第30秒的转写和画面")
    assert row["snapshot"]["status"] == "SUCCEEDED", (row.get("planning"), row["snapshot"].get("errorCode"))
    assert row["compound"]["completed"] == ["transcript", "video"]
    speech, picture = row["evidence"]
    assert speech["id"] != picture["id"]
    assert speech["transcript"]["status"] == status
    for key in ("sourceVersion", "startMs", "endMs"):
        assert speech["transcript"]["context"][key] == picture["videoContent"][key]
    assert [name for name, _ in provider.calls if name != "read_skill"] == [
        "read_video_transcript",
        "analyze_video_content",
    ]


async def test_stale_public_identity_cannot_hide_a_changed_media_source(agent, monkeypatch):
    svc, _, provider = agent
    media = video(svc)
    source = media.source
    calls = 0

    async def replaced(*args):
        nonlocal calls
        result = await source(*args)
        calls += 1
        if calls > 1:
            result["sourceVersion"] = "b" * 64
        return result

    monkeypatch.setattr(media, "source", replaced)
    row = await ask(agent, "transcript", "查看视频1001第1秒到第10秒的转写")
    assert row["snapshot"]["errorCode"] == "VIDEO_VERSION_CHANGED"
    assert not provider.calls and not row["evidence"]
