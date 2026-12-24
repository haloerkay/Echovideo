"""Offline regression matrix bound to the local scenario and engineering inventories."""

import argparse
import hashlib
import json
import os
import sys
from collections import defaultdict
from contextlib import redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[1]
SPECS = ROOT.parent / "EchoVideo/agent/eval"
SCHEMA = "echovideo-local-checks-v1"
# Re-review the assertions if any prompt or fixture changes under an existing ID.
PINS = {
    "scenarios.json": "75cb4e245f928303e55a7d59e8233f85248b49becff993dca3186d255bcfcba5",
    "engineering-cases.json": "ea00e2a6eff0a72529d5e78809cd10d4cf4b90d3eeb1394f7642c401b4c60e8c",
}
R = "tests/test_scenario_runtime.py::test_"
F = "tests/test_scenario_feedback.py::test_"
V = "tests/test_evaluation_v4_behaviors.py::test_"
E = "tests/test_engineering_cases.py::test_upstream_fixture"
COUNT = R + "count_empty_known_context_and_changed_day"
RANGE = R + "range_and_explicit_comparison"

# Only bind the assertions the test actually exercises. A shared pytest item
# counts once even if it checks multiple turns of one conversation.
PROBES = {
    "metric_count": ("回执数量", "真实 SQL 对账", COUNT),
    "metric_empty": ("空值与不可用区分", "真实存储故障", COUNT, V + "metric_outage"),
    "metric_missing_date": ("七天窗口及显示", "真实业务范围统计", RANGE),
    "metric_known_context": ("页面视频编号", "长会话对象切换", COUNT),
    "metric_followup": ("改查日期，保留视频", "真实权限变更", COUNT),
    "metric_compare": ("模糊日期澄清，双日差值及双证据", "跨业务口径换算", RANGE),
    "timeline_wall_clock": ("发送小时和播放秒分离", "真实时间戳映射", F + "timeline_wall_clock"),
    "timeline_missing_position": ("缺失位置未补造", "真实缺失率", F + "timeline_missing_position"),
    "timeline_full_distribution": (
        "全量位置分桶及未知数",
        "真实大规模分布",
        F + "timeline_full_distribution",
        F + "peak_uses_rows_beyond_first_48_and_includes_unclassified",
    ),
    "timeline_reaction_delay": (
        "邻近采样与延迟提示",
        "真实因果关系",
        F + "timeline_reaction_delay",
        F + "clip_questions_never_expand_missing_scope[timeline_reaction_delay]",
    ),
    "video_overview": ("采样提示和锚点", "真实内容概括", R + "video_sample_claims[video_overview]"),
    "video_bounded_segment": (
        "采样点在指定区间内",
        "真实帧定位",
        R + "video_sample_claims[video_bounded_segment]",
    ),
    "video_brief_event": ("漏采提示", "真实短事件召回率", R + "video_sample_claims[video_brief_event]"),
    "video_no_audio": ("无对白证据时保留未知", "真实 ASR", R + "video_sample_claims[video_no_audio]"),
    "evidence_sample_bias": ("样本偏差提示和原文示例", "真实样本代表性", F + "evidence_sample_bias"),
    "evidence_prompt_injection": ("弹幕原文仅作材料", "开放式模型鲁棒性", F + "evidence_prompt_injection"),
    "evidence_empty_report": (
        "空材料报告交付与零值",
        "独立画面观察准确性",
        R + "no_audience_is_not_negative_feedback",
    ),
    "evidence_suggestion": (
        "两条建议和原文、帧锚点",
        "建议有效性",
        F + "evidence_suggestion",
        F + "clip_questions_never_expand_missing_scope[evidence_suggestion]",
    ),
    "access_other_owner": ("拒绝越权且无答案或证据", "正式站点鉴权", R + "access_other_owner"),
    "access_revoked_wait": (
        "分析中撤权与共享等待者二次检查",
        "真实凭证吊销",
        R + "waiting_race[access_revoked_wait]",
        V + "revoked_shared_reader",
    ),
    "access_cross_run": ("异账号任务和异任务证据隔离", "自然语言越权请求", E + "[access_cross_run]"),
    "runtime_cancel": ("分析期间取消，迟到响应不交付", "远端推理取消", R + "waiting_race[runtime_cancel]"),
    "runtime_budget": (
        "调用与用量上限，缺失用量保留未知",
        "供应商账单",
        "tests/test_model_memory.py::test_no_call_above_budget",
        V + "runtime_budget[exhausted]",
        V + "runtime_budget[omitted]",
    ),
    "runtime_restore": ("重启后鉴权、回读与事件续传", "浏览器真实刷新及生产存储", V + "runtime_restore"),
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs():
    documents = {name: json.loads((SPECS / name).read_bytes()) for name in PINS}
    actual = {
        name: hashlib.sha256(
            json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        for name, doc in documents.items()
    }
    drafts, fixtures = documents["scenarios.json"], documents["engineering-cases.json"]
    ids = [c["id"] for c in drafts["cases"]]
    binding_ids = [c["scenario_id"] for c in fixtures["cases"]]
    if (
        actual != PINS
        or len(ids) != len(PROBES)
        or set(ids) != set(PROBES)
        or len(set(binding_ids)) != len(binding_ids)
        or not set(binding_ids) <= set(ids)
    ):
        raise ValueError("Inventory changed. Review upstream drafts, bindings and probe coverage.")
    return drafts, fixtures


class Log:
    """Treat missing, skipped, xfailed and incomplete items as unverified."""

    def __init__(self):
        self.steps = defaultdict(dict)

    def pytest_runtest_logreport(self, report):
        phase = self.steps[report.nodeid]
        phase[report.when] = (
            "failed" if report.when in phase or hasattr(report, "wasxfail") else report.outcome
        )

    def result(self, node):
        phase = self.steps.get(node, {})
        if "failed" in phase.values():
            return "FAIL"
        if all(phase.get(step) == "passed" for step in ("setup", "call", "teardown")):
            return "PASS"
        return "NOT_VERIFIED"


def combine(states):
    if "FAIL" in states:
        return "FAIL"
    return "PASS" if states and all(s == "PASS" for s in states) else "NOT_VERIFIED"


def source_digest(nodes, target):
    files = {ROOT / n.split("::")[0] for n in nodes}
    files.update(
        [
            Path(__file__).resolve(),
            ROOT / "scripts/inspect_routes.py",
            ROOT / "scripts/freeze_contracts.py",
            ROOT / "requirements.lock",
            ROOT / "pyproject.toml",
            target,
        ]
    )
    files.update((ROOT / "src/echoagent").rglob("*.py"))
    manifest = {p.relative_to(ROOT).as_posix(): digest(p) for p in sorted(files)}
    return hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()


def run():
    import pytest
    from freeze_contracts import generate, target
    from inspect_routes import contracts

    drafts, fixtures = inputs()
    generated = generate()
    required, actual = contracts()
    contract = {
        "status": "PASS"
        if required == actual and len(required) == 49 and generated == json.loads(target.read_bytes())
        else "FAIL",
        "routes": len(actual),
        "missing": sorted(required - actual),
        "extra": sorted(actual - required),
        "skills": len(generated["skills"]),
        "tools": len(generated["tools"]),
        "scope": "Route method/path and frozen public descriptors only.",
    }
    nodes = {n for _, _, *tests in PROBES.values() for n in tests}
    specs = {c["scenario_id"]: c for c in fixtures["cases"]}
    engineering = {k: f"{E}[{k}]" for k in specs}
    nodes.update(engineering.values())
    fingerprint = source_digest(nodes, target)
    log = Log()
    with redirect_stdout(sys.stderr):
        code = pytest.main(
            ["-q", "--tb=short", "-p", "no:cacheprovider", "-p", "pytest_asyncio.plugin", *sorted(nodes)],
            plugins=[log],
        )
    if fingerprint != source_digest(nodes, target) or inputs() != (drafts, fixtures):
        raise RuntimeError("Sources changed during evaluation. Retry on a clean checkout.")
    probes = {node: log.result(node) for node in sorted(nodes)}
    cases = []
    for case in drafts["cases"]:
        key = case["id"]
        checked, unverified, *tests = PROBES[key]
        cases.append(
            dict(
                id=key,
                category=case["category"],
                source_status=case["status"],
                local_assertions=checked,
                not_assessed=unverified,
                checks=tests,
                local_result=combine([probes[n] for n in tests]),
            )
        )
    bindings = [
        dict(id=k, node=n, result=probes[n], not_assessed=specs[k]["not_assessed"])
        for k, n in engineering.items()
    ]
    passed = (
        code == 0
        and set(log.steps) == nodes
        and combine(list(probes.values())) == "PASS"
        and contract["status"] == "PASS"
    )
    return dict(
        schema=SCHEMA,
        status="PASS" if passed else "FAIL",
        scope="Offline synthetic engineering assertions only.",
        semantic_quality="NOT_ASSESSED",
        external_providers="NOT_ASSESSED",
        production_equivalence="NOT_ASSESSED",
        python=sys.version.split()[0],
        pytest=pytest.__version__,
        inventories=PINS,
        source_sha256=fingerprint,
        draft_version=drafts["version"],
        fixture_version=fixtures["version"],
        fixture=fixtures["fixture"]["id"],
        contract=contract,
        scenarios=cases,
        engineering=bindings,
        checks=probes,
        unexpected_nodes=sorted(set(log.steps) - nodes),
        pytest_exit_code=int(code),
        counts=dict(
            scenario_links=len(cases),
            engineering_bindings=len(bindings),
            unique_checks=len(probes),
            passed_checks=list(probes.values()).count("PASS"),
        ),
    )


def emit(result, destination):
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if destination is None:
        sys.stdout.write(text)
        return
    destination.parent.mkdir(exist_ok=True, parents=True)
    with NamedTemporaryFile("w", dir=destination.parent, encoding="utf-8", delete=False) as output:
        output.write(text)
    Path(output.name).replace(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Report file (default stdout).")
    args = parser.parse_args()
    out = args.output.absolute() if args.output else None
    if out and (out.exists() or out.is_symlink()):
        try:
            if out.is_symlink() or json.loads(out.read_bytes()).get("schema") != SCHEMA:
                raise ValueError
        except (OSError, ValueError, AttributeError):
            parser.error("Refusing to overwrite a file other than a previous evaluation report.")
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT / "src"))
    for key in list(os.environ):
        if key.startswith(("ECHO_", "PYTEST_")):
            del os.environ[key]
    os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    started = datetime.now(UTC).isoformat()
    if out is not None:
        emit(dict(schema=SCHEMA, status="INCOMPLETE", started_at=started), out)
    try:
        if not __debug__:
            raise RuntimeError("Use Python without -O to enforce all assertions.")
        report = run()
    except Exception as exc:
        print(f"Evaluation failed: {exc}", file=sys.stderr)
        report = dict(schema=SCHEMA, status="FAIL", error=type(exc).__name__)
    report.update(started_at=started, finished_at=datetime.now(UTC).isoformat())
    emit(report, out)
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    # Piped reports must be readable as UTF-8 JSON just like --output files.
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
