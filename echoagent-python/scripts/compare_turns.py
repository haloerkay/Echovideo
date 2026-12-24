"""Exercise linked sessions against two isolated demos, never a publication endpoint."""

import argparse
import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from echoagent.app import build_app
from echoagent.business import SHANGHAI
from echoagent.config import Settings

AUTH = {"Authorization": "Bearer demo-alice"}
BASE = "/api/agent"


def cases(today):
    day = today - timedelta(days=2)
    # A plus sign requests an explicit reply if the preceding run asked for input.
    return {
        "metric": [
            "查询视频1001昨天的弹幕数",
            "那前天呢？",
            f"查询视频1001在{day}的弹幕数",
            "重复上次的弹幕数",
        ],
        "clarify": ["昨天有多少条弹幕？", "+视频1001", f"那{day}呢？"],
        "correct": ["查询视频1001在2025-02-30的弹幕数", f"+{day}", "那昨天呢？"],
        "access": ["查询视频1001昨天的弹幕数", "查询视频1002昨天的弹幕数", "那前天呢？", "你能做什么？"],
        "sources": [
            "分析视频1001昨天的评论",
            "分析这条视频昨天的弹幕",
            "给视频1001出观众反馈报告，只看评论，排除弹幕",
            "查看上次报告",
        ],
        "choose": [
            "查视频1001昨天的弹幕数，然后只根据昨天的评论写一条弹幕草稿",
            "+第二项",
            "查询视频1001昨天的弹幕数",
        ],
        "topic": [
            "请用一句话解释电影中的长镜头，控制在40字以内。",
            "再用更通俗的话解释刚才的概念，只写一句。",
            "换个话题，什么是蒙太奇？",
            "再举一个这种剪辑手法的例子，只用两句话。",
            "改写上段。",
        ],
        "story": [
            "写个以小船为主角的故事",
            "继续写",
            "再来一段",
            "接着说",
            "展开说说",
            "继续写",
            "接着说",
            "回顾前面的故事",
            "请逐字复述上一轮的回答",
        ],
    }


def receipt(ev):
    data = ev.get("data") or {}
    if data.get("metric"):
        keys = ("videoId", "date", "metric", "value", "timezone", "complete")
        assert all(data.get(k) is not None for k in keys)
        return ["metric", *[str(data[k]) for k in keys]]
    if request := (ev.get("feedback") or {}).get("request"):
        q = request.get("query", request)
        return ["feedback", str(q["videoId"]), q["start"], q["end"], sorted(request["sources"])]
    if clip := ev.get("videoContent"):
        return ["clip", str(clip["videoId"]), clip["startMs"], clip["endMs"]]
    if analysis := ev.get("analysis"):
        q = analysis["query"]
        return ["overview", str(q["videoId"]), q["start"], q["end"], analysis["totalMessages"]]
    return None


def turn(client, previous, prompt, index):
    body = {"message": prompt.removeprefix("+")}
    if previous:
        body["sessionId"] = previous["sessionId"]
        if prompt.startswith("+") and previous["status"] == "NEEDS_INPUT":
            body["replyToRunId"] = previous["runId"]
    created = client.post(BASE + "/runs", json=body)
    assert created.status_code == 202, (index, created.status_code, created.text[:120])
    path = created.headers["location"]
    assert path.startswith(BASE + "/runs/")
    stream = client.get(path + "/events").raise_for_status()
    events = [json.loads(s[5:]) for s in stream.iter_lines() if s.startswith("data:")]
    snap = client.get(path).raise_for_status().json()
    assert not previous or snap["sessionId"] == previous["sessionId"]
    assert int(snap["turnSeq"]) == index
    assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
    assert [e for e in events if e["type"] == "DONE"] == [events[-1]]
    assert events[-1]["data"]["status"] == snap["status"]
    receipts = []
    for eid in (snap["answer"] or {}).get("evidenceIds", []):
        ev = client.get(path + "/evidence/" + eid).raise_for_status().json()
        receipts.append(receipt(ev))
    spec = (snap.get("task") or {}).get("specification") or {}
    return snap, {
        "reply": "replyToRunId" in body,
        "result": [snap["status"], snap["errorCode"], snap["stopReason"]],
        "task": spec.get("type"),
        "receipts": receipts,
        "trace": snap["traceId"],
        "hint": (snap.get("clarification") or "")[:90],
    }


def tool_names(spans):
    return sorted(
        s["attributes"]["tool.name"]
        for s in spans
        if s["attributes"].get("node.type") == "TOOL" and s["attributes"].get("tool.name")
    )


def archived(directory, ids):
    # Demo trace queries otherwise require a separate archive service. Only
    # examine traces created in this invocation and wait for their root spans.
    for _ in range(25):
        found = {tid: [] for tid in ids}
        complete = set()
        for file in directory.glob("spans*.jsonl*"):
            with file.open(encoding="utf-8") as f:
                for line in f:
                    if not line.endswith("\n"):
                        continue
                    span = json.loads(line)
                    tid = span.get("traceId")
                    if tid in found:
                        found[tid].append(span)
                        if span["name"] == "agent.run":
                            complete.add(tid)
        if complete == set(found):
            return {tid: tool_names(spans) for tid, spans in found.items()}
        time.sleep(0.2)
    raise RuntimeError(f"Missing Java root spans for {len(ids) - len(complete)} runs")


