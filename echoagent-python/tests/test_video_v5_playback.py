"""Parity probes for Java VideoContentTask, with synthetic HTTP data only."""

from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from echoagent import windows
from echoagent.app import build_app
from echoagent.business import SHANGHAI
from echoagent.config import Settings
from echoagent.contracts import AgentError, Principal, Task
from echoagent.native_plan import freeze
from echoagent.video.bridge import Video
from echoagent.video.playback import InvalidRange, bounds


def test_parse_java_video_task_ranges_exactly():
    for interval in ("第2秒到第6秒", "2到6秒", "00:02到00:06", "第2.000秒至第6.000秒", "2s～6s"):
        assert bounds("分析视频1001 " + interval + "的画面") == (2000, 6000)
    assert bounds("第1分02.001秒到第1分06.12秒") == (62001, 66120)
    assert bounds("0分 2.3 秒—1分 7秒") == (2300, 67000)
    assert bounds("视频1001的内容") is None
    assert bounds("第0秒到第300秒", transcript=True) == (0, 300000)
    with pytest.raises(InvalidRange):
        bounds("第0秒到第300.001秒", transcript=True)


def test_java_rejections_do_not_match_valid_prefixes_or_suffixes():
    for invalid in (
        "第6秒到第2秒",
        "第2秒到第2秒",
        "第-2秒到第6秒",
        "第2秒到第123秒",
        "第2秒",
        "前6秒",
        "1分钟到2分钟",
        "00:01:02到00:01:06",
        "第2.0001秒到第6秒",
        "2到6秒和8到10秒",
        "00:02到00:06.0001",
        "0分62秒到1分05秒",
        "0分03秒到6秒",
        "1分02秒到1分05秒和第9秒",
        "00:06到00:12和第2秒到第4秒",
        "1:66到2:01",
    ):
        with pytest.raises(InvalidRange):
            bounds("视频1001 " + invalid + "的画面")


def test_separate_collection_dates_from_visual_coverage():
    spec = "请分析视频1001从2026-12-21 08:30:00到2026-12-22 21:12:09的评论和弹幕，生成反馈报告"
    assert bounds(spec, feedback=True) is None
    assert bounds(spec + "，结合00:12到00:26的画面", feedback=True) == (12000, 26000)


@pytest.fixture
def client():
    with TestClient(build_app(Settings()), headers={"Authorization": "Bearer demo"}) as http:
        yield http


def ask(client, message, previous=None, **context):
    data = {"message": message}
    if context:
        data["context"] = {"videoId": "1001", **context}
    if previous:
        data.update(sessionId=previous["sessionId"], replyToRunId=previous["runId"])
    url = client.post("/api/agent/runs", json=data).raise_for_status().headers["location"]
    assert client.get(url + "/events").raise_for_status().text.count("event:DONE") == 1
    state = client.get(url).raise_for_status().json()
    if state["status"] == "NEEDS_INPUT":
        return state, None
    assert state["status"] == "SUCCEEDED", state
    eid = state["answer"]["evidenceIds"][0]
    return state, client.get(url + "/evidence/" + eid).raise_for_status().json()


def test_ambiguous_video_report_then_correction_retains_output_type(client, monkeypatch):
    original = Video.sample
    seen = []

    async def sample(self, p, source, start, end, *args):
        seen.append((start, end))
        return await original(self, p, source, start, end, *args)

    monkeypatch.setattr(Video, "sample", sample)
    first, receipt = ask(client, "生成视频1001第2秒到第6秒和第9秒到第12秒的视频内容报告")
    assert receipt is None and not seen
    retry, receipt = ask(client, "第1分02.010秒至第1分06.123秒", first)
    assert seen == [(62010, 66123)]
    evidence = receipt["videoContent"]
    assert evidence["startMs"] == 62010 and evidence["endMs"] == 66123
    assert all(62010 <= t < 66123 for t in evidence["sampledAtMs"])
    path = retry["answer"]["text"].split("](")[1].split(")")[0]
    html = client.get(path).raise_for_status().text
    assert "01:02.010–01:06.123" in html and "未读取评论和弹幕" in html


