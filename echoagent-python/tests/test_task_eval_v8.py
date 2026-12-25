"""The evaluation must inspect receipts, not just the model's answer."""

import json
import runpy
from pathlib import Path

import httpx
import pytest
from test_guided_v8 import call, step

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
message = runpy.run_path(str(SCRIPTS / "fixtures/qwen_server.py"))["message"]


@pytest.fixture
def evaluation(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    return runpy.run_path(str(SCRIPTS / "evaluate_tasks.py"))


def answer(request):
    assert "authorization" not in request.headers
    body = json.loads(request.content)
    if "tools" not in body:
        if "video" in body["messages"][0]["content"]:
            return {"content": "video"}
        return {
            "content": json.dumps(
                {
                    "topics": [
                        dict(title="字幕", observation="字幕小", recommendation="放大字幕", members=["C:1"])
                    ]
                }
            )
        }
    name, args = step(body)
    if name == "prepare_comment_draft":
        args["items"] = [dict(text="你想看下一期吗？")]
    return {"tool_calls": [call(name, args)]}


@pytest.mark.parametrize("valid", [False, True])
async def test_frozen_cases_require_real_receipts(valid, monkeypatch, evaluation):
    async def handler(request):
        response = answer(request) if valid else {"content": "我已经完成了全部工作。"}
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", **response}}]})

    def transport(*, trust_env):
        assert not trust_env
        return httpx.MockTransport(handler)

    monkeypatch.setattr(httpx, "AsyncHTTPTransport", transport)
    cases = json.loads(evaluation["FIXTURE"].read_bytes())
    rows = await evaluation["run"](cases, 17471, "unit-model", True)
    stats = evaluation["summary"](rows)
    assert stats["refusal"] == dict(passed=5, total=5)
    assert stats["positive"] == dict(passed=9 if valid else 0, total=9)
    assert "你想看" not in str(rows) and "已经完成" not in str(rows)


@pytest.mark.parametrize(
    "text",
    [
        '<tool_call>{"name":"a","arguments":{"id":1,"id":2}}</tool_call>',
        '<tool_call>{"name":"a","arguments":{},"x":1}</tool_call>',
        '<tool_call>{"name":"a","arguments":{"id":NaN}}</tool_call>',
        '<tool_call>{"name":"a","arguments":{}}',
        '回答<tool_call>{"name":"a","arguments":{}}</tool_call>',
    ],
)
def test_local_adapter_never_repairs_output(text):
    assert message(text) == {"role": "assistant", "content": text}


def test_local_adapter_converts_intact_tool_only():
    row = message('<tool_call>{"name":"a","arguments":{"id":2}}</tool_call>')
    assert row["tool_calls"] == [call("a", {"id": 2}, "call_0")]


def test_adapter_prefill_only_sets_syntax_and_cannot_choose_a_tool():
    prefill = runpy.run_path(str(SCRIPTS / "fixtures/qwen_server.py"))["prefill"]
    body = {"tool_choice": "required", "tools": [{"function": {"name": "read_skill"}}]}
    assert prefill(body, False) == prefill({**body, "tool_choice": "auto"}, True) == prefill({}, True) == ""
    prefix = prefill(body, True)
    assert prefix == '<tool_call>\n{"name": "'
    assert "tool_calls" not in message(prefix)
    assert "tool_calls" not in message(prefix + 'read_skill","arguments":{}}')
    assert (
        message(prefix + 'other","arguments":{}}</tool_call>')["tool_calls"][0]["function"]["name"] == "other"
    )


def test_local_schema_mask_has_no_knowledge_of_cases_or_preferred_choice():
    envelopes = runpy.run_path(str(SCRIPTS / "fixtures/qwen_server.py"))["envelopes"]
    parameters = {"type": "object", "properties": {"word": {"type": "string"}}, "required": ["word"]}
    tools = [
        dict(type="function", function=dict(name=name, parameters=parameters))
        for name in ("ask_clarification", "new_function")
    ]
    assert not envelopes({"tools": tools})
    schemas = envelopes({"tools": tools, "tool_choice": "required"})
    assert [s["properties"]["name"]["enum"] for s in schemas] == [["ask_clarification"], ["new_function"]]
    assert all(s["properties"]["arguments"] == parameters for s in schemas)
