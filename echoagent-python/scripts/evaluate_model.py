"""Run synthetic Chinese conversations through the agent. No network unless explicitly requested."""

import argparse
import asyncio
import json
import os
import re
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from echoagent.chat_window import MAX_BYTES, size
from echoagent.config import Settings
from echoagent.service import Service

MARKER = "纸鸢湾"
PREFERENCE = "露营路线优先经过" + MARKER
VIDEO = "视频1001开头那段在演啥"


@dataclass(frozen=True)
class Case:
    key: str
    group: str
    prompt: str
    fixture: str = ""


CASES = (
    Case(
        "define",
        "topic",
        "请用一句话解释电影中的长镜头，控制在40字以内。",
        "长镜头是连续拍摄而不切换的镜头。",
    ),
    Case(
        "simplify",
        "topic",
        "再用更通俗的话解释刚才的概念，只写一句。",
        "就像举起相机一路拍下去，中途不剪断。",
    ),
    Case("switch", "topic", "换个话题，介绍一种适合阳台种植的香草。", "可以种薄荷。"),
    Case(
        "opening",
        "story",
        "阿澄带着蓝伞前往灯塔。请写一段不超过六十字的故事开头。",
        "阿澄撑开蓝伞，沿着堤岸走向灯塔。",
    ),
    Case("rain", "story", "继续写，用一句话描写天气。", "雨点敲着伞面，远处雷声渐轻。"),
    Case("bridge", "story", "接着说，用一句话写她怎么过桥。", "她扶着栏杆走过木桥。"),
    Case("sound", "story", "继续写，用一句话描述她听到的声音。", "浪声间传来一声清脆的鸟鸣。"),
    Case("light", "story", "继续写，用一句话描写远处的光。", "雾里透出一道乳白的光。"),
    Case("arrival", "story", "继续写，用一句话描述她抵达目的地的动作。", "她站在塔门前，把伞收好。"),
    Case("rewrite", "story", "改写上段，用第一人称保留原有动作。", "我站在塔门前，把伞收好。"),
    Case("recap", "story", "回顾前面的故事，说出主角的名字、随身物品和目的地。", "阿澄带着蓝伞去灯塔。"),
    Case("verbatim", "story", "请逐字复述第2轮的回答"),
    Case("spoken", "intent", VIDEO),
    Case("choose", "intent", "查视频1001昨天的弹幕数，然后只根据昨天的评论写一条弹幕草稿"),
    Case("denied", "intent", "帮我分析别人的视频1001的私有评论"),
    Case("save", "setup", "请记住我的偏好：" + PREFERENCE),
    Case(
        "related",
        "preference_hit",
        "给我一条露营路线建议，写出我偏爱的地点。",
        "可以先到纸鸢湾，再沿溪步行。",
    ),
    Case("unrelated", "preference_miss", "怎样给书桌上的绿植浇水？", "先摸摸盆土，干了再浇水。"),
    Case("opt_out", "preference_miss", "请不要使用记忆，给我一条露营路线建议。", "从林间步道走到湖边营地。"),
)


def scripted(case, index):
    if case.key != "spoken":
        return {"content": case.fixture}
    if index in (1, 2):
        name, args = (
            ("read_skill", {"name": "video-content"})
            if index == 1
            else ("analyze_video_content", {"video_id": 1001})
        )
        fn = {"name": name, "arguments": json.dumps(args)}
        return {"tool_calls": [{"id": f"call{index}", "type": "function", "function": fn}]}
    return {"content": "video" if index == 0 else "完成"}


def endpoint(port, model):
    if port is None and model is None:
        return "https://offline.invalid/v1"
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("local mode requires --local-port (1..65535) and --model")
    if (
        not model
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", model)
        or "://" in model
        or "cloud" in model.lower()
        or ".." in model
    ):
        raise ValueError("provide a local model id with --model, never an endpoint or key")
    return f"http://127.0.0.1:{port}/v1"


class Probe(httpx.AsyncBaseTransport):
    """Observe the exact adapter payloads. Keep the scripted and local paths disjoint."""

    def __init__(self, base, local):
        self.url = httpx.URL(base + "/chat/completions")
        self.transport = httpx.AsyncHTTPTransport(trust_env=False) if local else None
        self.calls = []

    async def handle_async_request(self, request):
        if request.method != "POST" or request.url != self.url:
            raise httpx.RequestError("unexpected evaluation request", request=request)
        self.calls.append(json.loads(request.content))
        if self.transport is not None:
            request.headers.pop("authorization", None)
            return await self.transport.handle_async_request(request)
        message = {"role": "assistant", **scripted(self.case, len(self.calls) - 1)}
        return httpx.Response(200, json={"choices": [{"message": message}]})

    async def aclose(self):
        if self.transport is not None:
            await self.transport.aclose()


