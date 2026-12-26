"""Engineering checks for FeedbackPlaybackTrend, ReportWriting and their authorized output."""

import base64
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from test_feedback_v2_vectors import make
from test_feedback_v3_retrieval import bullet
from test_feedback_workflow import client, run

from echoagent.contracts import AgentError
from echoagent.feedback import editorial, workflow
from echoagent.feedback.materials import Materials
from echoagent.feedback.pictures import attach_pictures
from echoagent.feedback.reports import build_report, playback, playback_text, render
from echoagent.feedback.snapshot import Receipt, compact, counts
from echoagent.feedback.stages import WRITE, review


def test_known_clip_excludes_the_right_endpoint_and_clamps_final_bin():
    rows = [bullet(i + 1, at) for i, at in enumerate((0, None, 12020, 13020, 13420, 13421))]
    rows.append(make(7))
    trend = playback(rows, {"video_interval": [12020, 13421]}, expected=6)
    assert trend == dict(startMs=12020, endMs=13421, bucketMs=1000, counts=[1, 2], omitted=3, knownRange=True)
    text = playback_text(trend)
    assert "13.02～13.421 秒" in text and "位置未知或范围外 3 条" in text
    assert "14.02" not in text


@pytest.mark.parametrize("source", [None, 2**63 - 1])
def test_no_locations_does_not_claim_a_peak(source):
    rows = [bullet(1, source)]
    trend = playback(rows)
    assert trend["endMs"] == 1 and trend["omitted"] == 1 and not trend["counts"]
    trend = playback(rows, {"video": {"startMs": 12000, "endMs": 22000}})
    assert trend["counts"] == [0] * 10 and trend["knownRange"]
    assert "无法定位弹幕高峰" in playback_text(trend)
    assert "最密集的播放区间" not in playback_text(trend)


@pytest.mark.parametrize("bad", [[2, 1], [True, 4000], [-1, 2000], [12], [0, 2**63]])
def test_reject_invalid_frozen_ranges(bad):
    with pytest.raises(AgentError, match="INVALID_EVIDENCE"):
        playback([], {"video_interval": bad})


def test_long_video_keeps_millisecond_precision_in_last_partial_bin():
    interval = (1_200_901, 1_200_902)
    trend = playback([bullet(1, interval[0])], {"video_interval": interval})
    assert "1200.901～1200.902" in playback_text(trend)


def test_last_record_is_not_a_known_video_duration():
    trend = playback([bullet(1, 17000)])
    assert not trend["knownRange"] and trend["endMs"] == 17001
    text = playback_text(trend)
    assert "17～18 秒分组" in text and "最后一条记录在 17 秒" in text and "未取得视频时长" in text


def test_conflicting_evidence_or_wrong_population_is_not_rendered():
    with pytest.raises(AgentError, match="INVALID_EVIDENCE"):
        playback([], {"video_interval": [0, 1], "video": {"startMs": 1, "endMs": 2}})
    with pytest.raises(AgentError, match="INVALID_EVIDENCE"):
        playback([bullet(1, None)], expected=0)


async def test_http_report_uses_playback_range_without_dropping_text_evidence():
    async with client() as (http, svc):
        snap = await run(http, svc, "给视频1001结合0分12秒到0分22秒的画面生成观众反馈报告")
        assert snap["status"] == "SUCCEEDED"
        url = f"/api/agent/runs/{snap['runId']}"
        aid = (await http.get(url + "/artifacts")).json()[0]["id"]
        path = url + "/reports/" + aid
        data = (await http.get(path + "/json")).json()
        trend = data["playback"]
        assert (trend["startMs"], trend["endMs"], trend["knownRange"]) == (12000, 22000, True)
        assert trend["counts"][3] == 2 and sum(trend["counts"]) == trend["omitted"] == 2
        assert len(data["originalSearchPool"]) == 8
        assert "15～16 秒" in (await http.get(path)).text


