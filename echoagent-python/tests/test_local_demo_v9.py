"""Integration through the same app and HTTP provider boundaries as the Vue launcher."""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from echoagent.webdemo import application


@pytest.fixture
def built(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.startswith("ECHO_"):
            monkeypatch.delenv(key)
    (tmp_path / "index.html").write_text(
        '<head><title>EchoVideo</title></head><script src="/static/js/app.js"></script>', encoding="utf-8"
    )
    return tmp_path


def test_showcase_local_provider_cannot_receive_website_token_or_publish(built, monkeypatch):
    requests = []

    class Provider(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(
                (
                    self.path,
                    self.headers.get("Authorization"),
                    json.loads(self.rfile.read(int(self.headers["Content-Length"]))),
                )
            )
            body = json.dumps(
                {
                    "choices": [
                        {"message": {"role": "assistant", "content": "你好呀！"}, "finish_reason": "stop"}
                    ]
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    with HTTPServer(("127.0.0.1", 0), Provider) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            app = application(built, local_port=server.server_port, model="local-test", structured=True)
            with TestClient(
                app, base_url="http://127.0.0.1", headers={"Authorization": "Bearer demo"}
            ) as client:
                assert client.get("/health").json()["model"] is True
                url = (
                    client.post("/api/agent/runs", json={"message": "你好，请先打个招呼"})
                    .raise_for_status()
                    .headers["location"]
                )
                assert "event:DONE" in client.get(url + "/events").text
                result = client.get(url).json()
                assert result["status"] == "SUCCEEDED"
                policy = result["executionPolicy"]
                assert policy["foreground"]["structuredOutputs"] == "v1"
                assert policy["business"]["publishEnabled"] is False
                assert policy["business"]["preferencesEnabled"] is False
        finally:
            server.shutdown()
            thread.join(5)
    assert len(requests) == 1
    route, auth, body = requests[0]
    assert route == "/v1/chat/completions" and body["model"] == "local-test"
    assert auth != "Bearer demo" and "Bearer demo" not in str(body)


@pytest.mark.parametrize(
    "options",
    [
        dict(local_port=0, model="local"),
        dict(local_port=8210, model="local"),
        dict(local_port=8899, model="https://external.invalid"),
        dict(local_port=8899, model="local/../../config"),
        dict(local_port=8899),
        dict(model="local"),
        dict(structured=True),
    ],
)
def test_invalid_endpoint_never_switches_to_a_different_demo(built, options):
    with pytest.raises(ValueError):
        application(built, **options)


def test_launcher_preflight_accepts_explicit_loopback_only():
    import subprocess
    import sys
    from pathlib import Path

    script = Path(__file__).resolve().parents[2] / "scripts/run_site.py"

    def check(*args):
        return subprocess.run([sys.executable, str(script), *args, "--check"], capture_output=True, text=True)

    assert check("assistant", "--local-port", "8210", "--model", "local").returncode == 2
    assert check("dev", "--local-port", "18636", "--model", "local").returncode == 2
    probe = check("assistant", "--local-port", "18636", "--model", "local", "--structured")
    # Environment checks can fail without Node or with the demo port in use. Argument parsing must pass.
    assert probe.returncode in (0, 1) and "unrecognized arguments" not in probe.stderr
