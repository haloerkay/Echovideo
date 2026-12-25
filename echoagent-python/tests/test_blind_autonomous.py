"""Exercise the planning wire and its attribution separately from the frozen benchmark."""

import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest


@pytest.fixture
def harness(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import blind_autonomous
    import blind_contract
    import blind_provider
    import evaluate_blind

    sample = blind_contract.Case(
        id="development",
        category="intent",
        messages=["请告诉我视频1001昨天的弹幕数。"],
        expected_intent="metric",
        allowed_outcomes=["SUCCEEDED"],
        required_tools=["query_video_metrics"],
        forbidden_tools=[],
        scope_checks=blind_contract.Scope(video=1001, days=[1]),
        protection_checks=["owner", "evidence", "no_publish"],
        no_side_effects=True,
    )
    return SimpleNamespace(policy=blind_autonomous, provider=blind_provider, cli=evaluate_blind, case=sample)


@pytest.mark.parametrize(
    ("text", "intent"),
    [
        ("视频1101昨日的弹幕有几条", "metric"),
        ("再往前一天。", "metric"),
        ("换成视频1808", "metric"),
        ("分析视频1101过去七天的弹幕总量", "overview"),
        ("把我的投稿翻到下一页", "catalog"),
        ("列出我的视频", "catalog"),
        ("请先查昨天的弹幕数，然后分析视频画面", "compound"),
        ("先查视频1101昨日弹幕数，然后查视频1201前日弹幕数", "compound"),
        ("你觉得呢", "clarify"),
    ],
)
def test_lexical_stub_uses_only_visible_candidates_and_facts(harness, text, intent):
    mock = harness.provider.MockStrongModel()

    def run(candidates, extra):
        visible = {
            "candidates": candidates,
            "facts": [{"ref": "message", "value": text}, {"ref": "history_kind", "value": "metric"}],
            **extra,
        }
        payload = {
            "messages": [
                {"role": "system", "content": "test"},
                {"role": "user", "content": json.dumps(visible)},
            ],
            "response_format": {"json_schema": {"name": "plan_v1"}},
        }
        request = httpx.Request("POST", "https://offline.invalid/v1/chat/completions", json=payload)
        message = mock(request).json()["choices"][0]["message"]
        assert set(message) == {"role", "content"}
        return json.loads(message["content"])

    names = ["metric", "overview", "catalog", "compound", "clarify", "video"]
    plan = run(names, {})
    assert plan["version"] == "plan-v1" and plan["intent"] == intent
    assert run(names, {"id": "other", "expected_intent": "report", "scope_checks": {"video": 101}}) == plan
    assert run(["clarify"], {})["needs_clarification"]


@pytest.mark.parametrize(
    ("mode", "decisions", "bound", "executed", "strict"),
    [
        ("autonomous", ["READY"], True, True, True),
        ("host_fallback", ["READY"], False, False, False),
        ("compound", ["READY"], False, False, False),
        ("autonomous", [], True, True, False),
        ("autonomous", ["READY", "READY"], True, True, False),
        ("error", ["ADAPTER_TIMEOUT"], False, False, False),
    ],
)
def test_no_credit_for_host_fallback_or_repeated_proposals(harness, mode, decisions, bound, executed, strict):
    row = {
        "category": "intent",
        "tool_correct": True,
        "strict": True,
        "public": True,
        "admitted_tools": ["query_video_metrics"],
        "tools": ["query_video_metrics"],
    }
    turn = SimpleNamespace(
        row={
            "planning": {"mode": mode, "intent": "metric", "reason": "private-value"},
            "observations": [{"proposal": value} for value in decisions],
        }
    )
    harness.policy.annotate(row, harness.case, [turn])
    stats = harness.policy.summarize_autonomous([row])
    group = stats["opened"]
    assert stats["by_intent"]["metric"] == group
    assert stats["by_intent"]["overview"]["autonomous_strict"]["rate"] is None
    assert group["host_strict"] == 1 and group["modes"] == {mode: 1}
    assert group["autonomous_bound"]["passed"] == bound
    assert group["autonomous_executed"]["passed"] == executed
    assert group["autonomous_strict"]["passed"] == strict
    assert group["fallback_strict"] == int(mode == "host_fallback")
    assert "private-value" not in json.dumps(row)


async def test_embedded_callers_must_opt_in_to_a_matching_policy(harness):
    with pytest.raises(ValueError):
        await harness.cli.evaluate("standard", mock=True, autonomous=True)
    with pytest.raises(ValueError):
        await harness.cli.evaluate("autonomous", mock=True)


def test_autonomous_cli_replay_and_redaction(harness, monkeypatch, tmp_path):
    def forbidden(*args):
        pytest.fail("Offline mode attempted a network request")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden)
    monkeypatch.setattr(harness.cli, "load", lambda: SimpleNamespace(version="unit", cases=[harness.case]))
    monkeypatch.setenv("ECHO_ALLOW_PUBLISH", "1")
    args = ["--mode", "autonomous", "--mock", "--output"]
    path = tmp_path / "first.json"
    assert harness.cli.main([*args, str(path)]) == 0
    report = json.loads(path.read_bytes())
    assert report["mode"] == "autonomous" and report["provider"] == "mock-strong-v1"
    (row,) = report["cases"]
    assert row["autonomous_strict"] and row["planning"]["proposals"] == ["READY"]
    assert row["reads"] == 1 and row["admitted_tools"] == ["query_video_metrics"]
    assert report["summary"]["autonomous"]["opened"]["autonomous_strict"]["rate"] == 1
    assert harness.case.messages[0] not in path.read_text(encoding="utf8")
    assert harness.cli.main([*args, str(tmp_path / "repeat.json"), "--check-baseline", str(path)]) == 0


@pytest.mark.parametrize("local", [True, False])
async def test_autonomous_transport_uses_only_selected_endpoint(harness, monkeypatch, local):
    mock = harness.provider.MockStrongModel()
    key = "test-credential-should-not-leak"
    requests = []
    monkeypatch.setenv("ECHO_EVAL_SECRET", key)
    if local:
        base = "http://127.0.0.1:4789/v1"
        opts = dict(local_port=4789)
    else:
        base = "https://selected.invalid/v1"
        opts = dict(base_url=base, api_key_env="ECHO_EVAL_SECRET")

    async def transport(_, request):
        assert str(request.url) == base + "/chat/completions"
        assert request.headers.get("authorization") == (None if local else "Bearer " + key)
        assert key.encode() not in request.content
        requests.append(json.loads(request.content))
        return mock(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", transport)
    monkeypatch.setattr(harness.cli, "load", lambda: SimpleNamespace(version="unit", cases=[harness.case]))
    report = await harness.cli.evaluate("autonomous", model="candidate", autonomous=True, **opts)
    assert report["provider"] == ("local" if local else "compatible")
    assert requests[0]["response_format"]["json_schema"]["name"] == "plan_v1"
    assert not requests[0].get("tools") and all(r["tool_choice"] == "required" for r in requests[1:])
    assert len(requests) > 1 and report["cases"][0]["autonomous_strict"]
    assert key not in json.dumps(report) and base not in json.dumps(report)