@pytest.mark.parametrize("missing", [True, False])
async def test_chat_timeline_counts_unknown_positions_separately(monkeypatch, missing):
    job = {
        "request": {"sources": ["DANMAKU"], "start": "WallA", "end": "WallB"},
        "video_interval": [12000, 22000],
    }
    rows = [bullet(1, 13000), bullet(2, 23000), bullet(3, None)]

    async def snapshot(*args):
        return rows, SimpleNamespace(counts=counts(rows))

    monkeypatch.setattr(workflow, "prepare_snapshot", snapshot)
    monkeypatch.setattr(workflow, "_result", lambda job, text, facts, tools: (text, facts))
    task = SimpleNamespace(reply_to=None)
    message = "弹幕有多少条缺少播放位置" if missing else "弹幕最密集的片段"
    text, facts = await workflow._process(None, task, job, message)
    if missing:
        assert facts == {"unknownPosition": 1} and "1 条" in text
    else:
        assert "WallA" in text and "13～14 秒" in text and facts["playback"]["omitted"] == 2


async def test_peak_picture_uses_shifted_bins_and_short_last_bin(monkeypatch):
    from echoagent import video

    def frame(time):
        return {"atMs": time, "jpegBase64": base64.b64encode(bytes.fromhex("ffd8ffd9")).decode()}

    async def pictures(svc, p, video, positions):
        return {"thumbnails": [frame(at) for at in video["sampledAtMs"]], "exactFrames": {}}

    monkeypatch.setattr(video, "report_pictures", pictures)
    clip = {"startMs": 12300, "endMs": 13500, "sampledAtMs": [12400, 13390, 13490, 13500]}
    trend = playback([bullet(1, 13450)], {"video": clip})
    report = {"videoDetails": clip, "topics": [], "playback": trend}
    await attach_pictures(None, None, report)
    assert report["videoDetails"]["peakFrames"] == [frame(13390)]


class Stage:
    def __init__(self):
        self.rows = [make(1, text="请问字幕能调大吗"), make(2, text="希望能调大音量")]
        self.materials = Materials(self.rows)
        self.items = self.materials.projection()[1]
        self.comparison = "00:13 字幕 <小>"
        self.job = {
            "mode": "DIRECT_LLM",
            "demo": True,
            "request": {"sources": ["COMMENT"], "start": "a", "end": "b", "videoId": 1},
            "video": {
                "startMs": 12000,
                "endMs": 14000,
                "sampledAtMs": [12300, 13000],
                "moments": [
                    {"atMs": 13000, "observation": "字幕 <小>"},
                    {"atMs": 12300, "observation": "镜头切换"},
                    {"atMs": 12600, "observation": "无来源"},
                ],
                "coverage": "抽样",
                "summary": "屏幕文字",
                "transcript": "不得外发",
            },
        }
        self.topic = dict(title="字幕", members=["C:1"], representativeIds=["C:1"], frameMs=[13000])
        self.draft = {
            "id": "T1",
            "observation": "有人询问字号",
            "recommendation": "核对画面",
            "replyDraft": "谢谢建议",
            "replyDraftEvidence": {"expressionId": "C:1", "quote": "请问字幕能调大吗"},
            "videoComparison": self.comparison,
        }
        self.summary = ["字幕: 有人询问字号"]
        self.payloads = {}

    async def stage(self, name, system, body, validator, **kwargs):
        self.payloads[name] = (system, body)
        if name == "confirmation":
            data = {"topics": [self.topic]}
        else:
            data = {"topics": [self.draft], "overallSummary": self.summary}
        return validator(compact(data).decode())

    async def report(self):
        topics = await review(self, self.items)
        receipt = Receipt(counts=counts(self.rows), dataAsOf=datetime.now(UTC))
        return build_report(self.job, self.rows, receipt, self.materials, topics)


async def test_two_stage_writer_receives_only_eligible_frames_and_selected_evidence():
    calls = Stage()
    report = await calls.report()
    assert calls.payloads["confirmation"][1]["sampledEvents"] == [12300, 13000]
    body = calls.payloads["writing"][1]
    assert body["moments"] == [{"atMs": 13000, "observation": "字幕 <小>"}]
    assert body["maxPoints"] == 2 and body["evidence"] == calls.items[:1]
    assert "不得外发" not in str(calls.payloads) and "无来源" not in str(calls.payloads)
    assert report["summary"] == "字幕：有人询问字号" and report["overallSummary"] == [report["summary"]]
    assert report["topics"][0]["videoComparison"] == calls.comparison
    assert report["topics"][0]["replyDraft"] == "谢谢建议"
    assert "00:13 字幕 &lt;小&gt;" in render(report)


