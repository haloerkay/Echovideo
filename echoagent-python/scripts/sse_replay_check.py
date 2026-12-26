"""Compare full-row and bounded replay under the same ASGI writer and local authorization."""

import argparse
import asyncio
import json
import tempfile
from collections import Counter
from pathlib import Path
from time import perf_counter_ns

import httpx
from multiprocess_scale import percentiles, private_mysql

from echoagent.app import build_app
from echoagent.config import Settings
from echoagent.ledger import event
from echoagent.storage_relational import STREAM_BATCH

EVENTS = 480
SAMPLES = 15


async def seed(svc, user, total=EVENTS):
    """Keep one terminal log with a large private field which must not reach the client."""
    row, _ = await svc.ledger.admit(user, {"message": "测试事件回放"}, None)
    rid = row["snapshot"]["runId"]
    async with svc.store.transaction() as tx:
        row = await tx.get(user.owner, "runs", rid)
        row["meta"] = {"videoId": "1001"}
        row["evidence"] = [{"private": "仅供存储核验" * 8192}]
        for i in range(total - 3):
            event(row, "PROGRESS", {"stage": "已受理", "tick": i})
        await tx.put(user.owner, "runs", rid, row)
    await svc.ledger.stop(user.owner, rid, cancel=True)
    return rid


class LocalChecks:
    """Exercise the per-frame checks using local identities, without live network latency."""

    base_url = "local"

    def __init__(self, demo):
        self.demo = demo
        self.counts = Counter()

    async def principal(self, token):
        self.counts["identity"] += 1
        return await self.demo.principal(token)

    async def require(self, p, vid, *, readable):
        self.counts["permission"] += 1
        return await self.demo.require(p, vid, readable=readable)


async def benchmark(url, *, pooled=False):
    app = build_app(Settings(database=url, storage_normalized=True, storage_pooled=pooled))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            base_url="http://test",
            transport=httpx.ASGITransport(app=app),
            headers={"Authorization": "Bearer demo"},
        ) as client,
    ):
        svc = app.state.service
        rid = await seed(svc, await svc.bridge.principal("demo"))
        checks = LocalChecks(svc.bridge)
        original = svc.stream_page

        async def full(p, rid, after):
            row = await svc.record(p, rid)
            checks.counts.update(pages=1, rows=len(row["events"]))
            return {**row, "eventTail": len(row["events"]), "events": row["events"][after:]}

        async def incremental(p, rid, after):
            row = await original(p, rid, after)
            checks.counts.update(pages=1, rows=len(row["events"]))
            return row

        results = []
        svc.bridge = checks
        try:
            for cursor in (0, EVENTS - 96, EVENTS - 8, EVENTS):
                samples = {"full": [], "incremental": []}
                stats = {}
                expected = None
                for i in range(SAMPLES + 1):
                    # Alternate order and exclude the two warm-up requests.
                    for name in list(samples)[:: 1 if i % 2 else -1]:
                        svc.stream_page = full if name == "full" else incremental
                        checks.counts.clear()
                        start = perf_counter_ns()
                        response = await client.get(
                            f"/api/agent/runs/{rid}/events", headers={"Last-Event-ID": str(cursor)}
                        )
                        elapsed = (perf_counter_ns() - start) / 1e6
                        response.raise_for_status()
                        if expected is None:
                            expected = response.content
                            assert expected.count(b"\nevent:") == EVENTS - cursor
                            assert expected.count(b"\nevent:DONE\n") == int(cursor < EVENTS)
                        assert response.content == expected
                        count = max(1, EVENTS - cursor)
                        assert checks.counts["identity"] == checks.counts["permission"] == count
                        assert checks.counts["rows"] == (EVENTS if name == "full" else EVENTS - cursor)
                        assert stats.setdefault(name, dict(checks.counts)) == dict(checks.counts)
                        if i:
                            samples[name].append(elapsed)
                results.append(
                    dict(
                        cursor=cursor,
                        frames=EVENTS - cursor,
                        identical=True,
                        **{
                            name: dict(**stats[name], latency_ms=percentiles(times))
                            for name, times in samples.items()
                        },
                    )
                )
        finally:
            svc.bridge = checks.demo
            svc.stream_page = original
        return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysql-home", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__ or args.output.exists():
        parser.error("Assertions and a fresh output file are required")
    result = dict(checks="local-demo", events=EVENTS, batch=STREAM_BATCH)
    with tempfile.TemporaryDirectory(prefix="echo-replay-") as work:
        root = Path(work).resolve()
        result["sqlite"] = asyncio.run(benchmark("sqlite+aiosqlite:///" + (root / "replay.db").as_posix()))
        if args.mysql_home:
            with private_mysql(args.mysql_home.resolve(), root / "mysql") as (db, sql):
                result["mysql_version"] = sql("SELECT VERSION()")
                result["mysql_pooled"] = asyncio.run(benchmark(db, pooled=True))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as output:
        json.dump(result, output, indent=2)
        output.write("\n")
    print("PASS byte-identical bounded SSE replay")


if __name__ == "__main__":
    main()
