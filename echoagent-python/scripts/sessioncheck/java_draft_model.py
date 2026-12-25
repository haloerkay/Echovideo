"""Loopback-only OpenAI chat double for the stock Java harness' draft tools."""

import json
import os
import re
import secrets
from contextlib import contextmanager

from check_rollout import serve
from fastapi import FastAPI, HTTPException, Request, Response
from sessioncheck import check, media_probe


def vision(content):
    frames = []
    for label, frame in zip(content[2::2], content[3::2], strict=True):
        position = int(label["text"].split("atMs=")[1])
        url = frame["image_url"]["url"]
        assert url.startswith("data:image/jpeg;base64,")
        frames.append(dict(atMs=position, observation=media_probe.colour(url.split(",", 1)[1])))
    assert frames
    return dict(summary="、".join(dict.fromkeys(f["observation"] for f in frames)), moments=frames)


def decision(payload, verified):
    messages = payload["messages"]
    text = next(m["content"] for m in reversed(messages) if m["role"] == "user")
    available = {tool["function"]["name"] for tool in payload["tools"]}
    message = re.search(r"视频(\d+)第(\d+)秒到第(\d+)秒.*?(两|三|[1-9])条(评论|弹幕)草稿", text)
    if message is None:
        return "ask_clarification", {"question": "请明确视频、范围和数量。"}
    video, start, end, count, kind = message.groups()
    draft = "prepare_comment_draft" if kind == "评论" else "prepare_danmaku_draft"
    skill = "smart-comment" if kind == "评论" else "smart-danmaku"
    if "analyze_video_content" not in available:
        return "read_skill", {"name": skill}
    results = [json.loads(m["content"]) for m in messages if m["role"] == "tool"]
    seen = {r["tool"]: r for r in results}
    feedback = "参考" in text
    if feedback and not any(r["data"].get("resource") == "feedback-driven" for r in results):
        return "read_skill", dict(name=skill, resource="feedback-driven")
    if "analyze_video_content" not in seen:
        return "analyze_video_content", dict(
            video_id=int(video), start_ms=1000 * int(start), end_ms=1000 * int(end)
        )
    evidence = seen["analyze_video_content"]["evidenceId"]
    args = dict(video_id=int(video), video_evidence_id=evidence)
    if feedback:
        if "analyze_feedback" not in seen:
            return "analyze_feedback", dict(video_evidence_id=evidence)
        eid = seen["analyze_feedback"]["evidenceId"]
        if "read_result" not in seen:
            return "read_result", dict(result_id=eid, section="topics")
        topics = seen["read_result"]["data"]["topics"]
        verified[eid] = {t["id"] for t in topics}
        args["feedback_evidence_id"] = eid
    n = int({"两": "2", "三": "3"}.get(count, count))
    items = []
    for i in range(n):
        item = dict(text=f"建议 {i + 1}，你喜欢这一段吗？")
        if feedback:
            item["feedback_topic_id"] = topics[0]["id"]
        if kind == "弹幕":
            item["playback_ms"] = 1000 * int(start) + i
        items.append(item)
    return draft, dict(args, items=items)


def provider(key, observed, verified):
    app = FastAPI(openapi_url=None)

    @app.post("/v1/chat/completions")
    async def model(request: Request):
        if request.headers.get("authorization") != "Bearer " + key:
            raise HTTPException(401)
        payload = await request.json()
        if isinstance(payload["messages"][0]["content"], list):
            action = "vision"
            result = dict(content=json.dumps(vision(payload["messages"][0]["content"])))
        elif payload.get("tools"):
            action, args = decision(payload, verified)
            call = dict(
                index=0,
                id=f"action_{len(observed)}",
                type="function",
                function=dict(name=action, arguments=json.dumps(args)),
            )
            result = dict(tool_calls=[call])
        else:
            source = json.loads(payload["messages"][-1]["content"])
            assert source["kind"] == "CLASSIFY" and source["groups"]
            action = "classify"
            topic = dict(
                key="T1", title="画面反馈", observation="见原始观众评论。", recommendation="逐条核对后回应。"
            )
            assignments = {row["id"]: topic["key"] for row in source["groups"]}
            result = dict(content=json.dumps(dict(topics=[topic], assignments=assignments)))
        print("ACTION", action, flush=True)
        observed.append(action)
        choice = dict(index=0, finish_reason="tool_calls" if "tool_calls" in result else "stop")
        choice["delta" if payload["stream"] else "message"] = {"role": "assistant", **result}
        value = dict(choices=[choice], usage=dict(prompt_tokens=80, completion_tokens=30, total_tokens=110))
        if not payload["stream"]:
            return value
        return Response("data: " + json.dumps(value) + "\n\ndata: [DONE]\n\n", media_type="text/event-stream")

    return app


@contextmanager
def scripted(args, work, bridge, calls, verified):
    port = check.unused_port()
    command = [
        args.jdk_home / "bin/java",
        f"-Djava.io.tmpdir={work}",
        f"-Duser.home={work}",
        "-Dfile.encoding=UTF-8",
        "-XX:TieredStopAtLevel=1",
        "-XX:ActiveProcessorCount=2",
        "-jar",
        args.jar,
        "--spring.profiles.active=demo,business,deepseek",
        "--server.address=127.0.0.1",
        f"--server.port={port}",
    ]
    key = secrets.token_hex(32)
    with media_probe.serving(provider(key, calls, verified)) as url:
        env = {name: os.environ[name] for name in ("SYSTEMROOT", "WINDIR") if name in os.environ}
        env.update(
            BUSINESS_BASE_URL=bridge,
            TEMP=str(work),
            TMP=str(work),
            DEEPSEEK_BASE_URL=url + "/v1",
            DEEPSEEK_API_KEY=key,
            VIDEO_MODEL_BASE_URL=url + "/v1",
            VIDEO_MODEL_API_KEY=key,
            VIDEO_MODEL=media_probe.MODEL,
            AGENT_PREPARATION_RULE_ONLY="true",
            AGENT_MODEL_THINKING_ENABLED="false",
        )
        with serve("draft-java", work, command, env, port, "/actuator/health/readiness") as agent:
            yield agent
