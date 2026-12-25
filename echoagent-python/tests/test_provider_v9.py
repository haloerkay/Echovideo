"""Exercise the public runs, trace and evidence APIs with a controlled provider boundary."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from echoagent.app import build_app
from echoagent.config import Settings


def app_for(handler, *, model_guided=True, **flags):
    cfg = Settings(
        model_url="https://provider.invalid/v1",
        model_token="unit-only",
        model_name="local-test",
        model_first=True,
        model_guided=model_guided,
        **flags,
    )
    return TestClient(build_app(cfg, httpx.MockTransport(handler)), headers={"Authorization": "Bearer demo"})


def run(client, text):
    create = client.post("/api/agent/runs", json={"message": text}).raise_for_status()
    url = create.headers["location"]
    assert client.get(url + "/events").raise_for_status().text.count("event:DONE") == 1
    snap = client.get(url).raise_for_status().json()
    spans = client.get("/api/agent/traces/" + snap["traceId"]).raise_for_status().json()
    return snap, [span["attributes"] for span in spans]


@pytest.mark.parametrize("stream", [False, True])
def test_a_truncated_call_cannot_execute_and_is_still_billed(stream):
    def provider(request):
        item = {"role": "assistant", "content": "fake-success"}
        usage = dict(total_tokens=41, prompt_tokens=31, completion_tokens=10)
        if stream:
            events = [
                dict(choices=[dict(delta=item, index=0, finish_reason="length")]),
                dict(choices=[], usage=usage),
            ]
            text = "".join("data: " + json.dumps(event) + "\n\n" for event in events) + "data: [DONE]\n\n"
            return httpx.Response(200, text=text, headers={"Content-Type": "text/event-stream"})
        return httpx.Response(
            200, json=dict(choices=[dict(message=item, finish_reason="length")], usage=usage)
        )

    with app_for(provider, model_stream=stream) as client:
        snap, spans = run(client, "查询视频1001昨天的弹幕数")
    assert snap["errorCode"] == "INCOMPLETE_MODEL_RESPONSE"
    assert snap["totalModelCalls"] == 1 and not snap["answer"]
    assert spans[0]["usage.total_tokens"] == 41 and spans[0]["usage.complete"]
    assert [a["model.finish_reason"] for a in spans if a.get("node.type") == "MODEL"] == ["length"]
    assert all(a.get("tool.name") != "query_video_metrics" for a in spans)
    assert "fake-success" not in str(spans)


@pytest.mark.parametrize(
    "payload,expected",
    [
        ('{"decision":"video"}', "video"),
        ('{"decision":"clarify"}', "clarify"),
        ('{"decision":"feedback"}', None),
        ('{"decision":"clarify","decision":"video"}', None),
        ('{"decision":"video","other":"untrusted"}', None),
        ("video", None),
    ],
)
async def test_structured_classifier_can_only_confirm_or_abstain(payload, expected):
    from echoagent.contracts import AgentError
    from echoagent.model import Model

    async def handler(request):
        data = json.loads(request.content)
        assert not data.get("tools") and data["max_tokens"] <= 64
        spec = data["response_format"]["json_schema"]
        assert spec["strict"] and set(spec["schema"]["properties"]["decision"]["enum"]) == {
            "video",
            "clarify",
        }
        assert "用户原文" not in json.dumps(spec, ensure_ascii=False)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": payload}, "finish_reason": "stop"}]
            },
        )

    cfg = Settings(
        model_url="https://provider.invalid/v1",
        model_name="local",
        model_token="unit",
        model_first=True,
        model_guided=True,
        model_structured=True,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        m = Model(client, cfg)
        if expected is None:
            with pytest.raises(AgentError, match="INVALID_MODEL_RESPONSE"):
                await m.classify("判断是否需要看画面", "用户原文", "video")
        else:
            chosen = await m.classify("判断是否需要看画面", "用户原文", "video")
            assert chosen == {"role": "assistant", "content": expected}


def reply(message):
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {"role": "assistant", **message},
                    "finish_reason": "tool_calls" if "tool_calls" in message else "stop",
                }
            ],
            "usage": {"total_tokens": 41, "prompt_tokens": 31, "completion_tokens": 10},
        },
    )


@pytest.mark.parametrize("unknown", [False, True])
def test_report_schema_uses_only_sealed_ids_and_checks_returned_members(unknown):
    from test_guided_v8 import propose

    requests = []

    def provider(req):
        data = json.loads(req.content)
        if "tools" in data:
            return reply({"tool_calls": [propose(data)]})
        requests.append(data)
        return reply(
            {
                "content": json.dumps(
                    {
                        "topics": [
                            {
                                "title": "字幕",
                                "observation": "字幕小",
                                "recommendation": "放大字幕",
                                "members": ["C:999" if unknown else "C:1"],
                            }
                        ]
                    }
                )
            }
        )

    with app_for(provider, model_structured=True) as client:
        result, spans = run(client, "给视频1001生成观众反馈报告")
    assert len(requests) == 1
    data = requests[0]
    sent = json.loads(data["messages"][-1]["content"])
    schema = data["response_format"]["json_schema"]
    assert schema["strict"] and schema["name"] == "feedback_topics"
    topic = schema["schema"]["properties"]["topics"]["items"]
    assert set(topic["properties"]["members"]["items"]["enum"]) == {row["id"] for row in sent}
    assert "字幕小" not in json.dumps(schema, ensure_ascii=False)
    assert data["max_tokens"] <= 1024
    if unknown:
        assert result["errorCode"] == "INVALID_ANALYSIS" and not result["answer"]
    else:
        assert "/reports/" in result["answer"]["text"]
        assert result["status"] == "SUCCEEDED"


@pytest.mark.parametrize("kind", ["comment", "danmaku", "audience"])
def test_guided_draft_schema_matches_actual_media_and_topics(kind):
    from test_guided_v8 import call, step

    requests = []

    def provider(req):
        body = json.loads(req.content)
        name, args = step(body)
        if name.startswith("prepare_"):
            schema = next(t["function"]["parameters"] for t in body["tools"] if t["function"]["name"] == name)
            requests.append(schema)
            item = {"text": "下次想看更多例子吗？"}
            if kind == "danmaku":
                item["playback_ms"] = 3000
            if kind == "audience":
                facts = json.loads(body["messages"][-1]["content"])
                item["feedback_topic_id"] = facts["topics"][0]["id"]
            args["items"] = [item]
        return reply({"tool_calls": [call(name, args)]})

    with app_for(provider, model_structured=True) as client:
        prompt = {
            "comment": "给视频1001写一条评论草稿",
            "danmaku": "给视频1001第2秒到第6秒写一条弹幕草稿",
            "audience": "只根据视频1001昨天的评论写一条评论草稿",
        }[kind]
        snap, _ = run(client, prompt)
        assert requests, snap
        items = requests[0]["properties"]["items"]
        assert items["minItems"] == items["maxItems"] == 1
        fields = items["items"]["properties"]
        assert set(fields) == set(items["items"]["required"])
        assert ("feedback_topic_id" in fields) == (kind == "audience")
        if kind == "audience":
            assert "T1" in fields["feedback_topic_id"]["enum"]
        if kind == "danmaku":
            assert (fields["playback_ms"]["minimum"], fields["playback_ms"]["maximum"]) == (2000, 5999)
        assert snap["status"] == "SUCCEEDED", snap
        preview = client.get("/api/agent/runs/" + snap["runId"] + "/creator-draft").raise_for_status().json()
        assert preview["state"] == "DRAFT" and len(preview["items"]) == 1


@pytest.mark.parametrize("invalid", [{"playback_ms": 6000}, {"playback_ms": 3000, "feedback_topic_id": "T1"}])
def test_draft_outside_current_schema_is_rejected_before_dispatch(invalid):
    from test_guided_v8 import call, step

    def provider(req):
        body = json.loads(req.content)
        name, args = step(body)
        if name == "prepare_danmaku_draft":
            args["items"] = [dict(text="这个设计很有意思", **invalid)]
        return reply({"tool_calls": [call(name, args)]})

    with app_for(provider, model_structured=True) as client:
        snap, spans = run(client, "给视频1001第2秒到第6秒写一条弹幕草稿")
        assert snap["errorCode"] == "TASK_CONSTRAINT_VIOLATION"
        assert all(a.get("tool.name") != "prepare_danmaku_draft" for a in spans)
        assert client.get("/api/agent/runs/" + snap["runId"] + "/creator-draft").status_code == 400


@pytest.mark.parametrize("guided,structured", [(False, False), (True, False), (True, True)])
def test_provider_schema_avoids_long_string_grammar_without_weakening_host_validation(guided, structured):
    from test_guided_v8 import call

    from echoagent import catalog

    questions = []

    def provider(req):
        body = json.loads(req.content)
        fn = next(t["function"] for t in body["tools"] if t["function"]["name"] == "ask_clarification")
        questions.append(fn["parameters"]["properties"]["question"])
        return reply({"tool_calls": [call("ask_clarification", {"question": "问" * 2001})]})

    with app_for(provider, model_guided=guided, model_structured=structured) as client:
        snap, spans = run(client, "帮我查视频1001昨天的弹幕数")
    assert questions and all("maxLength" not in question for question in questions)
    assert all(question["minLength"] == 1 for question in questions)
    schema = catalog.BASELINE["tools"]["ask_clarification"]["inputSchema"]
    assert schema["properties"]["question"]["maxLength"] == 2000
    assert snap["status"] == "FAILED" and snap["errorCode"] == "TOOL_FAILURE_LIMIT"
    assert all(a.get("tool.name") != "ask_clarification" for a in spans)


def test_provider_only_omits_the_clarification_length_limit():
    from echoagent import catalog

    expected = catalog.definitions(catalog.TOOLS, catalog.SKILLS)
    clarify = next(t["function"] for t in expected if t["function"]["name"] == "ask_clarification")
    assert clarify["parameters"]["properties"]["question"].pop("maxLength") == 2000
    assert catalog.provider_definitions(catalog.TOOLS, catalog.SKILLS) == expected


def test_clarification_limit_still_counts_utf16_units():
    from test_guided_v8 import call

    from echoagent import catalog

    question = "问" * 1998 + "🌙"
    accepted = call("ask_clarification", {"question": question})
    assert catalog.validate([accepted], set())[0][2]["question"] == question
    with pytest.raises(catalog.Rejected):
        catalog.validate([call("ask_clarification", {"question": question + "？"})], set())


def test_bound_steps_are_self_contained_and_still_require_all_three_receipts():
    from test_guided_v8 import propose

    calls = []

    def provider(req):
        body = json.loads(req.content)
        calls.append(body)
        return reply({"tool_calls": [propose(body)]})

    with app_for(provider, model_structured=True) as client:
        question = "视频1001昨天和前天的弹幕数对比"
        snap, spans = run(client, question)
    assert snap["status"] == "SUCCEEDED" and len(snap["answer"]["evidenceIds"]) == 2
    assert len(calls) == 3
    for call in calls:
        assert [m["role"] for m in call["messages"]] == ["system", "user"]
        assert call["messages"][1]["content"] == question
        assert call["parallel_tool_calls"] is False
    assert [a["tool.name"] for a in spans if "tool.name" in a] == [
        "read_skill",
        "query_video_metrics",
        "query_video_metrics",
    ]


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("reason", ["stop", "tool_calls"])
def test_inconsistent_finish_reason_cannot_run_tools_or_hide_usage(stream, reason):
    from test_guided_v8 import propose

    def provider(request):
        message = {"role": "assistant", "content": "unexpected"}
        if reason == "stop":
            tool = propose(json.loads(request.content))
            if stream:
                tool["index"] = 0
            message = {"role": "assistant", "tool_calls": [tool]}
        choice = {"delta" if stream else "message": message, "finish_reason": reason}
        payload = dict(choices=[choice], usage=dict(total_tokens=41, prompt_tokens=31, completion_tokens=10))
        if stream:
            return httpx.Response(
                200,
                text="data: " + json.dumps(payload) + "\n\ndata: [DONE]\n\n",
                headers={"Content-Type": "text/event-stream"},
            )
        return httpx.Response(200, json=payload)

    with app_for(provider, model_stream=stream) as client:
        snap, spans = run(client, "查询视频1001昨天的弹幕数")
    assert snap["errorCode"] == "INCOMPLETE_MODEL_RESPONSE"
    assert snap["totalModelCalls"] == 1 and not snap["answer"]
    assert spans[0]["usage.total_tokens"] == 41 and spans[0]["usage.complete"]
    assert all(a.get("tool.name") != "query_video_metrics" for a in spans)
