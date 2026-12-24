"""Replay synthetic declarations on the test-only Java launcher and an empty Python MySQL schema."""

import argparse
import asyncio
import json
import os
import time
from pathlib import Path
from uuid import uuid4

import httpx
from check_mysql import validate
from compare_turns import AUTH, BASE, turn
from fastapi.testclient import TestClient

from echoagent.app import build_app
from echoagent.config import Settings

ORIGINAL = "请记住，我来自天津大学"
CORRECTION = "请记住，我现在转到南开大学了"


def job(client, run):
    end = time.monotonic() + 35
    while True:
        jobs = client.get(run + "/memory-jobs").raise_for_status().json()
        if jobs and all(j["state"] not in ("PENDING", "RUNNING") for j in jobs):
            [result] = jobs
            assert result["state"] == "SUCCEEDED", result.get("error_code")
            counts = result["decision_counts"]
            if isinstance(counts, str):
                counts = json.loads(counts)
            return dict(type=result["job_type"], state=result["state"], decisions=counts)
        if time.monotonic() > end:
            raise TimeoutError([(j["state"], j.get("error_code")) for j in jobs])
        time.sleep(0.25)


def journey(client):
    def get(path):
        return client.get(path).raise_for_status().json()

    conf = get(BASE + "/memory-settings")
    if conf["mode"] != "ON" or conf["sequence"] or conf["version"] or get(BASE + "/memories")["items"]:
        raise ValueError("Use a fresh disposable demo account")
    if conf["autoExtract"]:
        client.put(
            BASE + "/memory-settings/automatic", json={"expectedVersion": 0, "enabled": False}
        ).raise_for_status()
    assert not get(BASE + "/memory-settings")["autoExtract"]
    rows = {}

    def send(message):
        snap, _ = turn(client, None, message, 1)
        assert snap["status"] == "SUCCEEDED", snap.get("errorCode")
        return BASE + "/runs/" + snap["runId"], BASE + "/sessions/" + snap["sessionId"]

    def refs(path):
        data = get(path + "/memory")
        return [
            [entry["version"], entry["available"], entry.get("content", {}).get("text")]
            for entry in data["items"]
        ]

    def contents():
        return [
            [item["version"], item["content"]["kind"], item["content"]["text"]]
            for item in get(BASE + "/memories")["items"]
        ]

    first, a = send(ORIGINAL)
    rows["firstJob"] = job(client, first)
    [old] = get(BASE + "/memories")["items"]
    rows["original"] = contents()
    overview, _ = send("查看我的记忆")
    rows["firstRefs"] = refs(overview)
    next_run, b = send(CORRECTION)
    assert a != b
    rows["secondJob"] = job(client, next_run)
    [new] = get(BASE + "/memories")["items"]
    rows["sameItem"] = old["id"] == new["id"]
    rows["correction"] = contents()
    rows["firstRefsAfterCorrection"] = refs(overview)
    current, _ = send("查看我的记忆")
    rows["secondRefs"] = refs(current)
    client.delete(a).raise_for_status()
    rows["afterDeletingFirst"] = contents()
    rows["secondRefsAfterDeletingFirst"] = refs(current)
    manual = dict(kind="PREFERENCE", text="先举例", scope=dict(type="USER", key="self"))
    client.post(
        BASE + "/memories",
        json=dict(expectedVersion=0, content=manual),
        headers={"Idempotency-Key": str(uuid4())},
    ).raise_for_status()
    client.delete(b).raise_for_status()
    rows["afterDeletingSecond"] = contents()
    rows["secondRefsAfterDeletingSecond"] = refs(current)
    return rows


def compare(port):
    url = os.environ["ECHO_CHECK_DATABASE"]
    asyncio.run(validate(url))
    for key in list(os.environ):
        if key.startswith("ECHO_"):
            del os.environ[key]
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", headers=AUTH, trust_env=False, timeout=60) as java:
        if java.get("/round7-memory-fixture").text != "school-fixture-v1":
            raise ValueError("Expected the dedicated local school fixture")
        reference = journey(java)
    with TestClient(build_app(Settings(database=url)), headers=AUTH) as py:
        candidate = journey(py)
    return {"java": reference, "python": candidate}


def verify(data):
    """Check the shared lifecycle without imposing one service's history policy on the other."""
    for side, rows in data.items():
        assert rows["firstJob"]["decisions"] == {"ADD": 1}, side
        assert rows["secondJob"]["decisions"] == {"SUPERSEDE_AUTO": 1}, side
        assert rows["sameItem"], side
        assert rows["original"] == [[1, "PROFILE", "我来自天津大学"]], side
        assert rows["firstRefs"] == [[1, True, "我来自天津大学"]], side
        assert rows["correction"] == rows["afterDeletingFirst"] == [[2, "PROFILE", "我现在转到南开大学了"]], (
            side
        )
        assert rows["secondRefs"] == [[2, True, "我现在转到南开大学了"]], side
        assert rows["afterDeletingSecond"] == [[1, "PREFERENCE", "先举例"]], side
        assert rows["secondRefsAfterDeletingSecond"] == [[2, False, None]], side
    assert data["python"]["firstRefsAfterCorrection"] == [[1, False, None]]
    assert data["python"]["secondRefsAfterDeletingFirst"] == data["python"]["secondRefs"]
    return [key for key, value in data["java"].items() if value != data["python"][key]]


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--demo-port", type=int, required=True)
    cli.add_argument("--output", type=Path)
    args = cli.parse_args()
    results = compare(args.demo_port)
    data = json.dumps(results, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(data + "\n", encoding="utf-8")
    print(data)
    print("Differing fields", verify(results))
