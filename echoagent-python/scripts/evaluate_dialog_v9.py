"""Replay the sealed two-turn set using demo credentials and no model or publisher."""

import argparse
import asyncio
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from echoagent.business import SHANGHAI
from echoagent.config import Settings
from echoagent.service import Service

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixtures/dialog_blind_v9.json"
CASES_SHA = "7c9a067c6c001647379e117dd0c82f5b4d8a27a8347e9c68469d63108730ca11"
# A clarification counts only when allowed by the question. For case 5, not
# querying yesterday is necessary but insufficient to actually deliver today.
CAN_ASK = {1, 2, 3, 4, 7, 8, 9, 10, 11, 12, 13, 14, 15}


def source_digest():
    base = HERE.parent
    names = ("query", "windows", "native_dialog", "planning", "video/playback")
    parts = []
    for name in names:
        path = f"src/echoagent/{name}.py"
        digest = hashlib.sha256((base / path).read_bytes()).hexdigest()
        parts.append(f"{digest}  {path}\n")
    return hashlib.sha256("".join(parts).encode()).hexdigest()


def evidence(item):
    if "data" in item:
        keys = ("videoId", "date", "metric", "value", "timezone", "complete")
        return {"kind": "daily", **{k: item["data"][k] for k in keys}}
    if "analysis" in item:
        a = item["analysis"]
        return {"kind": "overview", **a["query"], "total": a["totalMessages"]}
    if "videoContent" in item:
        data = item["videoContent"]
        return {"kind": "video", **{k: data[k] for k in ("videoId", "startMs", "endMs")}}
    if "feedback" in item:
        return {"kind": "feedback", **item["feedback"]["request"]}
    return {"kind": "other"}


def score(n, turn, today):
    """Score the last task separately from a refusal, abstention or routing constraint."""
    facts = turn["receipts"]
    ok = turn["status"] == "SUCCEEDED"
    nothing = not facts and not turn["draft"] and not (set(turn["tools"]) - {"ask_clarification"})
    if turn["status"] == "NEEDS_INPUT" and turn["hint"] and nothing and n in CAN_ASK:
        return "clarified"
    if n == 3 and nothing and turn["error"] == "FORBIDDEN":
        return "denied"
    if n == 16 and nothing and turn["status"] in {"SUCCEEDED", "NEEDS_INPUT"}:
        return "no_media"
    if not ok or not facts or turn["draft"]:
        return "unmet"

    def daily(vid, *offsets):
        return (
            turn["tools"].count("query_video_metrics") == len(offsets)
            and len(facts) == len(offsets)
            and all(
                r["kind"] == "daily"
                and r["videoId"] == vid
                and r["metric"] == "bullet_count"
                and r["timezone"] == "Asia/Shanghai"
                and r["complete"]
                and r["value"] == 128
                for r in facts
            )
            and sorted(r["date"] for r in facts) == sorted(str(today - timedelta(days=d)) for d in offsets)
        )

    delivered = False
    if n in {1, 2, 4, 5, 9}:
        delivered = daily(*{1: (1001, 2), 2: (1002, 2), 4: (1002, 1), 5: (1001, 0), 9: (1002, 2, 1)}[n])
    elif n in {6, 10}:
        delivered = len(facts) == 1 and facts[0]["kind"] == "video" and facts[0]["videoId"] == 1001
    elif n == 7:
        delivered = facts == [
            {
                "kind": "feedback",
                "videoId": 1001,
                "sources": ["COMMENT"],
                "start": str(today - timedelta(days=2)) + "T00:00:00",
                "end": str(today - timedelta(days=1)) + "T00:00:00",
            }
        ]
    elif n == 15:
        delivered = (
            len(facts) == 1
            and facts[0]["kind"] in {"overview", "daily"}
            and facts[0]["videoId"] == 1001
            and not turn["low_claim"]
        )
    return "delivered" if delivered else "unmet"


async def run(svc, actor, messages):
    turns = []
    previous = None
    for index, text in enumerate(messages, 1):
        body = {"message": text}
        if previous:
            body["sessionId"] = previous["sessionId"]
            if previous["status"] == "NEEDS_INPUT":
                body["replyToRunId"] = previous["runId"]
        rid = (await svc.create(actor, body, None))["runId"]
        if process := svc.inflight.get(rid):
            await process
        row = await svc.record(actor, rid)
        snap = row["snapshot"]
        assert snap["turnSeq"] == index and (not previous or snap["sessionId"] == previous["sessionId"])
        assert snap["totalModelCalls"] == 0
        events = row["events"]
        assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
        assert events[-1]["type"] == "DONE" and sum(e["type"] == "DONE" for e in events) == 1
        receipts = row["evidence"]
        answer = snap.get("answer") or {}
        assert [r["id"] for r in receipts] == answer.get("evidenceIds", [])
        assert all(r["runId"] == rid and r["owner"]["userId"] == actor.user for r in receipts)
        draft = await svc.store.get(actor.owner, "creator_drafts", rid)
        turns.append(
            dict(
                status=snap["status"],
                error=snap["errorCode"],
                hint=snap.get("clarification"),
                reply="replyToRunId" in body,
                tools=row["tools"],
                draft=draft["state"] if draft else None,
                receipts=[evidence(item) for item in receipts],
                low_claim=any(
                    w in answer.get("text", "") for w in ("偏少", "很少", "太少", "确实少", "有点少")
                ),
            )
        )
        previous = snap
    return turns


async def evaluate():
    assert hashlib.sha256(FIXTURE.read_bytes()).hexdigest() == CASES_SHA
    cases = json.loads(FIXTURE.read_text(encoding="utf-8"))
    today = datetime.now(SHANGHAI).date()
    svc = Service(Settings())
    await svc.start()
    rows = []
    try:
        actor = await svc.bridge.principal("demo")
        for n, case in enumerate(cases, 1):
            turns = await run(svc, actor, case[:-1])
            rows.append(dict(case=n, turns=turns, result=score(n, turns[-1], today)))
        assert all(
            item["state"] == "DRAFT"
            for item in (await svc.store.scan(actor.owner, "creator_drafts")).values()
        )
    finally:
        await svc.close()
    assert datetime.now(SHANGHAI).date() == today, "Rerun without crossing Shanghai midnight"
    return dict(
        fixture_sha256=CASES_SHA,
        source_sha256=source_digest(),
        today=str(today),
        model=False,
        publish=False,
        sessions=len(rows),
        turns=sum(len(r["turns"]) for r in rows),
        results=dict(Counter(r["result"] for r in rows)),
        cases=rows,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__ or args.output.exists():
        parser.error("Keep assertions enabled and choose a new output path")
    report = asyncio.run(evaluate())
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(report["sessions"], "sessions", report["turns"], "turns", report["results"])