def test_current_prompt_uses_only_watched_content(client):
    _, receipt = ask(client, "请解释一下这里", playbackMs=42000)
    facts = receipt["videoContent"]
    assert facts["startMs"] == 12000 and facts["endMs"] == 42000


def test_draft_ambiguity_then_one_clip(client):
    first, receipt = ask(client, "给视频1001第2秒到第6秒和9到12秒生成弹幕草稿")
    assert receipt is None
    result, receipt = ask(client, "0分10秒到0分20秒", first)
    spec = result["task"]["specification"]
    assert spec["type"] == "creator.draft"
    assert spec["conditions"]["start_ms"] == 10000 and spec["conditions"]["end_ms"] == 20000
    assert receipt["videoContent"]["startMs"] == 10000


def test_feedback_visual_is_bounded_independently(client):
    result, receipt = ask(client, "给视频1001结合0分12秒到0分22秒的画面生成观众反馈报告")
    assert receipt
    url = receipt["feedback"]["jsonUrl"]
    detail = client.get(url).raise_for_status().json()["videoDetails"]
    assert detail["startMs"] == 12000 and detail["endMs"] == 22000


async def test_native_plans_apply_the_same_bounds():
    class Service:
        settings = Settings(model_first=True)
        model = object()

    def task(text):
        return Task("run", "session", Principal("demo", "viewer", "token"), text, {}, date(2026, 12, 24))

    for target in ("video", "interaction"):
        text = "给视频1001的1分02秒到1分06秒生成" + ("视频内容报告" if target == "video" else "弹幕草稿")
        plan = await freeze(Service(), task(text), target)
        assert plan.conditions["start_ms"] == 62000 and plan.conditions["end_ms"] == 66000
        assert await freeze(Service(), task(text.replace("1分02秒", "-1分02秒")), target) is None


def test_feedback_range_can_be_corrected_without_losing_dates(client):
    first, receipt = ask(client, "给视频1001结合前5秒的画面生成昨天的观众反馈报告")
    assert receipt is None and "画面区间" in first["clarification"]
    _, receipt = ask(client, "第0秒到第5秒", first)
    url = receipt["feedback"]["jsonUrl"]
    detail = client.get(url).raise_for_status().json()["videoDetails"]
    assert detail["startMs"] == 0 and detail["endMs"] == 5000


def test_visual_report_current_playback_needs_a_matching_anchor(client):
    request = "给视频1001结合当前画面生成观众反馈报告"
    first, receipt = ask(client, request)
    assert receipt is None and "区间" in first["clarification"]
    _, receipt = ask(client, request, playbackMs=42000)
    detail = client.get(receipt["feedback"]["jsonUrl"]).raise_for_status().json()["videoDetails"]
    assert (detail["startMs"], detail["endMs"]) == (12000, 42000)


def test_full_site_datetime_form_does_not_consume_playback_clock(client):
    today = datetime.now(SHANGHAI).replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
    start, end = today - timedelta(days=2), today - timedelta(hours=3)
    form = f"请分析视频1001从{start}到{end}的评论和弹幕，生成观众反馈报告"
    with pytest.raises(AgentError, match="INVALID_ANALYSIS_RANGE"):
        windows.parse(form + "，另外还要08:30到09:00", today)
    with pytest.raises(AgentError, match="INVALID_ANALYSIS_RANGE"):
        windows.parse(form + "，参考12:08:11到12:09:12画面", today)
    _, receipt = ask(client, form + "，结合00:12到00:26的画面")
    detail = client.get(receipt["feedback"]["jsonUrl"]).raise_for_status().json()["videoDetails"]
    assert (detail["startMs"], detail["endMs"]) == (12000, 26000)
