"""A valid tool exchange still has to deliver the requested facts, not only a 200."""

import json

import httpx
import pytest
from test_guided_v8 import call, step
from test_task_eval_v8 import evaluation as evaluation


@pytest.mark.parametrize("structured", [False, True])
async def test_provider_suite_accounts_for_scope_and_model_calls(evaluation, monkeypatch, structured):
    async def local(req):
        assert "authorization" not in req.headers
        body = json.loads(req.content)
        if "tools" in body:
            name, args = step(body)
            if name in ("prepare_comment_draft", "prepare_danmaku_draft"):
                params = next(
                    t["function"]["parameters"] for t in body["tools"] if t["function"]["name"] == name
                )
                fields = params["properties"]["items"]
                args["items"] = []
                for i in range(fields["minItems"]):
                    item = {"text": f"你想看示例{i + 1}吗？"}
                    props = fields["items"]["properties"]
                    if "feedback_topic_id" in props:
                        item["feedback_topic_id"] = props["feedback_topic_id"]["enum"][0]
                    if "playback_ms" in props:
                        item["playback_ms"] = props["playback_ms"]["minimum"] + i
                    args["items"].append(item)
            msg = {"tool_calls": [call(name, args)]}
        else:
            if "video" in body["messages"][0]["content"]:
                msg = {"content": '{"decision":"video"}' if structured else "video"}
            else:
                msg = {
                    "content": json.dumps(
                        {
                            "topics": [
                                dict(title="字幕", observation="过小", recommendation="放大", members=["C:1"])
                            ]
                        }
                    )
                }
        payload = {"choices": [{"message": {"role": "assistant", **msg}}]}
        if structured:
            payload["usage"] = {"total_tokens": 20, "prompt_tokens": 15, "completion_tokens": 5}
        return httpx.Response(200, json=payload)

    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda **kw: httpx.MockTransport(local))
    cases = json.loads(evaluation["NEW_CASES"].read_bytes())
    rows = await evaluation["run"](cases, 18477, "unit", True, structured=structured)
    assert evaluation["summary"](rows)["positive"] == {"passed": 9, "total": 9}
    assert evaluation["summary"](rows)["refusal"] == {"passed": 5, "total": 5}
    assert all(row["elapsed_ms"] >= 0 for row in rows)
    stats = evaluation["summary"](rows)
    assert stats["reported_calls"] == (stats["calls"] if structured else 0)
    assert stats["reported_tokens"] == (stats["calls"] * 20 if structured else None)
    assert next(r["host_clarification"] for r in rows if r["id"] == "invalid-interval")
    assert [r["structured_requests"] for r in rows if r["id"] in ("spoken-video", "both-sources")] == (
        [1, 1] if structured else [0, 0]
    )
