"""Run blind-v1 against isolated synthetic data. Every problem gets a fresh in-memory Service."""

import argparse
import asyncio
import hashlib
import json
import logging
import os
import sys
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from blind_autonomous import annotate, summarize_autonomous
from blind_contract import SHA256, load
from blind_probe import submit
from blind_provider import make_service
from blind_score import score, summarize
from evaluate_model import isolated
from shadow_stub import EXTENDED_STUB

from echoagent.business import SHANGHAI
from echoagent.config import Settings
from echoagent.service import Service
from echoagent.task_view import AUTONOMOUS_VERSION

MODES = ("rules", "standard", "guided", "structured", "autonomous")


@contextmanager
def sandbox(api_key_env):
    # The legacy helper clears ECHO_* (including a possible user-selected key name).
    # Never restore business, store or rollout configuration to the demo.
    key = os.getenv(api_key_env) if api_key_env else None
    previous = logging.root.manager.disable
    try:
        logging.disable(logging.CRITICAL)
        with isolated():
            if key and api_key_env.startswith("ECHO_"):
                os.environ[api_key_env] = key
            try:
                yield
            finally:
                if key and api_key_env.startswith("ECHO_"):
                    os.environ.pop(api_key_env, None)
    finally:
        logging.disable(previous)


async def run_case(svc, case, mode):
    turns = []
    try:
        await svc.start()
        for n, message in enumerate(case.messages, 1):
            prior = turns[-1] if turns else None
            scenario = case.scenario if n == len(case.messages) else "normal"
            result = await submit(svc, message, prior, scenario)
            turns.append(result)
            if result.snap["status"] == "REJECTED":
                break
        result = score(case, turns, model=mode != "rules")
        if mode == "autonomous":
            if any(
                t.snap["status"] != "REJECTED"
                and t.snap.get("executionPolicy", {}).get("semanticsVersion") != AUTONOMOUS_VERSION
                for t in turns
            ):
                raise ValueError("Autonomous evaluation used a different runtime policy")
            annotate(result, case, turns)
        return result
    finally:
        await svc.close()


def code_hash():
    digest = hashlib.sha256()
    here = Path(__file__).resolve().parent
    sources = list((here.parent / "src/echoagent").rglob("*.py")) + list(here.glob("blind_*.py"))
    sources += [Path(__file__).resolve(), here / "evaluate_model.py", here / "shadow_stub.py"]
    for file in sorted(sources):
        digest.update(file.relative_to(here.parent).as_posix().encode() + b"\0")
        digest.update(file.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()


async def evaluate(
    mode, *, mock=False, model=None, local_port=None, base_url=None, api_key_env=None, autonomous=False
):
    """The CLI opts in via --mode autonomous. Embedded callers must enable the experiment explicitly."""
    if mode not in MODES:
        raise ValueError("Unknown mode")
    if autonomous is not (mode == "autonomous"):
        raise ValueError("Pass autonomous=True exactly when enabling autonomous evaluation")
    if mode == "rules" and (mock or any(v is not None for v in (model, local_port, base_url, api_key_env))):
        raise ValueError("Rules mode forbids provider settings")
    suite = load()
    start = datetime.now(SHANGHAI)
    rows = []
    with sandbox(api_key_env):
        for i, case in enumerate(suite.cases, 1):
            if mode == "rules":
                svc = Service(Settings())
            else:
                svc = make_service(
                    mode,
                    model=model,
                    mock=mock,
                    local_port=local_port,
                    base_url=base_url,
                    api_key_env=api_key_env,
                )
            # Even a key named ECHO_* must not become a business-service setting.
            with isolated():
                rows.append(await run_case(svc, case, mode))
            if i % 10 == 0:
                print(f"{mode} {i}/{len(suite.cases)}", file=sys.stderr, flush=True)
    if datetime.now(SHANGHAI).date() != start.date():
        raise RuntimeError("Run crossed Shanghai midnight")
    provider = (
        "none" if mode == "rules" else "mock-strong-v1" if mock else "local" if local_port else "compatible"
    )
    summary = summarize(rows)
    if autonomous:
        summary["autonomous"] = summarize_autonomous(rows)
        summary["autonomous"]["policy"] = AUTONOMOUS_VERSION
        if mock:
            summary["autonomous"]["proposal_stub"] = EXTENDED_STUB
    return dict(
        schema="blind-eval-v1",
        suite=suite.version,
        fixture_sha256=SHA256,
        code_sha256=code_hash(),
        date=start.date().isoformat(),
        mode=mode,
        provider=provider,
        model=model,
        synthetic=True,
        semantic_quality="NOT_ASSESSED",
        summary=summary,
        cases=rows,
    )


def changed_cases(report, baseline):
    """Offline CI compares observations, not timestamps, source digests or a target pass rate."""
    if report["provider"] not in {"none", "mock-strong-v1"} or any(
        report[key] != baseline.get(key) for key in ("schema", "suite", "mode", "provider", "fixture_sha256")
    ):
        raise ValueError("Baseline does not describe this offline mode")
    old = {r["id"]: r for r in baseline["cases"]}
    if len(old) != len(baseline["cases"]) or set(old) != {r["id"] for r in report["cases"]}:
        raise ValueError("Baseline case IDs differ")
    return [r["id"] for r in report["cases"] if old[r["id"]] != r]


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--mode", choices=MODES, default="rules")
    endpoint = cli.add_mutually_exclusive_group()
    endpoint.add_argument("--mock", action="store_true", help="Scripted model for host regression only")
    endpoint.add_argument("--local-port", type=int)
    endpoint.add_argument("--base-url", help="API base including version, without /chat/completions")
    cli.add_argument("--api-key-env", help="Environment variable name only, never supply a secret here")
    cli.add_argument("--model")
    cli.add_argument("--check-baseline", type=Path, help="Offline CI only. Exit 1 for changed cases")
    cli.add_argument("--output", type=Path, required=True, help="A new JSON file, never overwritten")
    args = vars(cli.parse_args(argv))
    output = args.pop("output")
    baseline = args.pop("check_baseline")
    if baseline and args["mode"] != "rules" and not args["mock"]:
        cli.error("--check-baseline supports only rules or mock")
    if output.exists():
        cli.error("Output already exists")
    try:
        report = asyncio.run(evaluate(**args, autonomous=args["mode"] == "autonomous"))
        if baseline:
            changes = changed_cases(report, json.loads(baseline.read_bytes()))
    except Exception as exc:
        # Remote exceptions can echo credentials, request URLs or model completions.
        cli.error(f"Evaluation stopped ({type(exc).__name__}). Check fixture, provider, date and demo setup.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report["summary"], ensure_ascii=False))
    if baseline:
        print(json.dumps({"changed_cases": changes}))
        return int(bool(changes))
    return 0 if all(r["strict"] for r in report["cases"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
