"""Evaluate synthetic preference retrieval separately from the language model's answer."""

import argparse
import asyncio
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

from echoagent import memory_recall, memory_semantic
from echoagent.config import Settings
from echoagent.feedback.index import validate
from echoagent.feedback.vectors import _ordered

MODEL = "BAAI/bge-small-zh-v1.5"
GROUPS = ["reference_v7", "holdout_v8", "blind_v8", "final_v8", "dev_v9", "blind_v9"]
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def dataset(group):
    raw = (FIXTURES / f"recall_{group}.json").read_bytes()
    data = json.loads(raw)
    candidates = []
    for seq, (key, text) in enumerate(data["preferences"].items()):
        content = dict(kind="PREFERENCE", scope=dict(type="USER", key="self"), text=text)
        candidates.append(dict(sequence=seq, id=key, content=content))
    return hashlib.sha256(raw).hexdigest(), candidates, data["probes"]


def summary(rows):
    positive = [row for row in rows if row["expected"] is not None]
    negative = [row for row in rows if row["expected"] is None]
    return dict(
        relevant=len(positive),
        unrelated=len(negative),
        exact=sum(row["selected"] == [row["expected"]] for row in positive),
        wrong_on_relevant=sum(bool(set(row["selected"]) - {row["expected"]}) for row in positive),
        leaks=sum(bool(row["selected"]) for row in negative),
        calls=sum(row["requests"] for row in rows),
    )


async def evaluate(group, settings):
    digest, candidates, probes = dataset(group)
    transport = memory_semantic._request
    rows = []
    attempted = 0
    completed = 0

    async def observe(port, body):
        nonlocal attempted, completed
        attempted += 1
        raw = await transport(port, body)
        payload = json.loads(raw)
        if payload["model"] != MODEL:
            raise RuntimeError("Unexpected embedding model")
        for row in _ordered(payload["data"], len(json.loads(body)["input"])):
            validate(row["embedding"], 512)
        completed += 1
        return raw

    with patch.object(memory_semantic, "_request", observe):
        for index, (question, expected) in enumerate(probes):
            before = attempted
            direct = memory_recall.select(question, None, [], candidates)
            matched = await memory_recall.for_chat(question, None, [], candidates, settings)
            if completed != attempted:
                raise RuntimeError(f"Embedding call failed in {group} probe {index + 1}")
            rows.append(
                dict(
                    probe=index + 1,
                    expected=expected,
                    lexical=[item["id"] for _, item in direct],
                    selected=[item["id"] for _, item in matched],
                    requests=attempted - before,
                )
            )
    return dict(sha256=digest, **summary(rows), results=rows)


async def run(settings, groups):
    return {group: await evaluate(group, settings) for group in groups}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, help="Local BGE fixture port. Omit for lexical only.")
    parser.add_argument("--minimum", type=float, default=0.9)
    parser.add_argument("--verify-topic", action="store_true")
    parser.add_argument("--group", choices=GROUPS)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("choose a new output path")
    if args.verify_topic and not args.port:
        parser.error("--verify-topic requires --port")
    settings = Settings(
        share_preferences=True,
        memory_embedding_port=args.port,
        memory_embedding_model=MODEL if args.port else None,
        memory_embedding_min_cosine=args.minimum,
        **({"memory_embedding_verify_topic": True} if args.verify_topic else {}),
    )
    groups = [args.group] if args.group else GROUPS
    scores = asyncio.run(run(settings, groups))
    report = dict(
        embedding=settings.memory_embedding_model,
        min_cosine=args.minimum if args.port else None,
        verify_topic=args.verify_topic,
        groups=scores,
    )
    with args.output.open("x", encoding="utf-8") as out:
        json.dump(report, out, indent=2, ensure_ascii=False)
        out.write("\n")
    for name, data in scores.items():
        print(name, {k: v for k, v in data.items() if k not in {"sha256", "results"}})


if __name__ == "__main__":
    main()
