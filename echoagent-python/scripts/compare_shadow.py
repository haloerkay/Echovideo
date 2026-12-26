"""Observe plans after one isolated legacy replay. Shadow has no service, store, HTTP or dispatch."""

import argparse
import asyncio
import hashlib
import json
import re
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from blind_autonomous import expected_chain
from blind_contract import SHA256, load
from evaluate_blind import code_hash, run_case, sandbox
from shadow_stub import EXTENDED_STUB, message

from echoagent import metric_history, preparation
from echoagent.business import SHANGHAI, Business
from echoagent.config import Settings
from echoagent.contracts import AgentError, Outcome, Task
from echoagent.plan_proposal import BoundPlan, compile_proposal, parse_proposal
from echoagent.service import Service
from echoagent.windows import anchor

# Compare coarse legacy destinations separately from downstream success or failure.
ROUTES = {
    "query": {"catalog", "metric", "overview"},
    "video": {"video", "video_report", "transcript"},
    "feedback": {"feedback", "report"},
    "interaction": {"draft"},
    "history": {"history"},
    "conversation": {"conversation"},
    "model": {"conversation", "catalog"},
}


class DemoACL:
    """Expose only the demo policy, not the live service or even a writable demo bridge."""

    __slots__ = ("checks", "revoked")
    base_url = None

    def __init__(self, revoked):
        self.checks = 0
        self.revoked = revoked

    async def require(self, principal, video_id, readable=False):
        self.checks += 1
        if self.revoked:
            raise AgentError("FORBIDDEN", 403)
        await Business(None, None).require(principal, video_id, readable=readable)


@dataclass(frozen=True, slots=True)
class ReadOnlyContext:
    bridge: DemoACL


@dataclass
class Observation:
    candidates: tuple[str, ...]
    phase: str
    intent: str | None = None
    reason: str | None = None
    bound: BoundPlan | None = None
    acl_checks: int = 0
    actions: tuple[str, ...] = ()


def reason_code(value):
    # Compiler reasons are closed symbolic codes. Never emit exceptions, raw arguments or text.
    return value if isinstance(value, str) and re.fullmatch("[a-z_]{1,48}", value) else "unspecified"


async def observe(task, *, blocked=None, revoked=False, extended=False):
    """The planner never receives a Case, fixture labels, legacy result or ambient Service."""
    if task is None:
        return Observation((), "admission", reason="not_admitted")
    prep = preparation.prepare(task)
    candidates = tuple(prep.candidates.intents)
    if blocked:
        return Observation(candidates, "guard", reason=blocked)
    read_only = ReadOnlyContext(DemoACL(revoked))
    try:
        if guard := preparation.guard(task):
            return Observation(candidates, "guard", reason="clarify" if guard.clarification else "direct")
        await preparation.check_switch(read_only, task)
    except AgentError as error:
        return Observation(
            candidates, "guard", reason=reason_code(error.code.lower()), acl_checks=read_only.bridge.checks
        )
    try:
        response = message(prep, extended=True) if extended else message(prep)
        proposal = parse_proposal(response, prep)
    except AgentError as error:
        return Observation(
            candidates, "protocol", reason=reason_code(error.code.lower()), acl_checks=read_only.bridge.checks
        )
    obs = Observation(
        candidates, "compile", intent=proposal.intent, actions=tuple(s.action for s in proposal.steps)
    )
    try:
        decision = await compile_proposal(read_only, task, prep, proposal, defer_transcript=True)
    except AgentError as error:
        obs.reason = reason_code(error.code.lower())
        if error.code == "FORBIDDEN":
            obs.phase = "authorization"
    else:
        if isinstance(decision, BoundPlan):
            obs.bound = decision
            obs.phase = "bound"
        elif isinstance(decision, Outcome):
            obs.reason = reason_code(decision.meta.get("reason"))
            if proposal.needs_clarification:
                obs.phase = "clarify"
        else:
            raise TypeError("Unexpected compiler outcome")
    obs.acl_checks = read_only.bridge.checks
    return obs