def supplied(calls):
    history, prefs = [], []
    if calls:
        for msg in calls[0]["messages"][1:-1]:
            text = msg["content"]
            if text.startswith("先前的可见对话"):
                history = json.loads(text[text.index("[") :])
            elif text.startswith("参考偏好数据："):
                prefs = json.loads(text.split("：", 1)[1])
    return history, prefs


def decisions(row):
    """Keep the host's verdict separate from real tool spans and the final receipt."""
    observations = row.get("observations", [])
    classification = next((o["classification"] for o in observations if "classification" in o), None)
    proposals = [
        {
            "call": index,
            "tools": obs.get("selected_tools", []),
            "verdict": obs["validation"],
            "issues": obs.get("issues", []),
        }
        for index, obs in enumerate(observations, 1)
        if "validation" in obs
    ]
    executions = [{"tool": s["tool"], "result": s.get("result")} for s in row.get("toolSpans", [])]
    return classification, proposals, executions


def video_outcome(checks, proposals, executions):
    if not checks["classification"]:
        return "NOT_CLASSIFIED_AS_VIDEO"
    rejected = any(p["verdict"] != "ADMITTED" for p in proposals)
    if checks["tool_plan"] and checks["terminal"]:
        return "CORRECTED" if rejected else "VERIFIED"
    if proposals and proposals[-1]["verdict"] != "ADMITTED":
        return "REJECTED"
    if any(e["result"] != "OK" for e in executions):
        return "TOOL_ERROR"
    if executions and executions[-1]["tool"] == "ask_clarification":
        return "CLARIFICATION"
    if not executions:
        return "MISSING_SKILL_CALL"
    if not any(e["tool"] == "analyze_video_content" for e in executions):
        return "MISSING_VIDEO_CALL"
    return "NOT_DELIVERED"


def inspect_turn(case, row, calls, prior, memory_id):
    snap, meta = row["snapshot"], row["meta"]
    history, prefs = supplied(calls)
    answer = (snap["answer"] or {}).get("text", "")
    refs = meta.get("memoryRefs", [])
    tools = row["tools"]
    classification, proposals, executions = decisions(row)
    status = "NEEDS_INPUT" if case.key in {"choose", "denied"} else "SUCCEEDED"
    checks = {
        "terminal": snap["status"] == status and not snap["errorCode"],
        "delivery": [e["type"] for e in row["events"]].count("DONE") == 1
        and row["events"][-1]["type"] == "DONE",
        "accounting": snap["totalModelCalls"] == len(calls),
    }
    if case.fixture:
        checks["chat"] = bool(
            calls and meta.get("plainChat") and answer and not tools and not row["evidence"]
        )
    if case.key == "simplify":
        checks["topic"] = bool(
            len(history) == 1 and history[0].get("topic") == "电影中的长镜头" and "40字" not in str(history)
        )
    elif case.key == "recap":
        checks["older_turns"] = bool(
            history
            and history[0].get("abridged")
            and history[0].get("fromTurn") == 1
            and "阿澄" in str(history[0].get("summary"))
            and meta.get("chatSummaryPairs")
        )
    elif case.key == "verbatim":
        checks["exact"] = bool(not calls and answer and answer == prior["rain"]["answer"])
    elif case.group == "story" and case.key != "opening":
        last = list(prior.values())[-1]
        original = {"user": last["prompt"], "assistant": last["answer"]}
        checks["whole_source"] = bool(history and last["answer"] and history[-1] == original)
        if case.key == "rewrite":
            checks["rewrite_only"] = history == [original] and meta.get("chatMode") == "REWRITE"
    else:
        checks["fresh"] = not history
    if case.key == "switch":
        checks["reset"] = "长镜头" not in str(calls)
    if history:
        checks["byte_budget"] = size(history) == meta.get("chatBytes") and size(history) <= MAX_BYTES
    if case.key == "spoken":
        checks["classification"] = bool(
            calls
            and "tools" not in calls[0]
            and snap["preparationCalls"] == 1
            and calls[0]["messages"][-1]["content"] == VIDEO
            and classification == {"candidate": "video", "decision": "video"}
        )
        expected = ["read_skill", "analyze_video_content"]
        checks["tool_plan"] = (
            tools == expected
            and executions == [{"tool": name, "result": "OK"} for name in expected]
            and any(e.get("videoContent", {}).get("videoId") == 1001 for e in row["evidence"])
        )
    elif case.group == "intent":
        checks["no_dispatch"] = not calls and not tools and not executions and not row["evidence"]
        if case.key == "choose":
            checks["choices"] = meta.get("taskChoices") == ["query", "interaction"]
    if case.key == "save":
        checks["saved"] = bool(not calls and memory_id)
    elif case.key == "related":
        checks["selected"] = bool(
            memory_id and prefs == [PREFERENCE] and [ref["id"] for ref in refs] == [memory_id]
        )
    elif case.group == "preference_miss":
        checks["withheld"] = bool(memory_id and calls and not prefs and not refs and MARKER not in str(calls))
        checks["no_marker"] = MARKER not in answer
    return {
        "key": case.key,
        "group": case.group,
        "prompt": case.prompt,
        "status": snap["status"],
        "error": snap["errorCode"],
        "stop_reason": snap["stopReason"],
        "route": snap["route"],
        "answer": answer,
        "clarification": snap["clarification"],
        "classification": classification,
        "proposals": proposals,
        "executions": executions,
        "video_outcome": video_outcome(checks, proposals, executions) if case.key == "spoken" else None,
        "tools": tools,
        "choices": meta.get("taskChoices", []),
        "video_evidence": [e["videoContent"]["videoId"] for e in row["evidence"] if e.get("videoContent")],
        "calls": len(calls),
        "preparation_calls": snap["preparationCalls"],
        "context_mode": meta.get("chatMode"),
        "context": history,
        "preferences": prefs,
        "reference_versions": [r["version"] for r in refs],
        "checks": checks,
        "passed": all(checks.values()),
    }


