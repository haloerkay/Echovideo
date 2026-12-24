"""Exercise both evaluation paths without a socket or a real provider."""

import json
import os
import runpy
from pathlib import Path

import httpx
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/evaluate_model.py"
evaluation = runpy.run_path(str(SCRIPT))


def test_default_cli_is_isolated_and_gives_reviewable_evidence(monkeypatch, tmp_path, capsys):
    def unexpected_network(*args, **kwargs):
        pytest.fail("offline evaluation opened a network transport")

    monkeypatch.setattr(httpx, "AsyncHTTPTransport", unexpected_network)
    monkeypatch.setenv("ECHO_MODEL_TOKEN", "do-not-propagate")
    monkeypatch.setenv("ECHO_BRIDGE_URL", "https://unreachable.invalid")
    monkeypatch.setenv("ECHO_MEMORY_ENABLED", "0")
    output = tmp_path / "reports/model.json"
    assert evaluation["main"](["--output", str(output)]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert os.environ["ECHO_MEMORY_ENABLED"] == "0"
    text = output.read_text(encoding="utf-8")
    assert "do-not-propagate" not in text and "Bearer " not in text
    report = json.loads(text)
    assert summary["objective"] == report["objective"]
    assert report["mode"] == "scripted" and report["model"] is None
    assert report["semantic_quality"] == "NOT_ASSESSED" and report["manual_review"] == "FIXTURES_ONLY"
    turns = {t["key"]: t for t in report["turns"]}
    assert len(turns) == report["objective"]["passed"] == report["objective"]["total"] == 19
    assert report["objective"]["calls"] == 18
    assert not report["objective"]["failures"]
    assert turns["simplify"]["context"][0]["topic"] == "电影中的长镜头"
    assert not turns["switch"]["context"]
    assert turns["recap"]["context"][0]["fromTurn"] == 1
    assert turns["rewrite"]["context"][0]["assistant"] == turns["arrival"]["answer"]
    assert turns["verbatim"]["answer"] == turns["rain"]["answer"] and not turns["verbatim"]["calls"]
    assert turns["spoken"]["tools"] == ["read_skill", "analyze_video_content"]
    assert turns["spoken"]["video_evidence"] == [1001]
    assert turns["choose"]["choices"] == ["query", "interaction"]
    assert turns["denied"]["status"] == "NEEDS_INPUT" and turns["denied"]["calls"] == 0
    assert turns["related"]["preferences"] == [evaluation["PREFERENCE"]]
    assert turns["related"]["reference_versions"] == [1]
    assert not turns["unrelated"]["preferences"] and not turns["opt_out"]["preferences"]


async def test_local_path_does_not_correct_provider_errors_with_fixtures(monkeypatch):
    sent = []

    async def local(request):
        sent.append(request)
        if len(sent) == 1:
            return httpx.Response(307, headers={"location": "https://outside.invalid/v1/chat/completions"})
        payload = json.loads(request.content)
        question = payload["messages"][-1]["content"]
        text = "clarify" if question == evaluation["VIDEO"] else "纸鸢湾"
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": text}}]})

    def transport(*, trust_env):
        assert not trust_env
        return httpx.MockTransport(local)

    monkeypatch.setattr(httpx, "AsyncHTTPTransport", transport)
    monkeypatch.setenv("ECHO_MODEL_TOKEN", "test-private")
    report = await evaluation["evaluate"](18477, "demo/instruct:tiny")
    assert sent and all(
        str(req.url) == "http://127.0.0.1:18477/v1/chat/completions"
        and req.method == "POST"
        and "authorization" not in req.headers
        and b"test-private" not in req.content
        and json.loads(req.content)["model"] == "demo/instruct:tiny"
        for req in sent
    )
    assert report["mode"] == "local_http" and report["manual_review"] == "PENDING"
    assert report["semantic_quality"] == "NOT_ASSESSED"
    assert report["objective"]["status"] == "FAIL"
    failures = report["objective"]["failures"]
    assert "terminal" in failures["define"] and "tool_plan" in failures["spoken"]
    assert failures["unrelated"] == failures["opt_out"] == ["no_marker"]


@pytest.mark.parametrize(
    "port,model",
    [
        (None, "abc"),
        (0, "abc"),
        (65536, "abc"),
        (8080, None),
        (8080, "https://outside.invalid"),
        (8080, "demo:cloud"),
    ],
)
def test_explicit_local_mode_requires_a_port_and_a_model_id(port, model):
    with pytest.raises(ValueError):
        evaluation["endpoint"](port, model)


def test_cli_refuses_to_overwrite_an_existing_report(tmp_path):
    existing = tmp_path / "previous.json"
    existing.write_text("prior", encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        evaluation["main"](["--output", str(existing)])
    assert error.value.code == 2 and existing.read_text(encoding="utf-8") == "prior"