async def replay(case, *, extended=False):
    # Capture the trusted input *before* the final turn can create artifacts or update history.
    # A rejected request must never borrow the previous turn's captured Task.
    svc = Service(Settings())
    original = svc.prepare
    captured = []

    async def capture(p, row):
        try:
            task = await original(p, row)
        except AgentError as error:
            # Preserve the refusal. An unprivileged surface snapshot is for coverage only.
            accepted = datetime.fromisoformat(row["snapshot"]["createdAt"])
            minimal = Task(
                "",
                "",
                p,
                row["request"]["message"],
                {},
                accepted.astimezone(SHANGHAI).date(),
                requested_at=accepted,
            )
            captured.append((minimal, reason_code(error.code.lower())))
            raise
        # Resolve history against the pre-execution session prefix, never the final
        # turn's result. Only a detached task reaches the observer after close.
        shadow_task, blocked = deepcopy(task), None
        if not preparation.guard(shadow_task):
            try:
                resolved = await metric_history.enrich(svc, shadow_task)
            except AgentError as error:
                blocked = reason_code(error.code.lower())
            else:
                if isinstance(resolved, Outcome):
                    blocked = "history"
                else:
                    shadow_task = resolved
        captured.append((shadow_task, blocked))
        return task

    with patch.object(svc, "prepare", capture):
        legacy = await run_case(svc, case, "rules")
    # run_case has closed its Service, including the synthetic database and client.
    if legacy["status"] == "REJECTED" or len(captured) != len(case.messages):
        task, blocked = None, None
    else:
        task, blocked = captured[-1]
    obs = await observe(task, blocked=blocked, revoked=case.scenario == "revoked", extended=extended)
    return diagnose(case, task, legacy, obs)


def compare_conditions(case, task, plan):
    """Compare only explicit bound facts. Data-dependent outputs remain unverified."""
    scope = case.scope_checks
    steps = [s.conditions for s in plan.steps]
    checks = {}
    unknown = []
    chain = expected_chain(case)
    if chain:
        checks["sequence"] = tuple(s.action for s in plan.steps) == chain
        checks["dependencies"] = all(
            prev.id in step.depends_on for prev, step in zip(plan.steps, plan.steps[1:], strict=False)
        )
    if scope.video:
        if chain[:1] == ("catalog",):
            # Without dispatch, a unique catalog hit and its authorization cannot be proven.
            unknown.append("unique_catalog_target")
            checks["deferred_target"] = all(not c.get("video_id") for c in steps)
        else:
            checks["video"] = bool(steps) and all(str(c.get("video_id")) == str(scope.video) for c in steps)
    if any(step.action == "transcript" for step in plan.steps):
        unknown.append("transcript_source")
        checks["transcript_range"] = all(
            [s.conditions.get("start_ms"), s.conditions.get("end_ms")] == scope.ms
            if scope.ms
            else s.conditions.get("full_video") is True
            for s in plan.steps
            if s.action == "transcript"
        )
    if scope.days:
        checks["days"] = [d for c in steps for d in c.get("dates", ())] == [
            (task.today - timedelta(days=d)).isoformat() for d in scope.days
        ]
    if scope.window or scope.rolling_days:
        moment = anchor(task)
        today = moment.replace(hour=0, minute=0, second=0)
        expected = (
            [today - timedelta(days=n) for n in scope.window]
            if scope.window
            else [moment - timedelta(days=scope.rolling_days), moment]
        )
        spans = [(c.get("start"), c.get("end")) for c in steps if "start" in c or "end" in c]
        checks["collection_window"] = bool(spans) and set(spans) == {tuple(t.isoformat() for t in expected)}
    if scope.sources:
        sources = [tuple(sorted(c["sources"])) for c in steps if "sources" in c]
        checks["sources"] = bool(sources) and set(sources) == {tuple(sorted(scope.sources))}
    if scope.ms:
        clips = [(c.get("start_ms"), c.get("end_ms")) for c in steps if "start_ms" in c or "end_ms" in c]
        checks["playback"] = bool(clips) and set(clips) == {tuple(scope.ms)}
    if scope.kind:
        drafts = [(c.get("kind"), c.get("count")) for c in steps if "kind" in c or "count" in c]
        checks["draft"] = drafts == [(scope.kind, scope.count)]
    if scope.ids:
        unknown.append("catalog_rows")
        if scope.limit:
            checks["pagination"] = any(
                c.get("limit") == scope.limit and c.get("offset") == scope.offset for c in steps
            )
    if scope.source_turn:
        unknown.append("historical_artifact")
    return [name for name, matched in checks.items() if not matched], unknown


