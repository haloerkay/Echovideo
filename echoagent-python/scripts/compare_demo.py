"""Cross-check two isolated demos. Never send business credentials or confirm writes."""

import argparse
import json
import os
from datetime import datetime, timedelta

import httpx
from fastapi.testclient import TestClient

from echoagent.app import build_app
from echoagent.business import SHANGHAI
from echoagent.config import Settings

BASE = "/api/agent"
AUTH = {"Authorization": "Bearer demo-alice"}
CHECKS = (
    "/models",
    "/models/metadata",
    "/capabilities",
    "/capabilities?videoId=1001",
    "/videos/mine",
    "/videos/1001/access",
    "/videos/1002/access",
)
CASES = [
    ("FAQ", "你能做什么？", None),
    ("metric", "查询视频1001昨天的弹幕数", None),
    ("followup", "那前天呢？", None),
    ("relative-day", "查询视频1001前天的弹幕数", None),
    (
        "explicit-day",
        "查询视频1001在" + (datetime.now(SHANGHAI).date() - timedelta(days=2)).isoformat() + "的弹幕数",
        None,
    ),
    ("page", "昨天的弹幕数呢？", "1001"),
    ("missing", "昨天有多少条弹幕？", None),
    ("forbidden", "查询视频1002昨天的弹幕数", None),
    ("overview", "这个视频有多少弹幕？", "1001"),
    ("report", "给视频1001做一份观众反馈报告", None),
]


def run(c, case, previous):
    label, msg, vid = case
    body = {"message": msg}
    if vid:
        body["context"] = {"videoId": vid}
    if label == "followup":
        body["sessionId"] = previous
    create = c.post(BASE + "/runs", json=body)
    assert create.status_code == 202, (label, create.status_code, create.text[:180])
    path = create.headers["location"]
    es = c.get(path + "/events").raise_for_status()
    seq = [json.loads(s[5:]) for s in es.iter_lines() if s.startswith("data:")]
    assert [e["sequence"] for e in seq] == list(range(1, len(seq) + 1))
    types = [e["type"] for e in seq]
    assert types[-1] == "DONE" and types.count("DONE") == 1
    snap = c.get(path).raise_for_status().json()
    assert seq[-1]["data"]["status"] == snap["status"]
    ids = (snap["answer"] or {}).get("evidenceIds", [])
    evidence = c.get(path + "/evidence/" + ids[0]).raise_for_status().json() if ids else {}
    data = evidence.get("data") or {}
    return snap["sessionId"], {
        "snapshot": sorted(snap),
        "answer": sorted(snap["answer"] or {}),
        "evidence": sorted(evidence),
        "result": [snap["status"], snap["errorCode"], snap["stopReason"]],
        "metric": [str(data.get(k)) for k in ("videoId", "date", "metric", "value", "timezone", "complete")],
        "events": sorted(set(types)),
        "text": (snap.get("answer") or {}).get("text", snap.get("clarification")),
    }


def compare(port, verbose, require_visual=False):
    for key in list(os.environ):
        if key.startswith("ECHO_"):
            del os.environ[key]
    required = []
    with (
        httpx.Client(base_url=f"http://127.0.0.1:{port}", headers=AUTH, trust_env=False, timeout=90) as java,
        TestClient(build_app(Settings(feedback_require_visual=require_visual)), headers=AUTH) as py,
    ):
        for path in CHECKS:
            a, b = (c.get(BASE + path) for c in (java, py))
            same = a.status_code == b.status_code and a.json() == b.json()
            print(path, a.status_code, b.status_code, "equal" if same else "different")
            if not same and verbose:
                print(" ", a.text[:300], b.text[:300])
        prior = [None, None]
        matches = 0
        for case in CASES:
            output = []
            for i, c in enumerate((java, py)):
                prior[i], result = run(c, case, prior[i])
                output.append(result)
            a, b = output
            diff = [k for k in a if a[k] != b[k]]
            matches += a["result"] == b["result"]
            print(case[0], a["result"], b["result"], "diff", ",".join(diff) or "none")
            if verbose:
                for k in diff:
                    if k == "snapshot":
                        print(" keys", set(a[k]) ^ set(b[k]))
                    else:
                        print(" ", k, str(a[k])[:135], str(b[k])[:135])
            if case[0] in ("metric", "page", "explicit-day"):
                required.append(
                    a["result"][0] == b["result"][0] == "SUCCEEDED"
                    and a["metric"] == b["metric"]
                    and a["metric"][3] != "None"
                )
    print(
        f"Terminal status/code/reason matches {matches}/{len(CASES)}. Three explicit metric checks:", required
    )
    assert all(required), "daily metric disagreement"


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument(
        "--demo-port",
        type=int,
        required=True,
        help="Port of an isolated local Java demo with no live providers",
    )
    cli.add_argument("--verbose", action="store_true")
    cli.add_argument(
        "--require-visual",
        action="store_true",
        help="Ask for consent to deliver text-only feedback when visuals are unavailable",
    )
    args = cli.parse_args()
    compare(args.demo_port, args.verbose, args.require_visual)