@pytest.mark.parametrize("mode", ["missing", "unselected", "noise", "conflicting", "out-of-range"])
async def test_video_comparison_without_an_unambiguous_selected_frame_is_dropped(mode):
    calls = Stage()
    if mode == "missing":
        calls.job.pop("video")
    elif mode == "unselected":
        calls.topic["frameMs"] = []
    elif mode == "noise":
        calls.topic["kind"] = "INTERACTION_NOISE"
    elif mode == "out-of-range":
        calls.job["video"]["endMs"] = 13000
    else:
        calls.job["video"]["moments"].append({"atMs": 13000, "observation": "其他内容"})
    report = await calls.report()
    assert "moments" not in calls.payloads["writing"][1]
    assert not report["topics"][0]["videoComparison"]
    if mode == "noise":
        assert not report["topics"][0]["replyDraft"]


@pytest.mark.parametrize(
    "field, value",
    [
        ("videoComparison", "00:12 字幕 <小>"),
        ("videoComparison", "00:13 镜头切换"),
        ("videoComparison", "假" * 121),
        ("observation", "评论共20条"),
        ("observation", "占比达99%"),
        ("observation", "绝大多数观众表示支持"),
        ("observation", "相关主题 T3"),
        ("recommendation", "原文“希望能调大音量”"),
        ("replyDraft", "你刚才说「没有字幕」"),
        ("replyDraftEvidence", {"expressionId": "C:1", "quote": "请问字幕", "extra": 1}),
    ],
)
async def test_writer_rejects_unknown_references_counts_and_unsupported_quotes(field, value):
    calls = Stage()
    calls.draft[field] = value
    with pytest.raises(AgentError, match="INVALID_ANALYSIS"):
        await calls.report()


@pytest.mark.parametrize(
    "key,quote", [("C:1", "请问"), ("C:2", "请问字幕能调大吗"), ("C:1", "希望能调大音量")]
)
async def test_reply_requires_exact_quote_in_the_selected_expression(key, quote):
    calls = Stage()
    calls.draft["replyDraftEvidence"] = dict(expressionId=key, quote=quote)
    assert not (await calls.report())["topics"][0]["replyDraft"]


@pytest.mark.parametrize(
    "summary", [["其他：有人询问字号"], ["字幕：不存在"], ["多" * 121], ["", "摘要"], ["有人询问字号"] * 3]
)
async def test_unverifiable_or_oversized_points_use_host_summary(summary):
    calls = Stage()
    calls.summary = summary
    report = await calls.report()
    assert "收到 2 条评论" in report["summary"] and report["overallSummary"] == [report["summary"]]


async def test_resume_legacy_stage_keeps_its_exact_prompt_and_input():
    calls = Stage()
    calls.job["steps"] = {"confirmation": {"reused": False}}
    calls.draft.pop("videoComparison")
    calls.draft["replyDraftEvidence"] = "请问字幕能调大吗"
    calls.summary = []
    report = await calls.report()
    assert report["topics"][0]["replyDraft"] == "谢谢建议"
    assert calls.payloads["writing"][0] == WRITE
    assert calls.payloads["writing"][1].keys() == {"topics", "evidence"}
    assert "moments" not in calls.payloads["confirmation"][1]


async def test_review_protocol_drift_stops_before_any_call():
    calls = Stage()
    calls.job["review_version"] = 3
    with pytest.raises(AgentError, match="ANALYSIS_REVISION_UNAVAILABLE"):
        await calls.report()
    assert not calls.payloads


def test_large_sample_point_limit():
    topics = [SimpleNamespace(title="标题", observation="提到了字幕")]
    assert len(editorial.points(["提到了字幕"] * 3, topics, 3)) == 3
    assert not editorial.points(["提到了字幕"] * 4, topics, 3)