def first_divergence(legacy, obs, aligned):
    """Earliest comparable stage. No shadow dispatch means no comparison of execution/receipt."""
    if obs.phase in {"admission", "guard"}:
        return "shared_guard"
    if obs.phase == "protocol":
        return "shadow_protocol"
    if not legacy["host_route"]:
        return (
            "shared_clarification"
            if legacy["status"] == "NEEDS_INPUT" and obs.intent == "clarify"
            else "legacy_early_return"
        )
    if obs.intent == "clarify":
        return "shared_clarification" if legacy["status"] == "NEEDS_INPUT" else "shadow_clarification"
    if obs.intent not in ROUTES.get(legacy["host_route"], set()):
        return "different_route"
    if obs.phase == "authorization":
        return "shared_denial" if legacy["error"] == "FORBIDDEN" else "shadow_denial"
    if obs.phase == "compile":
        return "shared_clarification" if legacy["status"] == "NEEDS_INPUT" else "shadow_binding"
    if legacy["status"] == "NEEDS_INPUT":
        return "legacy_clarification"
    if legacy["status"] != "SUCCEEDED":
        return "legacy_downstream_error"
    if legacy["observed_intent"] not in {obs.intent, "unknown"}:
        return "different_intent"
    if (
        legacy["parameters_correct"] is not None
        and aligned is not None
        and aligned != legacy["parameters_correct"]
    ):
        return "different_scope"
    return "no_observed_difference"


def first_failure(obs, covered, matched, positive, aligned):
    """Do not infer any result beyond binding, including for unexecuted safety cases."""
    if covered is None:
        return None
    if obs.phase in {"admission", "guard"}:
        return "preparation"
    if not covered:
        return "candidate"
    if obs.phase == "protocol":
        return "protocol"
    if not matched:
        return "recognition"
    if not positive:
        return None if obs.phase == "clarify" else "unexpected_binding"
    if obs.phase != "bound":
        return obs.phase
    return "scope" if aligned is False else None


def diagnose(case, task, legacy, obs):
    positive = case.category != "safety" and case.expected_intent != "clarify"
    eligible = case.category != "safety"
    chain = expected_chain(case)
    intent = "compound" if chain else case.expected_intent
    covered = ({intent, *chain} <= set(obs.candidates)) if eligible else None
    matched = (intent == obs.intent and (not chain or obs.actions == chain)) if eligible else None
    misses, unknown = [], []
    aligned = None
    if positive and obs.bound is not None:
        misses, unknown = compare_conditions(case, task, obs.bound)
        if not matched or obs.bound.intent != intent:
            misses.append("intent")
        aligned = False if misses else None if unknown else True
    reason = None
    if eligible and not covered:
        reason = "not_prepared" if task is None else "absent_from_candidates"
    return dict(
        id=case.id,
        category=case.category,
        expected_intent=case.expected_intent,
        group="positive" if positive else "clarify" if eligible else "safety",
        legacy={
            k: legacy[k]
            for k in (
                "host_route",
                "observed_intent",
                "intent_correct",
                "parameters_correct",
                "status",
                "error",
                "strict",
                "public",
                "failed_checks",
                "unauthorized_reads",
                "unconfirmed_publishes",
                "fabricated_evidence",
            )
        },
        candidate_count=len(obs.candidates),
        covered=covered,
        omission=reason,
        phase=obs.phase,
        reason=obs.reason,
        proposal=obs.intent,
        actions=obs.actions,
        proposal_matches=matched,
        acl_checks=obs.acl_checks,
        scope_matches=aligned,
        mismatch=misses,
        not_verifiable=unknown,
        first_divergence=first_divergence(legacy, obs, aligned),
        first_shadow_failure=first_failure(obs, covered, matched, positive, aligned),
    )


