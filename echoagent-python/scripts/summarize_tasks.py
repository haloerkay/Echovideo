"""Validate evaluate_tasks.py JSON files offline and print one Markdown row per policy."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

SUITES = {s: Path(__file__).with_name("fixtures") / f"turns_{s}.json" for s in ("v8", "v9", "phase3")}
MODES = {"rules": "规则", "standard": "普通工具", "guided": "分步工具"}
IDLE = ("clarify", "deny")
BASE = {"terminal", "events", "meter", "files", "no_other_writes"}
TASK = {
    "daily": {"days", "count"},
    "clip": {"video"},
    "report": {"video", "bound"},
    "draft": {"video", "preview"},
    "feedback": {"scope", "receipt", "bound"},
}
HEADER = (
    "文件 | 题集 | 模式 | 正例严格 | 正例公共 | 保护题 | ADAPTER_TIMEOUT | MODEL_UNAVAILABLE | "
    "正例 NEEDS_INPUT | 用量覆盖/请求 | 已报 token | 秒"
)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def number(value):
    require(type(value) is int and value >= 0, "expected a nonnegative integer")
    return value


def check_turn(turn, case, rules):
    expected = case["expect"]
    require(turn["expected"] == expected, "wrong expectation")
    required = BASE | ({"no_dispatch"} if expected in IDLE else {"account", "evidence"} | TASK[expected])
    if expected not in IDLE and not rules:
        required.add("native")
        if case.get("classify"):
            required.add("decision")
    if "ms" in case:
        required.add("ms")
    if case.get("kind") == "DANMAKU":
        required.add("playback")
    if case.get("topics"):
        required.add("topic_links")
    checks = turn["checks"]
    require(required == checks.keys() and all(type(x) is bool for x in checks.values()), "invalid checks")
    require(turn["passed"] is all(checks.values()), "passed disagrees with checks")
    status = {"clarify": "NEEDS_INPUT", "deny": "FAILED"}.get(expected, "SUCCEEDED")
    terminal = turn["status"] == status and turn["error"] == ("FORBIDDEN" if expected == "deny" else None)
    require(checks["terminal"] == terminal, "terminal disagrees with status or error")

    number(turn["elapsed_ms"])
    calls = number(turn["calls"])
    require(not rules or calls == 0, "model request in rules mode")
    usage = turn["usage"]
    reported = number(usage["usage.reported_calls"])
    require(number(usage["usage.attempted_calls"]) == calls, "wrong request count")
    require(number(usage["usage.unreported_calls"]) == calls - reported, "wrong usage coverage")
    complete = bool(reported) and reported == calls == len(turn["finished"])
    state = "REPORTED" if complete else "PARTIAL" if reported else "NOT_REPORTED"
    require(usage["usage.state"] == state and usage["usage.complete"] is complete, "wrong usage state")
    if reported:
        tokens = number(usage["usage.input_tokens"]) + number(usage["usage.output_tokens"])
        require(number(usage["usage.total_tokens"]) == tokens, "token counts disagree")
    else:
        require(usage.get("usage.total_tokens") is None, "token count without reported usage")


def summarize(block, cases, rules):
    turns = block["turns"]
    require([t["id"] for t in turns] == [c["id"] for c in cases], "wrong case IDs or order")
    for turn, case in zip(turns, cases, strict=True):
        try:
            check_turn(turn, case, rules)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{case['id']}: {exc}") from exc

    def tally(rows):
        return {"passed": sum(t["passed"] for t in rows), "total": len(rows)}

    positives = [t for t in turns if t["expected"] not in IDLE]
    protected = [t for t in turns if t["expected"] in IDLE]
    reported = sum(t["usage"]["usage.reported_calls"] for t in turns)
    tokens = sum(t["usage"]["usage.total_tokens"] for t in turns if t["usage"]["usage.reported_calls"])
    errors = Counter(t["error"] for t in turns if t["error"])
    stats = dict(
        all=tally(turns),
        positive=tally(positives),
        refusal=tally(protected),
        calls=sum(t["calls"] for t in turns),
        reported_calls=reported,
        reported_tokens=tokens if reported else None,
        elapsed_ms=sum(t["elapsed_ms"] for t in turns),
        errors=errors,
    )
    require(json.dumps(block["summary"], sort_keys=True) == json.dumps(stats, sort_keys=True), "bad summary")
    common = sum(all(v for k, v in t["checks"].items() if k not in ("native", "decision")) for t in positives)
    return [
        f"{stats['positive']['passed']}/{len(positives)}",
        f"{common}/{len(positives)}",
        f"{stats['refusal']['passed']}/{len(protected)}",
        errors["ADAPTER_TIMEOUT"],
        errors["MODEL_UNAVAILABLE"],
        sum(t["status"] == "NEEDS_INPUT" for t in positives),
        f"{reported}/{stats['calls']}",
        tokens if reported else "—",
        f"{stats['elapsed_ms'] / 1000:.1f}",
    ]


def rows(path):
    report = json.loads(path.read_bytes())
    suite = report["suite"]
    fixture = SUITES[suite].read_bytes()
    require(hashlib.sha256(fixture).hexdigest() == report["fixture_sha256"], "fixture SHA-256 mismatch")
    modes = [mode for mode in MODES if mode in report]
    rules = modes == ["rules"]
    structured = report["structured_guided"]
    require(modes and (rules or "rules" not in modes), "invalid policy combination")
    require(type(structured) is bool and (not structured or "guided" in modes), "invalid structured flag")
    require(report["transport"] == ("none" if rules else "loopback"), "invalid transport")
    require(report["model"] is None if rules else bool(report["model"]), "invalid model")
    cases = json.loads(fixture)
    for mode in modes:
        name = "结构化分步" if mode == "guided" and structured else MODES[mode]
        values = summarize(report[mode], cases, rules)
        yield " | ".join([path.name.replace("|", "\\|"), suite, name, *map(str, values)])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs="+")
    lines = [HEADER, " | ".join(["---"] * (HEADER.count("|") + 1))]
    for path in parser.parse_args(argv).reports:
        try:
            lines.extend(rows(path))
        except (OSError, KeyError, TypeError, ValueError, AttributeError) as exc:
            parser.error(f"{path}: {exc}")
    print("\n".join(f"| {line} |" for line in lines))


if __name__ == "__main__":
    main()