def compare(port, directory):
    for key in list(os.environ):
        if key.startswith("ECHO_"):
            del os.environ[key]
    today = datetime.now(SHANGHAI).date()
    rows = []
    with (
        httpx.Client(base_url=f"http://127.0.0.1:{port}", headers=AUTH, trust_env=False, timeout=90) as java,
        TestClient(build_app(Settings()), headers=AUTH) as py,
    ):
        for name, messages in cases(today).items():
            prior = [None, None]
            for n, prompt in enumerate(messages, 1):
                row = {"case": name, "turn": n, "message": prompt.removeprefix("+")}
                for i, (tag, client) in enumerate((("java", java), ("python", py))):
                    prior[i], result = turn(client, prior[i], prompt, n)
                    row[tag] = result
                    if tag == "python":
                        path = BASE + "/traces/" + result.pop("trace")
                        result["tools"] = tool_names(client.get(path).raise_for_status().json())
                rows.append(row)
    names = archived(directory, {r["java"]["trace"] for r in rows})
    for row in rows:
        result = row["java"]
        result["tools"] = names[result.pop("trace")]
    assert datetime.now(SHANGHAI).date() == today, "Rerun without crossing midnight"
    return rows


def check_python(rows, today):
    """Check user intent independently of agreement with a scripted peer."""
    dates = {
        "metric": [1, 2, 2, 2],
        "clarify": [None, 1, 2],
        "correct": [None, 2, 1],
        "access": [1, None, None, None],
        "choose": [None, None, 1],
    }
    yesterday = (today - timedelta(days=1)).isoformat() + "T00:00:00"
    end = today.isoformat() + "T00:00:00"
    for row in rows:
        case, n, result = row["case"], row["turn"], row["python"]
        key = case, n
        status, code, reason = result["result"]
        succeeded = status == "SUCCEEDED"
        idle = status == "NEEDS_INPUT" and not result["tools"] and not result["receipts"]
        offset = dates[case][n - 1] if case in dates else None
        if offset:
            day = (today - timedelta(days=offset)).isoformat()
            required = ["metric", "1001", day, "bullet_count", "128", "Asia/Shanghai", "True"]
            ok = succeeded and result["receipts"] == [required]
        elif case in {"topic", "story"}:
            # Asking for a video ID is a routing error even if both demos ask.
            ok = idle and ("对话模型" in result["hint"] or "普通对话原文" in result["hint"])
        elif key == ("access", 2):
            ok = code == "FORBIDDEN" and not result["receipts"]
        elif key == ("access", 4):
            ok = succeeded and reason == "FAQ_ANSWER"
        elif key == ("choose", 2):
            expected = ["feedback", "1001", yesterday, end, ["COMMENT"]]
            ok = (
                succeeded
                and result["task"] == "creator.draft"
                and expected in result["receipts"]
                and "prepare_danmaku_draft" in result["tools"]
            )
        elif case == "sources":
            if n <= 2:
                source = "COMMENT" if n == 1 else "DANMAKU"
                ok = succeeded and result["receipts"] == [["feedback", "1001", yesterday, end, [source]]]
            elif n == 3:
                ok = (
                    succeeded
                    and reason == "TOOL_DELIVERY"
                    and any(
                        r and r[:2] == ["feedback", "1001"] and r[-1] == ["COMMENT"]
                        for r in result["receipts"]
                    )
                )
            else:
                ok = succeeded and result["tools"] == ["read_report"]
        else:
            ok = idle
        reply = key in {("clarify", 2), ("correct", 2), ("choose", 2)}
        if not ok or result["reply"] != reply:
            raise AssertionError(f"Python turn failed: {case}/{n}")
    return len(rows)


def counts(rows):
    def match(key, selected):
        return [sum(r["java"][key] == r["python"][key] for r in selected), len(selected)]

    comparable = [
        r for r in rows if all(r[k]["receipts"] and None not in r[k]["receipts"] for k in ("java", "python"))
    ]
    domain = []
    for row in rows:
        pair = [
            [t for t in row[k]["tools"] if t not in {"read_skill", "ask_clarification"}]
            for k in ("java", "python")
        ]
        if any(pair):
            domain.append(pair[0] == pair[1])
    return {
        "sessions": len({r["case"] for r in rows}),
        "terminal": match("result", rows),
        "reply_mode": match("reply", rows),
        "task_when_either_present": match(
            "task", [r for r in rows if r["java"]["task"] or r["python"]["task"]]
        ),
        "scope_when_both_present": match("receipts", comparable),
        "domain_tool_names_when_either_present": [sum(domain), len(domain)],
        "tool_names_when_either_present": match(
            "tools", [r for r in rows if r["java"]["tools"] or r["python"]["tools"]]
        ),
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--demo-port", type=int, required=True, help="Port of a local isolated Java demo")
    cli.add_argument("--java-archive", type=Path, required=True, help="Demo trace archive directory")
    cli.add_argument("--output", type=Path, help="Optional JSON file with per-turn demo results")
    args = cli.parse_args()
    day = datetime.now(SHANGHAI).date()
    rows = compare(args.demo_port, args.java_archive)
    if args.output:
        args.output.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    else:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False))
    print(json.dumps({**counts(rows), "python_expectations_checked": check_python(rows, day)}))