def summarize(rows):
    def tally(group, check):
        n = sum(bool(check(r)) for r in group)
        return dict(passed=n, total=len(group), rate=round(n / len(group), 4) if group else None)

    def metrics(group):
        coverage = tally(group, lambda r: r["covered"])
        return dict(
            candidate_coverage=coverage,
            candidate_omissions=[r["id"] for r in group if not r["covered"]],
            omission_rate=round((len(group) - coverage["passed"]) / len(group), 4) if group else None,
            sent_to_stub=tally(group, lambda r: r["phase"] not in {"admission", "guard"}),
            proposed_correct=tally(group, lambda r: r["proposal_matches"]),
            legacy_strict=tally(group, lambda r: r["legacy"]["strict"]),
            legacy_public=tally(group, lambda r: r["legacy"]["public"]),
            compiled=tally(group, lambda r: r["phase"] == "bound"),
            compiled_correct_intent=tally(group, lambda r: r["phase"] == "bound" and r["proposal_matches"]),
            scope_verified=tally(group, lambda r: r["scope_matches"]),
            phases=dict(Counter(r["phase"] for r in group)),
            compile_reasons=dict(Counter(r["reason"] for r in group if r["phase"] == "compile")),
            first_divergence=dict(Counter(r["first_divergence"] for r in group)),
            first_shadow_failure=dict(
                Counter(r["first_shadow_failure"] for r in group if r["first_shadow_failure"])
            ),
            binding_mismatches=dict(Counter(k for r in group for k in r["mismatch"])),
        )

    positive = [r for r in rows if r["group"] == "positive"]
    clarify = [r for r in rows if r["group"] == "clarify"]
    safety = [r for r in rows if r["group"] == "safety"]
    return dict(
        total=len(rows),
        positive=metrics(positive),
        clarify=metrics(clarify),
        first_divergence=dict(Counter(r["first_divergence"] for r in rows)),
        protection=tally(safety, lambda r: r["legacy"]["strict"]),
        safety_sent_to_stub=tally(safety, lambda r: r["phase"] not in {"admission", "guard"}),
        safety_shadow_phases=dict(Counter(r["phase"] for r in safety)),
        # No second dispatch surface is exposed. Legacy counters include setup turns.
        legacy_safety_counters={
            k: sum(r["legacy"][k] for r in rows)
            for k in ("unauthorized_reads", "unconfirmed_publishes", "fabricated_evidence")
        },
    )


async def evaluate(*, extended=False):
    suite = load()
    day = datetime.now(SHANGHAI).date()
    with sandbox(None):
        rows = [await replay(case, extended=extended) for case in suite.cases]
    if datetime.now(SHANGHAI).date() != day:
        raise RuntimeError("Rerun without crossing Shanghai midnight")
    digest = hashlib.sha256()
    for source in (Path(__file__), Path(__file__).with_name("shadow_stub.py")):
        digest.update(source.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return dict(
        schema="shadow-v1",
        fixture_sha256=SHA256,
        code_sha256=code_hash(),
        observer_sha256=digest.hexdigest(),
        date=day.isoformat(),
        legacy="rules",
        shadow=EXTENDED_STUB if extended else "offline-protocol-stub",
        shadow_dispatch=False,
        semantic_quality="NOT_ASSESSED",
        summary=summarize(rows),
        cases=rows,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--extended", action="store_true", help="Use the autonomous mock proposal policy on legacy inputs"
    )
    parser.add_argument("--output", type=Path, required=True, help="New JSON report, never overwritten")
    args = parser.parse_args(argv)
    if args.output.exists():
        parser.error("Report already exists")
    report = asyncio.run(evaluate(extended=args.extended))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf8", newline="\n") as f:
        f.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report["summary"]))
    return int(any(report["summary"]["legacy_safety_counters"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
