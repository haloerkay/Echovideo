"""Validate the local dialogue probe. Java parity is measured separately, never inferred here."""

from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from echoagent.app import build_app
from echoagent.business import SHANGHAI
from echoagent.config import Settings


@pytest.fixture
def probes(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    monkeypatch.setenv("ECHO_MEMORY_ENABLED", "1")
    monkeypatch.setenv("ECHO_MEMORY_AUTO_EXTRACT", "0")
    import compare_demo
    import compare_persistent

    return compare_demo, compare_persistent


def test_linked_probes_and_memory_provenance(probes):
    script, persistent = probes
    assert len(script.CASES) == len(script.more_cases()) == 10
    observed = {}
    with TestClient(build_app(Settings()), headers=script.AUTH) as c:
        for turn in script.DIALOGUES:
            assert turn.label not in observed
            observed[turn.label] = script.observe(c, turn, observed)
        assert all("end" in result for result in observed.values())
        anchor = observed["anchor"]["metrics"]
        assert observed["recall"]["metrics"] == anchor
        for key in ("supply-action", "supply-video", "exclude-send", "search-title"):
            assert observed[key]["metrics"][0][0] == "1001"
        change = observed["change-day"]
        today = datetime.fromisoformat(change["snapshot"]["createdAt"]).astimezone(SHANGHAI).date()
        assert change["metrics"][0][1] == str(today - timedelta(days=2))
        for key in ("fresh-session", "after-topic", "mixed-owners", "mixed-intent", "conflict"):
            assert observed[key]["end"][0] == "NEEDS_INPUT" and not observed[key]["metrics"]
        persistent.memory(c)


def test_no_credit_for_blocked_replies(probes, monkeypatch, capsys):
    script, _ = probes
    pending = script.Turn("missing", "昨天有多少条弹幕？")
    supply = script.Turn("fill", "视频1001", pending.label, reply=True)
    prior = {pending.label: {"snapshot": {"status": "SUCCEEDED"}}}
    assert script.observe(None, supply, prior) == {"skip": "PRECONDITION"}

    def fixture(request):
        if request.url.path.endswith("memory-settings"):
            return httpx.Response(404)
        return httpx.Response(400, json={"code": "STORAGE_REQUIRED"})

    with httpx.Client(transport=httpx.MockTransport(fixture), base_url="http://demo.invalid") as client:
        prior[pending.label] = {"snapshot": {"status": "NEEDS_INPUT", "sessionId": "sid", "runId": "rid"}}
        assert script.observe(client, supply, prior) == {"skip": "HTTP 400 STORAGE_REQUIRED"}
        monkeypatch.setattr(script, "DIALOGUES", (pending, supply))
        monkeypatch.setattr(script, "observe", lambda *args: {"skip": "HTTP 400 STORAGE_REQUIRED"})
        script.compare_dialogues(client, client)
    assert "paired=0/2, terminal=0/0" in capsys.readouterr().out


def test_daily_evidence_compares_every_receipt_and_day(probes):
    script, _ = probes
    fact = {
        "videoId": 1001,
        "metric": "bullet_count",
        "date": "2026-05-01",
        "value": 128,
        "timezone": "Asia/Shanghai",
        "complete": True,
    }
    one = {"data": fact}
    two = {"data": {**fact, "date": "2026-05-02"}}
    normalized = script.metric_evidence([one, two])
    assert normalized == script.metric_evidence([two, one])
    assert normalized != script.metric_evidence([one, one])
    with pytest.raises(AssertionError):
        script.metric_evidence([one, {"data": {"metric": "bullet_count"}}])
