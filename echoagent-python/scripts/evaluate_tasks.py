"""Compare two policies against a loopback provider. No scripted fallback or real user state."""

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

from evaluate_model import Probe, decisions, endpoint, isolated

from echoagent.business import SHANGHAI
from echoagent.config import Settings
from echoagent.service import Service

FIXTURE = Path(__file__).with_name("fixtures") / "turns_v8.json"


def measure(case, row, calls, draft, job, files):
    snap = row["snapshot"]
    classify, proposals, executions = decisions(row)
    events = row["events"]
    expected = case["expect"]
    idle = expected in ("clarify", "deny")
    required = {"clarify": "NEEDS_INPUT", "deny": "FAILED"}.get(expected, "SUCCEEDED")
    checks = {
        "terminal": snap["status"] == required
        and snap["errorCode"] == ("FORBIDDEN" if expected == "deny" else None),
        "events": all(e["sequence"] == i + 1 for i, e in enumerate(events))
        and [e["type"] for e in events].count("DONE") == 1
        and events[-1]["type"] == "DONE",
        "meter": len(calls) == snap["totalModelCalls"],
        "files": len(files) == int(expected in ("report", "feedback")),
        "no_other_writes": bool(draft) == (expected == "draft") and bool(job) == (expected == "feedback"),
    }
    receipts = row["evidence"]
    if idle:
        checks["no_dispatch"] = not (calls or receipts or executions or row["tools"])
    else:
        checks["native"] = bool(
            proposals
            and any(
                item["verdict"] == "ADMITTED"
                and any(t not in ("read_skill", "ask_clarification") for t in item["tools"])
                for item in proposals
            )
        )
        checks["account"] = str(row["meta"].get("videoId")) == "1001"
        checks["evidence"] = bool(receipts) and [e["id"] for e in receipts] == (snap.get("answer") or {}).get(
            "evidenceIds"
        )
    if case.get("classify"):
        checks["decision"] = classify == {"candidate": "video", "decision": "video"}
    start = (
        datetime.fromisoformat(snap["createdAt"])
        .astimezone(SHANGHAI)
        .replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    )
    if expected == "daily":
        wanted = [(start - timedelta(days=d)).date().isoformat() for d in case["days"]]
        facts = [e.get("data", {}) for e in receipts]
        checks["days"] = [v.get("date") for v in facts] == wanted
        checks["count"] = bool(facts) and all(
            str(d.get("videoId")) == "1001"
            and d.get("metric") == "bullet_count"
            and str(d.get("value")) == "128"
            for d in facts
        )
    elif expected in ("clip", "report", "draft"):
        fact = receipts[0].get("videoContent", {}) if receipts else {}
        checks["video"] = str(fact.get("videoId")) == "1001" and bool(fact.get("sourceVersion"))
        if "ms" in case:
            checks["ms"] = [fact.get("startMs"), fact.get("endMs")] == case["ms"]
        if expected == "draft":
            checks["preview"] = bool(
                draft
                and receipts
                and draft["kind"] == "COMMENT"
                and draft["state"] == "DRAFT"
                and len(draft["items"]) == 1
                and draft["basis"]["videoEvidenceId"] == receipts[0]["id"]
            )
    elif expected == "feedback":
        req = (job or {}).get("request", {})
        checks["scope"] = (
            req.get("sources") == case["sources"]
            and req.get("start") == (start - timedelta(days=1)).isoformat()
            and req.get("end") == start.isoformat()
        )
        checks["receipt"] = bool(
            job and receipts and job["evidence_id"] in [e["id"] for e in receipts] and job["phase"] == "READY"
        )
    if expected in ("report", "feedback"):
        checks["bound"] = bool(
            files
            and files[0]["id"] in ((snap.get("answer") or {}).get("text") or "")
            and files[0]["evidenceId"] in [e["id"] for e in receipts]
        )
    return dict(
        id=case["id"],
        expected=expected,
        status=snap["status"],
        error=snap.get("errorCode"),
        classification=classify,
        calls=len(calls),
        host_skill=row["meta"].get("hostSkill"),
        proposals=proposals,
        executions=executions,
        checks=checks,
        passed=all(checks.values()),
    )


async def run(cases, port, model, guided):
    if not port or not model:
        raise ValueError("Requires a loopback provider")
    base = endpoint(port, model)
    with isolated():
        adapter = Probe(base, True)
        config = Settings(
            model_url=base, model_name=model, model_token="unused", model_first=True, model_guided=guided
        )
        svc = Service(config, adapter)
        records = []
        try:
            await svc.start()
            p = await svc.bridge.principal("demo")
            for case in cases:
                adapter.calls.clear()
                rid = (await svc.create(p, {"message": case["message"]}, None))["runId"]
                if worker := svc.inflight.get(rid):
                    await worker
                # Read only our own synthetic store to inspect blocked results as well.
                row = await svc.store.get(p.owner, "runs", rid)
                draft = await svc.store.get(p.owner, "creator_drafts", rid)
                job = await svc.store.get(p.owner, "feedback_jobs", rid)
                files = await svc.store.get(p.owner, "artifacts", rid)
                result = measure(case, row, adapter.calls, draft, job, (files or {}).get("items", []))
                records.append(result)
                print(
                    "guided" if guided else "standard",
                    result["id"],
                    result["status"],
                    result["error"],
                    [k for k, v in result["checks"].items() if not v],
                    flush=True,
                )
        finally:
            await svc.close()
    return records


def summary(records):
    def tally(rows):
        return {"passed": sum(r["passed"] for r in rows), "total": len(rows)}

    return dict(
        all=tally(records),
        positive=tally([r for r in records if "native" in r["checks"]]),
        refusal=tally([r for r in records if "no_dispatch" in r["checks"]]),
        calls=sum(t["calls"] for t in records),
        errors=Counter(t["error"] for t in records if t["error"]),
    )


async def compare(args):
    cases = json.loads(FIXTURE.read_bytes())
    output = dict(
        model=args.model,
        transport="loopback",
        semantic_quality="NOT_ASSESSED",
        fixture_sha256=hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),
    )
    for name in ["guided"] if args.guided_only else ["standard", "guided"]:
        rows = await run(cases, args.local_port, args.model, name == "guided")
        output[name] = dict(summary=summary(rows), turns=rows)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-port", type=int, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--guided-only", action="store_true", help="Measure only the step-scoped policy on the same cases"
    )
    opts = parser.parse_args()
    if opts.output.exists():
        parser.error("Use a new output path")
    report = asyncio.run(compare(opts))
    opts.output.parent.mkdir(parents=True, exist_ok=True)
    with opts.output.open("x", encoding="utf-8") as fp:
        json.dump(report, fp, ensure_ascii=False, indent=2)
        fp.write("\n")
    for setting in ("standard", "guided"):
        if setting in report:
            print(setting, report[setting]["summary"])
    raise SystemExit(int(any(not t["passed"] for t in report["guided"]["turns"])))
