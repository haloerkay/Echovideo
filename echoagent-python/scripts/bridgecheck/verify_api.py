"""Exercise the Python HTTP surface through the running loopback Java reader and SQL."""

import json
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from echoagent.app import build_app
from echoagent.config import Settings


def headers(name):
    return {"Authorization": "Bearer " + Path(name).read_text()}


def submit(client, question, key):
    result = client.post("/api/agent/runs", json={"message": question}, headers={"Idempotency-Key": key})
    assert result.status_code == 202
    url = result.headers["Location"]
    stream = client.get(url + "/events").raise_for_status()
    events = [json.loads(line[5:]) for line in stream.iter_lines() if line.startswith("data:")]
    assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
    assert sum(e["type"] == "DONE" for e in events) == 1 and events[-1]["type"] == "DONE"
    snap = client.get(url).raise_for_status().json()
    assert snap["status"] == events[-1]["data"]["status"] == "SUCCEEDED", snap.get("errorCode")
    assert snap["totalModelCalls"] == 0
    [eid] = snap["answer"]["evidenceIds"]
    path = url + "/evidence/" + eid
    fact = client.get(path).raise_for_status().json()
    assert fact["owner"]["userId"] == "43" and fact["runId"] == snap["runId"]
    return url, path, fact, events


def visibility(mysql, deleted):
    # This script runs only in the new temporary database directory created by check.py.
    subprocess.run(
        [
            mysql / "bin/mysql",
            f"--defaults-file={Path('private.cnf').resolve()}",
            "--no-login-paths",
            "--protocol=SOCKET",
            f"--socket={Path('sql.sock').resolve()}",
            "-uroot",
            "bridgecheck",
        ],
        input=f"UPDATE video SET is_delete={int(deleted)} WHERE video_id=1001 AND user_id=43;".encode(),
        check=True,
    )


def verify(mysql, variant):
    port = int(Path("ready").read_text())
    cfg = Settings(
        bridge_url=f"http://127.0.0.1:{port}/api",
        database="sqlite+aiosqlite:///" + str(Path(variant, "agent.db").resolve()),
    )
    metrics = json.loads(Path(variant, "metrics.json").read_bytes())
    with TestClient(build_app(cfg), headers=headers("owner")) as client:
        for i, row in enumerate(metrics):
            prompt = f"查询视频{row['videoId']}在{row['date']}的弹幕数"
            _, _, fact, _ = submit(client, prompt, "metric." + str(i))
            data = fact["data"]
            assert data["value"] == int(row["value"]) and data["demo"] is False
            assert data["videoId"] == int(row["videoId"])
            for field in ("metric", "metricVersion", "date", "timezone", "complete", "source"):
                assert data[field] == row[field]
        day = metrics[0]["date"]
        next_day = date.fromisoformat(day) + timedelta(days=1)
        window = f"{day} 00:00 到 {next_day} 00:00"
        overview_files = []
        for vid, total, users in ((1001, 4, 2), (1004, 0, 0)):
            result, ev, evidence, _ = submit(client, f"统计视频{vid}从{window}的弹幕数", f"range.{vid}")
            analysis = evidence["analysis"]
            assert not analysis["demo"]
            assert analysis["totalMessages"] == total and analysis["uniqueSenders"] == users
            assert len(analysis["buckets"]) == 12 and sum(x["count"] for x in analysis["buckets"]) == total
            assert "audience" not in analysis and "samples" not in analysis
            assert analysis["query"] == {
                "videoId": vid,
                "start": f"{day}T00:00:00",
                "end": f"{next_day}T00:00:00",
            }
            if vid == 1001:
                overview_files += [result, ev]
        prompt = f"给视频1001生成{day}的观众反馈报告"
        url, evidence, fact, events = submit(client, prompt, "report")
        feedback = fact["feedback"]
        assert not feedback["demo"]
        assert (feedback["counts"]["comments"], feedback["counts"]["danmaku"]) == (5, 4)
        [report] = [e["data"]["url"] for e in events if e["type"] == "ARTIFACT_READY"]
        assert report.startswith(url + "/reports/")
        files = [
            *overview_files,
            url,
            url + "/events",
            url + "/artifacts",
            evidence,
            report,
            report + "/json",
        ]
        saved = {path: client.get(path).raise_for_status().content for path in files}
        [artifact] = json.loads(saved[url + "/artifacts"])
        assert artifact["evidenceId"] == fact["id"] and report.endswith("/" + artifact["id"])
        assert "反馈报告" in saved[report].decode()
        doc = json.loads(saved[report + "/json"])
        rows = {r["id"]: r for r in doc["originalSearchPool"]}
        assert len(rows) == doc["method"]["raw"] == 9 and doc["method"]["eligible"] == 7
        assert "C:9007199254740993" in rows
        assert rows["C:1"]["likes"] == 2 and rows["D:2"]["playbackMs"] == 12345
        assert "[phone]" in rows["C:3"]["text"] and "[email]" in rows["C:1"]["authorNickname"]
        assert doc["playback"]["omitted"] == 2
    with TestClient(build_app(cfg), headers=headers("owner")) as client:
        for path in files:
            assert client.get(path, headers=headers("other")).status_code == 404
            assert client.get(path).raise_for_status().content == saved[path]
        assert submit(client, prompt, "report")[0] == url
        try:
            visibility(mysql, True)
            for path in files:
                assert client.get(path).status_code == 403, path
        finally:
            visibility(mysql, False)
        assert client.get(report + "/json").raise_for_status().content == saved[report + "/json"]
    print(
        variant,
        "PASS Agent HTTP / Java JDBC. 3 metrics, 2 ranges, 1 report, SSE, restart, isolation, SQL revocation.",
    )


if __name__ == "__main__":
    verify(Path(sys.argv[1]), sys.argv[2])
