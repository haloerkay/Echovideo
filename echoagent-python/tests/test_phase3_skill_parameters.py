"""Provider-visible skill stages, across the HTTP adapter and real host guards."""

from copy import deepcopy

import pytest
from test_native_tools import call, conditions, facts, skill
from test_native_tools import env as env

from echoagent import catalog


def schemas(body):
    return {t["function"]["name"]: t["function"]["parameters"] for t in body["tools"]}


async def test_activate_then_page_then_query_with_run_local_schema(env):
    run, _, _, seen = env
    baseline = deepcopy(catalog.BASELINE)
    name = "video-metrics"
    question = "视频1001昨天有多少条弹幕"
    ref = call("read_skill", dict(name=name, resource="metric-semantics", offset=0, limit=2))

    def query(body):
        return call(
            "query_video_metrics",
            dict(video_id=1001, metric="bullet_count", date=conditions(body)["dates"][0]),
        )

    row = await run(question, skill(name), ref, query, "done")
    assert row["snapshot"]["status"] == "SUCCEEDED"
    initial = schemas(seen[0])["read_skill"]
    assert set(initial["properties"]) == {"name"}
    assert initial["properties"]["name"]["enum"] == [name]
    assert initial["required"] == ["name"] and initial["additionalProperties"] is False
    assert "query_video_metrics" not in schemas(seen[0])
    page = schemas(seen[1])["read_skill"]
    assert page["properties"]["resource"]["enum"] == [r["name"] for r in facts(seen[1])["resources"]]
    assert set(page["required"]) == {"name", "resource"}
    assert page["properties"]["limit"]["maximum"] == 4096
    assert facts(seen[2])["page"] == {"text": "bu", "next_offset": 2, "complete": False}
    assert catalog.BASELINE == baseline
    other = await run(question, ref)
    assert schemas(seen[-1])["read_skill"] == initial
    assert other["snapshot"]["errorCode"] == "INVALID_TOOL_CALL"
    assert not other["evidence"] and not other.get("toolSpans")


async def test_no_reference_tool_is_offered_for_an_active_skill_without_resources(env):
    run, _, _, seen = env
    row = await run(
        "视频1001第2秒到第6秒的画面里有什么？",
        skill("video-content"),
        call("analyze_video_content", dict(video_id=1001, start_ms=2000, end_ms=6000)),
        "done",
    )
    assert row["snapshot"]["status"] == "SUCCEEDED"
    assert "read_skill" in schemas(seen[0])
    assert "read_skill" not in schemas(seen[1])
    assert "analyze_video_content" in schemas(seen[1])


@pytest.mark.parametrize("extra", [{"resource": "feedback-quotes"}, {"offset": 1}, {"limit": 1}])
async def test_undeclared_or_incomplete_reference_is_not_dispatched(env, extra):
    run, _, _, _ = env
    row = await run(
        "视频1001昨天有多少条弹幕",
        skill("video-metrics"),
        call("read_skill", dict(name="video-metrics", **extra)),
    )
    assert row["snapshot"]["errorCode"] == "INVALID_TOOL_CALL"
    assert [s["tool"] for s in row["toolSpans"]] == ["read_skill"]
    assert not row["evidence"]
