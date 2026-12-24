"""Start a throwaway loopback-only demo and verify actual HTTP, including SSE."""

import json
import os
import socket
import threading
import time

import httpx
import uvicorn

from echoagent.app import build_app
from echoagent.config import Settings


def run(client, text, session=None, video="1001"):
    result = client.post(
        "/api/agent/runs", json={"message": text, "sessionId": session, "context": {"videoId": video}}
    )
    assert result.status_code == 202, result.text
    path = result.headers["location"]
    with client.stream("GET", path + "/events") as stream:
        events = [json.loads(line[5:]) for line in stream.iter_lines() if line.startswith("data:")]
    assert events[-1]["type"] == "DONE" and events[0]["sequence"] == 1
    snap = client.get(path).raise_for_status().json()
    assert snap["status"] == "SUCCEEDED", snap
    print(text, "→", snap["answer"]["text"][:90])
    return path, snap


def check(base):
    with httpx.Client(
        base_url=base, timeout=10, headers={"Authorization": "Bearer demo"}, trust_env=False
    ) as client:
        assert client.get("/health").json() == {"status": "ok", "mode": "demo", "model": False}
        path, first = run(client, "这条视频昨天有多少条弹幕？")
        assert client.get(path, headers={"Authorization": "Bearer other"}).status_code == 404
        assert "id:1\n" not in client.get(path + "/events", headers={"Last-Event-ID": "1"}).text
        next_path, second = run(client, "那前天呢？", first["sessionId"])

        def data(url, snap):
            return client.get(url + "/evidence/" + snap["answer"]["evidenceIds"][0]).json()["data"]

        assert data(path, first)["date"] != data(next_path, second)["date"]
        path, report = run(client, "给这条视频做一份观众反馈报告")
        artifact = client.get(path + "/artifacts").json()[0]["id"]
        url = path + "/reports/" + artifact
        assert client.get(url).raise_for_status().headers["content-type"].startswith("text/html")
        assert client.get(url + "/json").raise_for_status().json()["originalSearchPool"]
        run(client, "查看上次报告", report["sessionId"])
        run(client, "只看视频1001第10秒到第20秒发生了什么。")
        path, _ = run(client, "给视频1001生成评论草稿")
        assert client.get(path + "/creator-draft").json()["state"] == "DRAFT"


if __name__ == "__main__":
    for key in list(os.environ):
        if key.startswith("ECHO_"):
            del os.environ[key]
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(build_app(Settings()), access_log=False, log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.03)
            assert server.started
            check(f"http://127.0.0.1:{port}")
        finally:
            server.should_exit = True
            thread.join(5)
        assert not thread.is_alive()
        print("Loopback HTTP checks passed. Demo stopped.")
