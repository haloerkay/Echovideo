"""Check which video and playback interval actually reached the evidence endpoint."""

import json

import pytest
from fastapi.testclient import TestClient

from echoagent.app import build_app
from echoagent.config import Settings


@pytest.fixture
def client():
    with TestClient(build_app(Settings()), headers={"Authorization": "Bearer demo"}) as c:
        yield c


def turn(c, message, **kwargs):
    url = (
        c.post("/api/agent/runs", json={"message": message, **kwargs}).raise_for_status().headers["location"]
    )
    assert c.get(url + "/events").raise_for_status().text.count("event:DONE") == 1
    return c.get(url).raise_for_status().json()


def content(c, row):
    assert row["status"] == "SUCCEEDED", row.get("errorCode") or row.get("clarification")
    (eid,) = row["answer"]["evidenceIds"]
    url = f"/api/agent/runs/{row['runId']}/evidence/{eid}"
    return c.get(url).raise_for_status().json()["videoContent"]


@pytest.mark.parametrize("target", ["视频编号为1002", "视频ID：1002", "/video/1002"])
def test_new_explicit_video_wins_over_previous_evidence(app, target):
    first = turn(app, "分析视频1001的画面")
    assert str(content(app, first)["videoId"]) == "1001"
    next_row = turn(app, f"分析{target}的画面", sessionId=first["sessionId"])
    assert str(content(app, next_row)["videoId"]) == "1002"


@pytest.mark.parametrize("text", ["分析视频1001和1002的画面", "比较视频1001、1002的画面"])
def test_unlabelled_second_id_requires_clarification(app, text):
    row = turn(app, text)
    assert row["status"] == "NEEDS_INPUT" and not row.get("answer")
    assert row["totalModelCalls"] == 0


@pytest.mark.parametrize("interval", ["2到6秒", "00:02到00:06", "2 秒至6 秒"])
def test_playback_range_touching_video_label_is_not_a_video_number(client, interval):
    row = turn(client, f"分析视频{interval}的画面", context={"videoId": "1001"})
    facts = content(client, row)
    assert (facts["startMs"], facts["endMs"]) == (2000, 6000)


@pytest.fixture(params=["direct", "guided"])
def app(request):
    from test_guided_v8 import call, step
    from test_provider_v9 import app_for, reply

    def answer(req):
        name, args = step(json.loads(req.content))
        if name == "prepare_comment_draft":
            args["items"] = [{"text": "哪个细节最有意思？"}]
        return reply({"tool_calls": [call(name, args)]})

    if request.param == "direct":
        with TestClient(build_app(Settings()), headers={"Authorization": "Bearer demo"}) as c:
            yield c
    else:
        with app_for(answer, model_structured=True) as c:
            yield c


@pytest.mark.parametrize("position", [75000, 75001])
def test_current_report_ends_at_the_authorized_video_end(app, position):
    row = turn(
        app, "给视频1001生成当前画面的视频内容报告", context={"videoId": "1001", "playbackMs": position}
    )
    facts = content(app, row)
    assert (facts["startMs"], facts["endMs"]) == (45000, 75000)
    assert all(45000 <= ms < 75000 for ms in facts["sampledAtMs"])


def test_explicit_report_intervals_are_never_clipped_or_billed_if_invalid(app):
    row = turn(
        app,
        "给视频1001生成第70秒到第75.001秒的视频内容报告",
        context={"videoId": "1001", "playbackMs": 75001},
    )
    assert row["errorCode"] == "INVALID_PLAYBACK_RANGE"
    assert row["totalModelCalls"] == 0 and not row.get("answer")


@pytest.mark.parametrize("target", ["视频编号为foo", "视频ID：1001abc", "/video/1002-typo", "视频0"])
def test_invalid_explicit_target_never_falls_back_to_the_page(app, target):
    row = turn(app, f"分析{target}的画面", context={"videoId": "1001"})
    assert row["status"] == "NEEDS_INPUT" and not row.get("answer")
    assert row["totalModelCalls"] == 0


def test_explicit_switch_rechecks_permissions_instead_of_reusing_access(app):
    first = turn(app, "分析视频1001的画面")
    row = turn(app, "分析视频编号为3001的画面", sessionId=first["sessionId"])
    assert row["errorCode"] == "FORBIDDEN"
    assert row["totalModelCalls"] == 0 and not row.get("answer")


def test_stale_player_version_cannot_be_used_to_bound_a_report(app):
    row = turn(
        app,
        "给视频1001生成当前画面的视频内容报告",
        context={"videoId": "1001", "playbackMs": 75001, "sourceVersion": "f" * 64},
    )
    assert row["errorCode"] == "VIDEO_VERSION_CHANGED"
    assert row["totalModelCalls"] == 0 and not row.get("answer")


def test_draft_from_current_frame_uses_same_authorized_interval(app):
    row = turn(app, "给视频1001根据当前画面写一条评论草稿", context={"videoId": "1001", "playbackMs": 75001})
    facts = content(app, row)
    assert (facts["startMs"], facts["endMs"]) == (45000, 75000)


def test_feedback_report_with_current_frame_uses_same_authorized_interval(client):
    row = turn(
        client, "给视频1001结合当前画面生成观众反馈报告", context={"videoId": "1001", "playbackMs": 75001}
    )
    assert row["status"] == "SUCCEEDED", row
    eid = row["answer"]["evidenceIds"][0]
    url = f"/api/agent/runs/{row['runId']}/evidence/{eid}"
    report = client.get(url).raise_for_status().json()["feedback"]["jsonUrl"]
    facts = client.get(report).raise_for_status().json()["videoDetails"]
    assert (facts["startMs"], facts["endMs"]) == (45000, 75000)


@pytest.mark.parametrize(
    "expire_media,position,expected",
    [(False, 42000, (12000, 42000)), (True, 75001, (45000, 75000)), (True, 42000, None)],
)
async def test_feedback_resume_keeps_player_constraints(monkeypatch, expire_media, position, expected):
    from test_feedback_workflow import client as feedback_client
    from test_feedback_workflow import run

    from echoagent.contracts import AgentError

    async with feedback_client() as (http, svc):
        authorize = svc.bridge.require
        expired = True

        async def require(actor, vid, *, readable=False):
            if expired and readable == expire_media:
                raise AgentError("UNAUTHORIZED", 401)
            await authorize(actor, vid, readable=readable)

        monkeypatch.setattr(svc.bridge, "require", require)
        context = {"videoId": "1001", "playbackMs": position}
        if expected is None:
            context["sourceVersion"] = "f" * 64
        snap = await run(
            http,
            svc,
            "给视频1001结合当前画面生成观众反馈报告",
            context=context,
        )
        assert snap["status"] == "WAITING_OPERATION"
        url = f"/api/agent/runs/{snap['runId']}"
        expired = False
        (await http.post(url + "/analysis/resume")).raise_for_status()
        assert (await http.get(url + "/events")).text.count("event:DONE") == 1
        done = (await http.get(url)).raise_for_status().json()
        if expected is None:
            assert done["errorCode"] == "VIDEO_VERSION_CHANGED" and not done.get("answer")
            return
        assert done["status"] == "SUCCEEDED"
        artifact = (await http.get(url + "/artifacts")).json()[0]
        report = (await http.get(url + "/reports/" + artifact["id"] + "/json")).raise_for_status().json()
        facts = report["videoDetails"]
        assert (facts["startMs"], facts["endMs"]) == expected
