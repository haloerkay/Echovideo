"""Independent examples for the plan-v1 double, offline replay and v3 chain attribution."""

import json
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from echoagent.contracts import Principal, Task
from echoagent.plan_proposal import parse_proposal
from echoagent.preparation import prepare


@pytest.fixture
def harness(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import blind_autonomous
    import blind_probe
    import compare_shadow
    import shadow_stub

    return SimpleNamespace(
        policy=blind_autonomous, probe=blind_probe, shadow=compare_shadow, mock=shadow_stub
    )


def sample(text):
    return Task(
        "run",
        "session",
        Principal("demo", "creator", "demo"),
        text,
        {},
        date(2026, 5, 9),
        requested_at=datetime(2026, 5, 9, 2, tzinfo=UTC),
    )


@pytest.mark.parametrize(
    ("text", "actions", "count"),
    [
        ("给我视频731第10到20秒的转写。", ["transcript"], None),
        ("视频731第10到20秒的逐字稿与镜头。", ["transcript", "video"], None),
        ("视频731第10到20秒的画面及对白。", ["video", "transcript"], None),
        ("第10到20秒只看转写，不要画面。", ["transcript"], None),
        ("仅用评论，结合画面生成观众反馈报告。", ["report"], None),
        ("根据转写和画面给我视频内容报告。", ["video_report"], None),
        ("按标题搜索我的投稿“查昨天弹幕数”，然后查前天的弹幕条数。", ["catalog", "metric"], None),
        ("先看第8到13秒的镜头，再拟三条评论草稿。", ["video", "draft"], 3),
        ("先查昨天弹幕数，随后分析画面，最后准备五条弹幕草稿。", ["metric", "video", "draft"], 5),
        ("查昨天弹幕数，然后分析画面，然后生成报告，最后拟三条评论草稿。", [], None),
        ("先查昨天弹幕数，然后要么分析画面要么拟三条评论草稿。", [], None),
    ],
)
def test_visible_cues_preserve_order_dependencies_and_output_count(harness, text, actions, count):
    prep = prepare(sample(text))
    proposal = parse_proposal(harness.mock.message(prep, extended=True), prep)
    assert [s.action for s in proposal.steps] == actions
    assert proposal.needs_clarification == (not actions)
    for n, step in enumerate(proposal.steps):
        assert step.depends_on == ((f"s{n}",) if n else ())
        assert step.count == (count if step.action == "draft" else None)
    if len(actions) > 1:
        assert proposal.intent == "compound"
        facts = {f.ref: f.value for f in prep.facts}
        names = set(prep.candidates.intents) - {actions[-1]}
        assert harness.mock.propose(facts, names, extended=True)["needs_clarification"]


@pytest.mark.parametrize("message", ["最早那次的日期。", "用最初那部视频。", "第一条视频。"])
def test_followup_requires_visible_history(harness, message):
    def infer(**facts):
        return harness.mock.propose({"message": message, **facts}, ["clarify", "metric"], extended=True)

    assert infer()["intent"] == "clarify"
    assert infer(history_kind="metric")["intent"] == "metric"
    assert infer(history_kind="draft")["intent"] == "clarify"


async def test_shadow_transcript_defers_source_even_when_interval_is_bound(harness):
    task = sample("请读取视频1001第3秒至第9秒的转写")
    result = await harness.shadow.observe(task, extended=True)
    assert result.phase == "bound"
    scope = SimpleNamespace(
        video=1001,
        ms=[3000, 9000],
        days=None,
        window=None,
        rolling_days=None,
        sources=None,
        kind=None,
        ids=None,
        source_turn=None,
    )
    case = SimpleNamespace(expected_intent="transcript", scope_checks=scope)
    assert harness.shadow.compare_conditions(case, task, result.bound) == ([], ["transcript_source"])
    scope.ms = [3000, 8000]
    misses, _ = harness.shadow.compare_conditions(case, task, result.bound)
    assert "playback" in misses and "transcript_range" in misses


def observed_chain(harness, actions, tools, *, label="compound"):
    case = SimpleNamespace(
        expected_intent=label,
        category="intent",
        scope_checks=SimpleNamespace(video=731, kind="COMMENT"),
        required_tools=list(tools),
    )
    probe = harness.probe.Probe(pages=[([731], 0, 10)], unique_catalog_result=True)
    turn = SimpleNamespace(
        row={
            "meta": {"compound": {"actions": list(actions), "completed": list(actions)}},
            "observations": [{"proposal": "READY"}]
            + [{"validation": "ADMITTED", "selected_tools": [name]} for name in tools],
            "planning": {"mode": "autonomous", "intent": "compound"},
            "evidence": [],
        },
        probe=probe,
        job=None,
    )
    row = dict(strict=True, admitted_tools=sorted(tools), tools=list(tools))
    return case, turn, row


@pytest.mark.parametrize(
    "fault", [None, "proposal", "selection", "prefix", "stop", "order", "admission", "more", "wrong_id"]
)
def test_catalog_metric_requires_exact_chain_and_unique_complete_page(harness, fault):
    case, turn, row = observed_chain(
        harness, ["catalog", "metric"], ["search_my_videos", "query_video_metrics"], label="metric"
    )
    if fault == "proposal":
        turn.row["planning"]["intent"] = "metric"
    elif fault == "selection":
        turn.row["planning"]["mode"] = "compound"
    elif fault == "prefix":
        turn.row["meta"]["compound"]["actions"].append("secret")
    elif fault == "stop":
        turn.row["meta"]["compound"]["completed"].pop()
    elif fault == "order":
        row["tools"].reverse()
    elif fault == "admission":
        turn.row["observations"][-1]["validation"] = "DENIED"
    elif fault == "more":
        turn.probe.unique_catalog_result = False
    elif fault == "wrong_id":
        turn.probe.pages = [([732], 0, 10)]
    harness.policy.annotate(row, case, [turn])
    assert row["expected_intent"] == "metric"
    assert row["planning"]["intent"] == turn.row["planning"]["intent"]
    assert row["autonomous_strict"] == (fault is None)
    assert "secret" not in json.dumps(row)


@pytest.mark.parametrize("version", ["a", "b", None])
def test_combined_speech_and_picture_require_one_verified_version(harness, version):
    case, turn, row = observed_chain(
        harness, ["transcript", "video"], ["read_video_transcript", "analyze_video_content"]
    )
    turn.row["evidence"] = [
        {"transcript": {"context": {"sourceVersion": "a"}, "status": "NOT_READY", "fragments": []}},
        {"videoContent": {"sourceVersion": version}},
    ]
    harness.policy.annotate(row, case, [turn])
    assert row["autonomous_strict"] == (version == "a")


@pytest.mark.parametrize(
    ("state", "fragments", "credit"),
    [
        ("NO_AUDIO_TRACK", [], True),
        ("NO_AUDIO_TRACK", ["unverified"], False),
        ("PARTIAL", [{"text": "example"}], True),
        ("READY", [], False),
        ("private", [], False),
    ],
)
def test_transcript_receipts_distinguish_absence_from_content_without_text(harness, state, fragments, credit):
    case, turn, row = observed_chain(harness, [], ["read_video_transcript"], label="transcript")
    turn.row["planning"]["intent"] = "transcript"
    turn.row["evidence"] = [{"transcript": {"status": state, "fragments": fragments}}]
    harness.policy.annotate(row, case, [turn])
    assert row["autonomous_strict"] == credit
    assert row["transcript_statuses"] == ["unknown" if state == "private" else state]
    assert not any(s in json.dumps(row) for s in ("private", "example", "unverified"))


def test_failed_chain_keeps_only_sanitized_progress(harness):
    case, turn, row = observed_chain(
        harness, ["metric", "video"], ["query_video_metrics", "analyze_video_content"]
    )
    turn.row["meta"].clear()
    turn.row["compound"] = {"actions": ["metric", "video"], "completed": ["metric"], "seals": ["private"]}
    harness.policy.annotate(row, case, [turn])
    assert row["planning"]["completed"] == ["metric"] and "private" not in json.dumps(row)
    assert not row["autonomous_strict"] and "progress" in row["failed_chain_checks"]


@pytest.mark.parametrize("fault", [None, "pending", "wrong_evidence", "missing_materials"])
def test_chain_report_checks_job_link_and_materials(harness, fault):
    case, turn, row = observed_chain(
        harness, ["report", "metric"], ["generate_feedback_report", "query_video_metrics"]
    )
    turn.job = {"phase": "READY", "evidence_id": "bound", "request": {"videoId": 731}}
    turn.row["evidence"] = [{"id": "bound", "feedback": {"request": {"videoId": 731}}}]
    if fault == "pending":
        turn.job["phase"] = "WAITING"
    if fault == "wrong_evidence":
        turn.job["evidence_id"] = "other"
    if fault != "missing_materials":
        name = "prepare_feedback_materials"
        row["tools"].insert(0, name)
        row["admitted_tools"].append(name)
        turn.row["observations"].insert(1, {"validation": "ADMITTED", "selected_tools": [name]})
    harness.policy.annotate(row, case, [turn])
    assert row["autonomous_strict"] == (fault is None)
