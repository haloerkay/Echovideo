"""Exercise the same isolated application and demo identity as the local Vue launcher."""

import os

import pytest
from fastapi.testclient import TestClient

from echoagent.webdemo import application


@pytest.mark.parametrize("strict", [False, True])
def test_report_in_local_showcase(tmp_path, monkeypatch, strict):
    for key in list(os.environ):
        if key.startswith("ECHO_"):
            monkeypatch.delenv(key)
    (tmp_path / "index.html").write_text(
        '<head><title>EchoVideo</title></head><script src="/static/js/app.js"></script>', encoding="utf-8"
    )
    with TestClient(
        application(tmp_path, require_visual=strict),
        base_url="http://127.0.0.1",
        headers={"Authorization": "Bearer demo"},
    ) as client:
        assert "本地演示 · EchoVideo" in client.get("/agent").raise_for_status().text

        def ask(message, **previous):
            response = client.post("/api/agent/runs", json={"message": message, **previous})
            run = response.raise_for_status().headers["location"]
            assert client.get(run + "/events").text.count("event:DONE") == 1
            return client.get(run).raise_for_status().json()

        result = ask("给视频1001做一份观众反馈报告")
        if strict:
            assert result["status"] == "NEEDS_INPUT"
            assert "只看评论和弹幕" in result["clarification"]
            result = ask("只看评论和弹幕", sessionId=result["sessionId"], replyToRunId=result["runId"])
        assert result["status"] == "SUCCEEDED"
        assert result["task"]["specification"]["type"] == "audience.report"


def test_showcase_rejects_business_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("ECHO_ALLOW_PUBLISH", "1")
    with pytest.raises(ValueError, match="isolated"):
        application(tmp_path)
