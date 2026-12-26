"""Answer notes use checked evidence fields, never answer or report text."""

import pytest
from test_history import completed
from test_history import svc as svc

from echoagent.evidence_presentation import notes

AT = "2026-12-26T10:20:30.000123+08:00"
READ = "2026-12-27T10:20:30Z"
PRIVATE = "不应出现在提示中的用户原文"


def metric(day):
    return dict(
        videoId=1001,
        date=day,
        timezone="Asia/Shanghai",
        dataAsOf=AT,
        source="mysql:bullet:retained-persisted-v1",
        demo=False,
    )


def test_days_remain_in_evidence_order_and_synthetic_data_has_no_persistence_claim():
    a = metric("2026-12-25")
    b = metric("2026-12-24")
    result = notes([dict(data=a), dict(data=b)])
    assert [n["label"] for n in result] == ["视频1001 · 2026-12-25", "视频1001 · 2026-12-24"]
    for note in result:
        assert set(note) == {"label", "text", "updatedAt", "timezone"}
        assert note["updatedAt"] == AT and note["timezone"] == "Asia/Shanghai"
        assert "不含已删除记录" in note["text"]
    assert notes([dict(data={**a, "demo": True}), dict(data={**b, "source": "synthetic-fixture"})]) == []


@pytest.mark.parametrize(
    "field,invalid",
    [
        ("videoId", PRIVATE),
        ("date", PRIVATE),
        ("date", "2026-02-29"),
        ("dataAsOf", None),
        ("dataAsOf", "2026-12-26T00:00:00"),
        ("dataAsOf", AT + PRIVATE),
        ("timezone", PRIVATE),
    ],
)
def test_invalid_metadata_cannot_enter_finished_answer(field, invalid):
    assert notes([dict(data={**metric("2026-01-31"), field: invalid})]) == []


@pytest.mark.parametrize(
    "mode,required",
    [("DIRECT_LLM", "模型"), ("REPRESENTATIVE_LLM", "代表材料"), ("RULE", "固定快照"), (PRIVATE, "固定快照")],
)
def test_feedback_uses_known_method_and_coverage_only(mode, required):
    facts = dict(
        request=dict(videoId=1001),
        method=dict(analysis_mode=mode),
        dataAsOf=AT,
        summary=PRIVATE,
        topics=[dict(title=PRIVATE)],
        scope=dict(grounding="VIDEO_GROUNDED"),
    )
    [note] = notes([dict(feedback=facts)])
    assert note["updatedAt"] == AT and note["label"] == "视频1001 · 反馈分析"
    assert PRIVATE not in str(note) and required in note["text"]
    assert "视频采样" in note["text"]
    if mode in ("RULE", PRIVATE):
        assert "模型" not in note["text"]
    assert not notes([dict(feedback={**facts, "status": "NO_FEEDBACK"})])


def test_historical_snapshot_time_and_report_read_time_are_distinct():
    page = dict(request=dict(videoId=1001), data_as_of=AT, historical=True, content=PRIVATE)
    report = dict(operation="read_report", readAt=READ, data=page)
    first, second = notes([dict(feedback=page), dict(lookup=report)])
    assert first["updatedAt"] == AT and second["updatedAt"] == READ
    assert "原快照" in first["text"] and "原报告" in second["text"]
    assert PRIVATE not in str([first, second])
    assert not notes([dict(lookup=dict(operation="read_report", data=page))])


def test_lookup_only_describes_actual_search_receipts():
    lookup = dict(operation="search_my_videos", readAt=READ, data=dict(title=PRIVATE))
    [note] = notes([dict(lookup=lookup)])
    assert note["label"] == "作者视频候选" and note["updatedAt"] == READ
    assert PRIVATE not in str(note) and "未读取视频内容" in note["text"]
    assert not notes([dict(lookup={**lookup, "operation": PRIVATE}), {"analysis": {"dataAsOf": AT}}])


def test_opening_frame_is_not_silence_or_a_whole_clip():
    facts = dict(startMs=0, endMs=1, sampledAtMs=[0], transcript="", analyzedAt=AT)
    [note] = notes([dict(videoContent=facts)])
    assert "0.0–0.001 秒" in note["text"] and "仅采样1帧" in note["text"]
    assert "没有音轨" not in note["text"] and "仅依据画面" in note["text"]


@pytest.mark.parametrize("precision", ["CLIP", "SEGMENT"])
def test_transcript_and_video_preserve_only_interval_and_precision(precision):
    bounds = dict(startMs=1234, endMs=7567)
    audio = dict(
        requested=bounds,
        readAt=READ,
        missingRanges=[bounds],
        status="PARTIAL",
        fragments=[dict(precision=precision, text=PRIVATE)],
    )
    video = dict(
        **bounds,
        sampledAtMs=[1250, 7300],
        transcript=PRIVATE,
        transcriptPrecision=precision,
        analyzedAt=AT,
        summary=PRIVATE,
    )
    first, second = notes([dict(transcript=audio), dict(videoContent=video)])
    assert first["label"] == "音频转写" and second["label"] == "画面分析"
    assert first["updatedAt"] == READ and second["updatedAt"] == AT
    assert "部分范围" in first["text"] and "仅采样2帧" in second["text"]
    for note in first, second:
        assert "1.234–7.567 秒" in note["text"] and PRIVATE not in str(note)
        assert ("逐句" in note["text"]) == (precision == "CLIP")


def test_no_audio_and_no_transcript_do_not_infer_one_another():
    audio = dict(requested=dict(startMs=0, endMs=5000), fragments=[], readAt=READ)
    no_track, missing = notes(
        [dict(transcript=dict(audio, status=status)) for status in ("NO_AUDIO_TRACK", "NOT_READY")]
    )
    assert "没有音轨" in no_track["text"] and "音轨" not in missing["text"]
    assert "暂无可核实" in missing["text"]
    assert not notes([dict(videoContent=dict(startMs=0, endMs=1, sampledAtMs=[0]))])


async def test_delivered_notes_are_bound_to_checked_receipts_and_replay(svc):
    actor = await svc.bridge.principal("demo")
    for message, label in [
        ("给视频1001生成观众反馈报告", "视频1001 · 反馈分析"),
        ("分析视频1001的画面", "画面分析"),
    ]:
        row = await completed(svc, actor, message)
        snap = row["snapshot"]
        [note] = snap["answer"]["dataNotes"]
        assert note["label"] == label
        assert [note] == notes(row["evidence"])
        assert (await svc.owned(actor, snap["runId"]))["answer"]["dataNotes"] == [note]
