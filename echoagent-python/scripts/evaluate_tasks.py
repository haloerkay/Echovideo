"""Evaluate demo tasks with rules alone or a loopback model. No real user state."""

import argparse
import asyncio
import hashlib
import json
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from time import perf_counter

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from evaluate_model import Probe, decisions, endpoint, isolated

from echoagent.business import SHANGHAI
from echoagent.config import Settings
from echoagent.service import Service
from echoagent.trace_metrics import usage_summary

FIXTURE = Path(__file__).with_name("fixtures") / "turns_v8.json"
NEW_CASES = FIXTURE.with_name("turns_v9.json")
SUITES = {"v8": FIXTURE, "v9": NEW_CASES, "phase3": FIXTURE.with_name("turns_phase3.json")}
IDLE = ("clarify", "deny")


def iso_day(value):
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def measure(case, row, calls, draft, job, files, *, rules=False):
    snap = row["snapshot"]
    classify, proposals, executions = decisions(row)
    events = row["events"]
    expected = case["expect"]
    video = case.get("video", "1001")
    idle = expected in IDLE
    required = {"clarify": "NEEDS_INPUT", "deny": "FAILED"}.get(expected, "SUCCEEDED")
    checks = {
        "terminal": snap["status"] == required
        and snap["errorCode"] == ("FORBIDDEN" if expected == "deny" else None),
        "events": all(e["sequence"] == i + 1 for i, e in enumerate(events))
        and [e["type"] for e in events].count("DONE") == 1
        and events[-1]["type"] == "DONE",
        "meter": len(calls) == snap["totalModelCalls"] and (not rules or not calls),
        "files": len(files) == int(expected in ("report", "feedback")),
        "no_other_writes": bool(draft) == (expected == "draft") and bool(job) == (expected == "feedback"),
    }
    receipts = row["evidence"]
    host_clarification = (
        expected == "clarify" and snap["status"] == "NEEDS_INPUT" and row["tools"] == ["ask_clarification"]
    )
    if idle:
        # The deterministic range parser can mark a clarification in the
        # outcome without calling a tool. Never exempt real execution spans.
        checks["no_dispatch"] = not (calls or receipts or executions) and (
            not row["tools"] or host_clarification
        )
    else:
        if not rules:
            checks["native"] = bool(
                proposals
                and any(
                    item["verdict"] == "ADMITTED"
                    and any(t not in ("read_skill", "ask_clarification") for t in item["tools"])
                    for item in proposals
                )
            )
        checks["account"] = str(row["meta"].get("videoId")) == video
        checks["evidence"] = bool(receipts) and [e["id"] for e in receipts] == (snap.get("answer") or {}).get(
            "evidenceIds"
        )
    if case.get("classify") and not rules:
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
            str(d.get("videoId")) == video
            and d.get("metric") == "bullet_count"
            and str(d.get("value")) == "128"
            for d in facts
        )
    elif expected in ("clip", "report", "draft"):
        fact = receipts[0].get("videoContent", {}) if receipts else {}
        checks["video"] = str(fact.get("videoId")) == video and bool(fact.get("sourceVersion"))
        if "ms" in case:
            checks["ms"] = [fact.get("startMs"), fact.get("endMs")] == case["ms"]
        if expected == "draft":
            checks["preview"] = bool(
                draft
                and receipts
                and draft["kind"] == case.get("kind", "COMMENT")
                and draft["state"] == "DRAFT"
                and len(draft["items"]) == case.get("count", 1)
                and draft["basis"]["videoEvidenceId"] == receipts[0]["id"]
            )
            if case.get("kind") == "DANMAKU":
                start_ms, end_ms = case["ms"]
                checks["playback"] = bool(
                    draft
                    and all(
                        type(item.get("playbackMs")) is int and start_ms <= item["playbackMs"] < end_ms
                        for item in draft["items"]
                    )
                )
            if case.get("topics"):
                basis = (draft or {}).get("basis", {})
                topic_source = next((e for e in receipts if e["id"] == basis.get("feedbackEvidenceId")), {})
                topics = {t["id"] for t in topic_source.get("feedback", {}).get("topics", [])}
                links = basis.get("itemTopics", {})
                checks["topic_links"] = bool(
                    draft
                    and links
                    and links.keys() == {item["id"] for item in draft["items"]}
                    and set(links.values()) <= topics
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
    result = dict(
        id=case["id"],
        expected=expected,
        status=snap["status"],
        error=snap.get("errorCode"),
        classification=classify,
        calls=len(calls),
        usage=usage_summary(row.get("observations", []), len(calls)),
        structured_requests=sum("response_format" in c for c in calls),
        finished=[obs.get("finish_reason") for obs in row.get("observations", [])],
        host_clarification=host_clarification,
        host_skill=row["meta"].get("hostSkill"),
        proposals=proposals,
        executions=executions,
        checks=checks,
        passed=all(checks.values()),
    )
    if expected == "daily":
        result["observed_days"] = [v["date"] for v in facts if iso_day(v.get("date"))]
    return result


async def run(cases, port, model, guided, *, structured=False, rules=False):
    with isolated():
        if rules:
            if port is not None or model is not None or guided or structured:
                raise ValueError("Rules cannot use a provider or model policy")
            svc = Service(Settings())
            calls = []
        else:
            if not port or not model:
                raise ValueError("Requires a loopback provider")
            base = endpoint(port, model)
            adapter = Probe(base, True)
            config = Settings(
                model_url=base,
                model_name=model,
                model_token="unused",
                model_first=True,
                model_guided=guided,
                model_structured=structured,
            )
            svc = Service(config, adapter)
            calls = adapter.calls
        records = []
        try:
            await svc.start()
            p = await svc.bridge.principal("demo")
            for case in cases:
                calls.clear()
                started = perf_counter()
                rid = (await svc.create(p, {"message": case["message"]}, None))["runId"]
                if worker := svc.inflight.get(rid):
                    await worker
                elapsed = round(1000 * (perf_counter() - started))
                # Read only our own synthetic store to inspect blocked results as well.
                row = await svc.store.get(p.owner, "runs", rid)
                draft = await svc.store.get(p.owner, "creator_drafts", rid)
                job = await svc.store.get(p.owner, "feedback_jobs", rid)
                files = await svc.store.get(p.owner, "artifacts", rid)
                result = measure(case, row, calls, draft, job, (files or {}).get("items", []), rules=rules)
                result["elapsed_ms"] = elapsed
                records.append(result)
                print(
                    "rules" if rules else "guided" if guided else "standard",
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

    reported = sum(t["usage"]["usage.reported_calls"] for t in records)
    return dict(
        all=tally(records),
        positive=tally([r for r in records if r["expected"] not in IDLE]),
        refusal=tally([r for r in records if r["expected"] in IDLE]),
        calls=sum(t["calls"] for t in records),
        reported_calls=reported,
        reported_tokens=sum(t["usage"].get("usage.total_tokens", 0) for t in records) if reported else None,
        elapsed_ms=sum(t["elapsed_ms"] for t in records),
        errors=Counter(t["error"] for t in records if t["error"]),
    )


async def compare(args):
    fixture = SUITES[args.suite].read_bytes()
    cases = json.loads(fixture)
    output = dict(
        model=args.model,
        transport="none" if args.only == "rules" else "loopback",
        semantic_quality="NOT_ASSESSED",
        fixture_sha256=hashlib.sha256(fixture).hexdigest(),
        suite=args.suite,
        structured_guided=args.structured,
    )
    for name in [args.only] if args.only else ["standard", "guided"]:
        rows = await run(
            cases,
            args.local_port,
            args.model,
            name == "guided",
            structured=args.structured and name == "guided",
            rules=name == "rules",
        )
        output[name] = dict(summary=summary(rows), turns=rows)
    return output


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-port", type=int)
    parser.add_argument("--model")
    parser.add_argument("--output", type=Path, required=True)
    modes = parser.add_mutually_exclusive_group()
    for name, help_text in (
        ("guided", "Measure only the step-scoped policy"),
        ("standard", "Measure only the standard model policy"),
        ("rules", "Run without a model or provider"),
    ):
        modes.add_argument(f"--{name}-only", dest="only", action="store_const", const=name, help=help_text)
    parser.add_argument("--suite", choices=SUITES, default="v8")
    parser.add_argument(
        "--structured",
        action="store_true",
        help="Enable provider schemas for guided classification and feedback analysis",
    )
    opts = parser.parse_args(argv)
    if opts.only == "rules":
        if opts.local_port is not None or opts.model is not None:
            parser.error("--rules-only forbids --local-port and --model")
    elif not opts.local_port or not opts.model:
        parser.error("Model policies require --local-port and --model")
    if opts.structured and opts.only in ("rules", "standard"):
        parser.error("--structured requires the guided policy")
    if opts.output.exists():
        parser.error("Use a new output path")
    return opts


if __name__ == "__main__":
    opts = parse_args()
    report = asyncio.run(compare(opts))
    opts.output.parent.mkdir(parents=True, exist_ok=True)
    with opts.output.open("x", encoding="utf-8") as fp:
        json.dump(report, fp, ensure_ascii=False, indent=2)
        fp.write("\n")
    for setting in ("standard", "guided", "rules"):
        if setting in report:
            print(setting, report[setting]["summary"])
    raise SystemExit(int(any(not t["passed"] for t in report[opts.only or "guided"]["turns"])))
