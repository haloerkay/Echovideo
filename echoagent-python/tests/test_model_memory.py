import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.contracts import AgentError
from echoagent.model import Model, Usage, usage
from echoagent.workflow import validate

API = "/api/agent"
AUTH = {"Authorization": "Bearer demo"}


def model_client(handler, share=False):
    client = build_app(
        Settings(
            model_name="synthetic",
            model_token="local-only",
            model_url="https://model.invalid/v1",
            share_preferences=share,
        ),
        httpx.MockTransport(handler),
    )
    return TestClient(client, headers=AUTH)


def call(name, args, index=0):
    return {"type": "function", "id": str(index), "function": {"name": name, "arguments": json.dumps(args)}}


def reply(**message):
    return httpx.Response(
        200, json={"choices": [{"message": {"role": "assistant", **message}}], "usage": {"total_tokens": 50}}
    )


def task(client, message):
    url = client.post(API + "/runs", json={"message": message}).headers["Location"]
    resp = client.get(url + "/events")
    assert resp.text.count("event:DONE") == 1
    return url, client.get(url).json()


def test_activation_multi_tool_pairing_and_payment():
    requests = []

    def script(req):
        assert req.headers["authorization"] == "Bearer local-only"
        payload = json.loads(req.content)
        requests.append(payload)
        names = {x["function"]["name"] for x in payload["tools"]}
        if len(requests) == 1:
            assert "search_my_videos" not in names
            return reply(tool_calls=[call("read_skill", {"name": "resource-discovery"})])
        if len(requests) == 2:
            assert "search_my_videos" in names
            return reply(
                tool_calls=[
                    call("search_my_videos", {"query": "小鸭"}, 2),
                    call("search_my_videos", {"query": "空标题"}, 1),
                ]
            )
        assert [x["tool_call_id"] for x in payload["messages"][-2:]] == ["2", "1"]
        return reply(content="有两条候选视频。")

    with model_client(script) as client:
        _, snap = task(client, "帮我筛选作品")
        assert snap["status"] == "SUCCEEDED" and snap["totalModelCalls"] == 3
        trace = client.get(API + "/traces/" + snap["traceId"]).json()
        assert trace[0]["attributes"]["budgetTokens"] == 150


@pytest.mark.parametrize(
    "batch,active",
    [
        ([call("search_my_videos", {})], False),
        ([call("read_skill", {"name": "other"})], False),
        ([call("ask_clarification", {"question": "?"}), call("search_my_videos", {}, 1)], True),
        ([call("search_my_videos", {}), call("search_my_videos", {})], True),
        ([call("search_my_videos", {"limit": False})], True),
        ([call("search_my_videos", {"user_id": "someone"})], True),
        ([call("publish", {"content": "bad"})], True),
    ],
)
def test_proposal_rejected_before_execution(batch, active):
    with pytest.raises(AgentError):
        validate(batch, active)


async def test_no_call_above_budget():
    def paid(req):
        raise AssertionError("No model call allowed")

    async with httpx.AsyncClient(transport=httpx.MockTransport(paid)) as client:
        m = Model(
            client, Settings(model_name="synthetic", model_url="https://model.invalid", model_token="local")
        )
        for counter in (Usage(calls=16), Usage(tokens=63999)):
            token = usage.set(counter)
            try:
                with pytest.raises(AgentError, match="BUDGET_EXCEEDED"):
                    await m.complete("", "sample")
            finally:
                usage.reset(token)


def test_memory_cas_scopes_consent_and_forget():
    seen = []

    def handler(req):
        seen.append(req.content.decode())
        return reply(content="好的。")

    with model_client(handler, share=True) as client:
        endpoint = API + "/memories"
        value = dict(
            expectedVersion=0,
            content={"scope": {"type": "USER", "key": "self"}, "kind": "PREFERENCE", "text": "回应宜简洁"},
        )
        h = {"Idempotency-Key": "new"}
        receipt = client.post(endpoint, json=value, headers=h).json()
        assert client.post(endpoint, json=value, headers=h).json() == receipt
        mid = receipt["id"]
        assert client.get(endpoint + "/" + mid, headers={"Authorization": "Bearer other"}).status_code == 404
        assert (
            client.patch(endpoint + "/" + mid, json=value, headers={"Idempotency-Key": "upd"}).status_code
            == 409
        )
        url, _ = task(client, "给我些灵感")
        assert "回应宜简洁" in seen[-1] and client.get(url + "/memory").json()["items"][0]["available"]
        assert (
            client.patch(API + "/memory-settings", json={"mode": "OFF", "expectedVersion": 0}).status_code
            == 200
        )
        assert (
            client.patch(API + "/memory-settings", json={"mode": "ON", "expectedVersion": 0}).status_code
            == 409
        )
        task(client, "给我些灵感")
        assert "回应宜简洁" not in seen[-1]
        assert (
            client.delete(
                endpoint + "/" + mid + "?expectedVersion=1", headers={"Idempotency-Key": "del"}
            ).status_code
            == 200
        )
        assert not client.get(url + "/memory").json()["items"][0]["available"]
        value["content"]["scope"] = {"type": "VIDEO", "key": "9001"}
        assert client.post(endpoint, json=value, headers={"Idempotency-Key": "new2"}).status_code == 403


def test_auto_preference_explicit_only():
    with TestClient(build_app(Settings()), headers=AUTH) as client:
        assert (
            client.put(
                API + "/memory-settings/automatic", json={"enabled": True, "expectedVersion": 0}
            ).status_code
            == 200
        )
        url, snap = task(client, "记住我的偏好：回答要带日期")
        assert snap["route"] == "DIRECT"
        for _ in range(50):
            result = client.get(url + "/memory-jobs").json()
            if result:
                break
            time.sleep(0.01)
        assert result[0]["status"] == "SUCCEEDED"
        assert client.get(API + "/memories").json()["items"][0]["content"]["text"] == "回答要带日期"
        assert client.post(API + "/memories/reset", headers={"Idempotency-Key": "reset"}).status_code == 200
        assert client.get(API + "/memories").json()["items"] == []
