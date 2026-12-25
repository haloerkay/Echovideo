"""R3. Answers must use the exported range, even if the planner or server clock changes."""

from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest

from echoagent.app import build_app
from echoagent.business import SHANGHAI
from echoagent.config import Settings


@pytest.fixture(params=["rules", "standard", "guided", "structured"])
async def agent(request, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from blind_provider import MockStrongModel

    mode = request.param
    settings = (
        Settings()
        if mode == "rules"
        else Settings(
            model_url="https://offline.invalid/v1",
            model_token="unused",
            model_name="mock-strong-v1",
            model_first=True,
            model_guided=mode != "standard",
            model_structured=mode == "structured",
        )
    )
    app = build_app(settings, httpx.MockTransport(MockStrongModel()))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            base_url="http://test",
            transport=httpx.ASGITransport(app=app),
            headers={"Authorization": "Bearer demo"},
        ) as http,
    ):
        yield http, app.state.service, mode


async def run(agent, message):
    http, svc, mode = agent
    created = (await http.post("/api/agent/runs", json={"message": message})).raise_for_status()
    rid = created.json()["runId"]
    if worker := svc.inflight.get(rid):
        await worker
    url = f"/api/agent/runs/{rid}"
    snap = (await http.get(url)).raise_for_status().json()
    assert snap["status"] == "SUCCEEDED"
    assert (snap["totalModelCalls"] > 0) == (mode != "rules")
    (eid,) = snap["answer"]["evidenceIds"]
    evidence = (await http.get(f"{url}/evidence/{eid}")).raise_for_status().json()
    accepted = (
        datetime.fromisoformat(snap["createdAt"]).astimezone(SHANGHAI).replace(tzinfo=None, microsecond=0)
    )
    return snap["answer"]["text"], evidence, accepted


async def test_overview_displays_actual_rolling_window(agent):
    text, evidence, end = await run(agent, "查视频1001的弹幕数")
    scope = evidence["analysis"]["query"]
    start = end - timedelta(days=7)
    assert scope == {"videoId": 1001, "start": start.isoformat(), "end": end.isoformat()}
    assert str(start) in text and str(end) in text and "上海时间" in text and "不含终点" in text


@pytest.mark.parametrize("period", ["", "昨天"])
async def test_report_and_answer_show_the_same_collection_bounds(agent, period):
    http = agent[0]
    text, evidence, accepted = await run(agent, f"给视频1001出{period}观众反馈报告，只看评论，排除弹幕")
    facts = evidence["feedback"]
    page = (await http.get(facts["url"])).raise_for_status().text
    scope = (await http.get(facts["jsonUrl"])).raise_for_status().json()["scope"]
    end = accepted.replace(hour=0, minute=0, second=0) if period else accepted
    start = end - timedelta(days=1 if period else 7)
    assert scope["timezone"] == "Asia/Shanghai"
    assert facts["request"]["sources"] == scope["sources"] == ["COMMENT"]
    for field, value in (("start", start.isoformat()), ("end", end.isoformat())):
        assert facts["request"][field] == scope[field] == value
        assert value in text and value in page
    assert "上海时间" in text and "不含终点" in text and "不含终点" in page


async def test_feedback_without_report_still_shows_collection_bounds(agent):
    text, evidence, end = await run(agent, "分析视频1001的评论")
    facts = evidence["feedback"]
    assert "url" not in facts
    assert facts["request"]["start"] == (end - timedelta(days=7)).isoformat()
    assert facts["request"]["end"] == end.isoformat()
    assert facts["request"]["start"] in text and facts["request"]["end"] in text
