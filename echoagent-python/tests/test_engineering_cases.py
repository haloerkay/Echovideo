"""HTTP checks against seven definitions in the pinned Java repository."""

import asyncio
import json
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest

from echoagent.app import build_app
from echoagent.business import SHANGHAI
from echoagent.config import Settings

SPEC = json.loads(
    (Path(__file__).resolve().parents[2] / "EchoVideo/agent/eval/engineering-cases.json").read_text(
        encoding="utf-8"
    )
)
ALICE = {"Authorization": "Bearer demo-alice"}
BOB = {"Authorization": "Bearer demo-bob"}


@pytest.mark.parametrize("case", SPEC["cases"], ids=lambda case: case["scenario_id"])
async def test_upstream_fixture(case):
    fixture = SPEC["fixture"]
    app = build_app(Settings())
    async with app.router.lifespan_context(app):
        svc = app.state.service
        started = asyncio.Event()
        release = asyncio.Event()
        today = datetime.now(SHANGHAI).date()
        empty = today + timedelta(days=fixture["empty_date_offset_days"])
        completed = today - timedelta(days=1)
        mode = case["mode"]

        async def synthetic(day):
            started.set()
            if mode == "cancel_inflight":
                await release.wait()
            return fixture["empty_value"] if day == empty.isoformat() else fixture["default_value"]

        svc.bridge.demo_metric = synthetic
        async with httpx.AsyncClient(
            base_url="http://test", transport=httpx.ASGITransport(app=app), headers=ALICE
        ) as c:

            async def terminal(url):
                rid = url.split("/")[-1]
                if work := svc.inflight.get(rid):
                    await asyncio.wait_for(asyncio.shield(work), 3)
                response = await c.get(url + "/events")
                assert response.text.count("event:DONE") == 1
                return (await c.get(url)).raise_for_status().json()

            message = case["message"].format(completed_date=completed, empty_date=empty)
            resp = await c.post("/api/agent/runs", json={"message": message, "context": case.get("context")})
            assert resp.status_code == 202
            url = resp.headers["Location"]
            if mode == "cancel_inflight":
                try:
                    await asyncio.wait_for(started.wait(), 3)
                    assert (await c.post(url + "/cancel")).json()["status"] == "CANCELLED"
                finally:
                    release.set()
                assert (await terminal(url))["status"] == "CANCELLED"
                return
            snap = await terminal(url)
            if mode == "forbidden":
                assert not started.is_set() and snap["errorCode"] == "FORBIDDEN" and snap["answer"] is None
                return
            assert snap["status"] == "SUCCEEDED"
            eid = snap["answer"]["evidenceIds"][0]
            data = (await c.get(url + "/evidence/" + eid)).raise_for_status().json()
            assert data["runId"] == snap["runId"] and data["owner"]["userId"] == "alice"
            if mode == "cross_run":
                assert (await c.get(url, headers=BOB)).status_code == 404
                other = (await c.post("/api/agent/runs", json={"message": "你能做什么"})).headers["Location"]
                await terminal(other)
                assert (await c.get(other + "/evidence/" + eid)).status_code == 404
            elif mode == "default_range":
                window = data["analysis"]["query"]
                assert datetime.fromisoformat(window["end"]) - datetime.fromisoformat(
                    window["start"]
                ) == timedelta(days=7)
                assert window["videoId"] == 1001
            else:
                assert mode == "metric"
                assert data["data"]["value"] == case["expected_value"]
                assert data["data"]["demo"] and data["data"]["videoId"] == 1001
                assert (
                    data["data"]["date"]
                    == (empty if case["scenario_id"] == "metric_empty" else completed).isoformat()
                )
                history = (await c.get("/api/agent/sessions/" + snap["sessionId"] + "/messages")).json()
                assert history[0]["text"] == message
