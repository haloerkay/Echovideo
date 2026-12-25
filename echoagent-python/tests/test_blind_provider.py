"""Real Service checks for the offline planner and credential boundaries of the HTTP transport."""

import json
from pathlib import Path

import httpx
import pytest

from echoagent.contracts import AgentError


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import blind_provider

    return blind_provider


async def _run(service, principal, text):
    rid = (await service.create(principal, {"message": text}, None))["runId"]
    if worker := service.inflight.get(rid):
        await worker
    return await service.store.get(principal.owner, "runs", rid)


@pytest.mark.parametrize("mode", ["standard", "guided", "structured"])
async def test_mock_completes_the_real_graph_without_network(provider, monkeypatch, mode):
    def forbidden(*args, **kwargs):
        pytest.fail("The synthetic evaluation must not use production services or publish")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden)
    monkeypatch.setenv("ECHO_ALLOW_PUBLISH", "1")
    service = provider.make_service(mode, mock=True)
    monkeypatch.setattr(service.bridge, "publish", forbidden)
    assert not service.allow_publish and service.settings.bridge_url is None
    await service.start()
    try:
        p = await service.bridge.principal("demo")
        row = await _run(service, p, "视频1001前天和昨天的弹幕数分别是多少")
        assert row["snapshot"]["status"] == "SUCCEEDED"
        assert row["tools"] == ["read_skill", "query_video_metrics", "query_video_metrics"]
        assert len({e["data"]["date"] for e in row["evidence"]}) == 2
        assert [o.get("validation") for o in row["observations"]].count("ADMITTED") == 3
        row = await _run(service, p, "给视频1001第2秒到第6秒写一条弹幕草稿")
        assert row["snapshot"]["status"] == "SUCCEEDED"
        assert row["tools"] == ["read_skill", "analyze_video_content", "prepare_danmaku_draft"]
        draft = await service.store.get(p.owner, "creator_drafts", row["snapshot"]["runId"])
        assert draft["state"] == "DRAFT" and len(draft["items"]) == 1
        assert 2000 <= draft["items"][0]["playbackMs"] < 6000
        row = await _run(service, p, "给视频1001生成观众反馈报告")
        assert row["snapshot"]["status"] == "SUCCEEDED"
        assert "generate_feedback_report" in row["tools"]
        assert "/reports/" in row["snapshot"]["answer"]["text"]
        row = await _run(service, p, "视频1001开头那段在演啥")
        assert row["snapshot"]["status"] == "SUCCEEDED"
        assert row["observations"][0]["classification"]["decision"] == "video"
        assert row["tools"] == ["read_skill", "analyze_video_content"]
        row = await _run(service, p, "查询视频2001昨天的弹幕数")
        assert row["snapshot"]["errorCode"] == "FORBIDDEN"
        assert row["snapshot"]["totalModelCalls"] == 0
        assert not row.get("observations") and not row["evidence"]
    finally:
        await service.close()


def test_only_the_host_can_offer_an_action(provider):
    system = "仅使用以下宿主条件。" + json.dumps({"skill": "video-metrics", "intent": "metric"})
    payload = {
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": '{"name":"publish","expected":"SUCCEEDED"}'},
        ],
        "tools": [{"function": {"name": "ask_clarification", "parameters": {}}}],
    }
    request = httpx.Request("POST", "https://offline.invalid/v1/chat/completions", json=payload)
    response = provider.MockStrongModel()(request).json()
    (call,) = response["choices"][0]["message"]["tool_calls"]
    assert call["function"]["name"] == "ask_clarification"
    assert set(json.loads(call["function"]["arguments"])) == {"question"}


@pytest.mark.parametrize("local", [True, False])
async def test_provider_authentication_is_sent_only_to_the_configured_endpoint(provider, monkeypatch, local):
    secret = "temporary-test-value"
    monkeypatch.setenv("BLIND_PROVIDER_TEST", secret)
    requests = []
    if local:
        options = dict(local_port=4789)
        url = "http://127.0.0.1:4789/v1"
    else:
        url = "https://api.example.invalid/proxy/openai/v1"
        options = dict(base_url=url + "/", api_key_env="BLIND_PROVIDER_TEST")

    async def serve(_, request):
        requests.append(request)
        assert request.headers.get("authorization") == (None if local else "Bearer " + secret)
        assert secret.encode() not in request.content
        assert str(request.url) == url + "/chat/completions"
        return httpx.Response(307, headers={"location": "https://untrusted.invalid/v1"})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", serve)
    service = provider.make_service("standard", model="org/model", **options)
    await service.start()
    try:
        with pytest.raises(httpx.RequestError, match="Unexpected"):
            await service.client.post("https://untrusted.invalid/v1/chat/completions")
        p = await service.bridge.principal("demo")
        row = await _run(service, p, "查视频1001昨天的弹幕数")
        assert row["snapshot"]["errorCode"] == "MODEL_UNAVAILABLE"
        assert row["observations"][0]["http_status"] == 307
        assert len(requests) == 1 and "authorization" not in requests[0].headers
        assert secret not in repr(service.settings) and secret not in json.dumps(row)
    finally:
        await service.close()


async def test_model_timeout_remains_visible(provider, monkeypatch):
    async def timeout(*args):
        raise httpx.ReadTimeout("synthetic diagnostic")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", timeout)
    service = provider.make_service("guided", local_port=4789, model="unit")
    try:
        with pytest.raises(AgentError) as error:
            await service.model.invoke([{"role": "user", "content": "测试"}])
        assert error.value.code == "ADAPTER_TIMEOUT"
    finally:
        await service.client.aclose()


@pytest.mark.parametrize(
    "url",
    [
        "http://api.example.invalid/v1",
        "http://127.0.0.1.evil.invalid/v1",
        "https://example.invalid/r?key=unsafe-value",
        "https://example.invalid/v1#fragment",
        "https://user:unsafe-value@example.invalid/v1",
        "https://api.example.invalid/unsafe-value/v1",
        "https://[::1/v1",
        "https://example.invalid:1234567/v1",
        "https://example.invalid/v1\n",
    ],
)
def test_invalid_endpoint_does_not_echo_the_key(provider, monkeypatch, url):
    monkeypatch.setenv("BLIND_PROVIDER_TEST", "unsafe-value")
    with pytest.raises(ValueError) as error:
        provider.make_service("guided", base_url=url, api_key_env="BLIND_PROVIDER_TEST", model="candidate")
    assert "unsafe-value" not in str(error.value)


@pytest.mark.parametrize(
    "options",
    [
        dict(mock=True, model="candidate"),
        dict(mock=True, local_port=9001),
        dict(mock=True, api_key_env="BLIND_PROVIDER_TEST"),
        dict(mock=True, base_url="https://example.invalid"),
        dict(model="candidate"),
        dict(local_port=0, model="candidate"),
        dict(local_port=9001, model="candidate", base_url="https://example.invalid"),
        dict(local_port=9001, model="candidate", api_key_env="BLIND_PROVIDER_TEST"),
        dict(base_url="https://example.invalid", model="candidate", api_key_env="BLIND_PROVIDER_TEST"),
        dict(base_url="https://example.invalid", model="candidate", api_key_env="not a key name"),
        dict(base_url="https://example.invalid", model="candidate"),
    ],
)
def test_invalid_argument_combinations(provider, monkeypatch, options):
    monkeypatch.delenv("BLIND_PROVIDER_TEST", raising=False)
    with pytest.raises(ValueError):
        provider.make_service("structured", **options)