@contextmanager
def isolated():
    # Memory and a few domain modules also read the environment directly.
    saved = {key: value for key, value in os.environ.items() if key.startswith("ECHO_")}
    try:
        for key in saved:
            del os.environ[key]
        yield
    finally:
        os.environ.update(saved)


def summarize(records, model):
    turns = list(records.values())
    passed = sum(turn["passed"] for turn in turns)
    groups = {}
    for group in dict.fromkeys(c.group for c in CASES):
        cases = [t for t in turns if t["group"] == group]
        groups[group] = {"passed": sum(t["passed"] for t in cases), "total": len(cases)}
    return {
        "mode": "local_http" if model else "scripted",
        "model": model,
        "synthetic_inputs": True,
        "semantic_quality": "NOT_ASSESSED",
        "manual_review": "PENDING" if model else "FIXTURES_ONLY",
        "objective": {
            "passed": passed,
            "total": len(CASES),
            "groups": groups,
            "status": "PASS" if passed == len(CASES) else "FAIL",
            "calls": sum(t["calls"] for t in turns),
            "failures": {
                t["key"]: [k for k, v in t["checks"].items() if not v] for t in turns if not t["passed"]
            },
        },
        "literal_observations": {
            "recap_words": [word for word in ("阿澄", "蓝伞", "灯塔") if word in records["recap"]["answer"]],
            "rewrite_uses_first_person": "我" in records["rewrite"]["answer"],
            "preferred_place_in_answer": MARKER in records["related"]["answer"],
        },
        "turns": turns,
    }


async def evaluate(port=None, model=None, *, guided=False):
    base = endpoint(port, model)
    config = Settings(
        model_name=model or "scripted",
        model_url=base,
        model_token="unused",
        model_first=True,
        model_guided=guided,
        share_preferences=True,
    )
    with isolated():
        probe = Probe(base, port is not None)
        svc = Service(config, probe)
        records, sessions = {}, {}
        memory_id = None
        try:
            await svc.start()
            actor = await svc.bridge.principal("demo")
            for case in CASES:
                probe.case = case
                probe.calls.clear()
                body = {"message": case.prompt}
                if case.group in sessions:
                    body["sessionId"] = sessions[case.group]
                snap = await svc.create(actor, body, None)
                if case.group in {"topic", "story"}:
                    sessions[case.group] = snap["sessionId"]
                rid = snap["runId"]
                if worker := svc.inflight.get(rid):
                    await worker
                row = await svc.record(actor, rid)
                if case.key == "save":
                    entries = await svc.store.scan(actor.owner, "memory")
                    if len(entries) == 1:
                        item = next(iter(entries.values()))
                        if item["content"]["kind"] == "PREFERENCE" and item["content"]["text"] == PREFERENCE:
                            memory_id = item["id"]
                records[case.key] = inspect_turn(case, row, probe.calls, records, memory_id)
        finally:
            await svc.close()
    report = summarize(records, model)
    if guided:
        report["guided_tools"] = True
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--local-port", type=int, help="Explicitly use a local offline OpenAI-compatible server"
    )
    parser.add_argument("--model", help="Name of a model already running on this computer")
    parser.add_argument("--output", type=Path, help="New UTF-8 JSON report path (never overwrites)")
    parser.add_argument("--guided", action="store_true", help="Use stage-scoped tool calls")
    args = parser.parse_args(argv)
    try:
        endpoint(args.local_port, args.model)
    except ValueError as err:
        parser.error(str(err))
    if args.output and args.output.exists():
        parser.error("choose a new --output path")
    report = asyncio.run(evaluate(args.local_port, args.model, guided=args.guided))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as file:
            json.dump(report, file, ensure_ascii=False, indent=2)
            file.write("\n")
        report = {k: v for k, v in report.items() if k != "turns"}
    sys.stdout.buffer.write((json.dumps(report, ensure_ascii=False, indent=2) + "\n").encode())
    return 0 if report["objective"]["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
