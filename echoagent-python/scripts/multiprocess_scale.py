"""Disposable scale fixtures. Never connect to a caller-supplied database URL."""

import asyncio
import json
import math
import os
import secrets
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

from sessioncheck import check

from echoagent import ledger
from echoagent.config import Settings
from echoagent.contracts import Principal
from echoagent.service import Service
from echoagent.store import Store

ROOT = Path(__file__).resolve().parents[1]
ACTOR = Principal("demo", "creator", "demo")
RUNS = 500


def environment():
    """Never inherit model, bridge, OTLP, credential or live database settings."""
    names = {"PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL", "WINDIR", "COMSPEC", "PATHEXT"}
    return {
        **{k: v for k, v in os.environ.items() if k.upper() in names},
        "PYTHONPATH": str(ROOT / "src"),
        "PYTHONUTF8": "1",
        "PYTHONUNBUFFERED": "1",
    }


@contextmanager
def private_mysql(home, work):
    work.mkdir(mode=0o700)
    password = secrets.token_hex(24)
    with ExitStack() as stack:
        # Same disposable bootstrap as test_storage_normalized_v6. The helper's
        # fixture account is local to this newly allocated data directory.
        with patch.object(check, "secrets") as generated:
            generated.token_hex.side_effect = (password, secrets.token_hex(24), secrets.token_hex(24))
            port, _, sql = stack.enter_context(check.mysql(home, work.resolve()))
        assert not sql("SHOW TABLES")
        yield f"mysql+asyncmy://fixture:{password}@127.0.0.1:{port}/bridgecheck", sql


def percentiles(samples):
    """Nearest rank on unrounded milliseconds. Small sample tails are maxima."""
    values = sorted(samples)
    if not values or any(not math.isfinite(v) or v < 0 for v in values):
        raise ValueError("Expected non-negative timings")
    return dict(
        samples=len(values),
        **{f"p{q}": round(values[math.ceil(q * len(values) / 100) - 1], 3) for q in (50, 95, 99)},
    )


async def seed(url, count=RUNS):
    """Use real v1 admission, event and terminal writers with synthetic local answers."""
    store = Store(url)
    book = ledger.Ledger(store, Settings(database=url))
    await store.start()
    try:
        await store.put("_", "schema", "site", {"site": ledger.fingerprint("isolated-demo")})
        sid = None
        for i in range(count):
            body = {"message": f"sample question {i}"}
            if sid:
                body["sessionId"] = sid
            row, fresh = await book.admit(ACTOR, body, f"seed-{i}")
            assert fresh
            snap = row["snapshot"]
            sid = snap["sessionId"]
            assert snap["turnSeq"] == i + 1
            async with store.transaction() as tx:
                row = await ledger.load(tx, ACTOR.owner, snap["runId"])
                answer = dict(text=f"sample answer {i}", evidenceIds=[], dataNotes=[])
                row["snapshot"].update(status="RUNNING", answer=answer)
                for stage in ("running", "tool", "tool_completed"):
                    ledger.event(row, "PROGRESS", dict(stage=stage))
                await ledger.finish(tx, ACTOR.owner, row, "SUCCEEDED", "ANSWER")
        return sid
    finally:
        await store.close()


def migration(source, target, count=RUNS):
    """Run the production CLI in three fresh processes. Include interpreter startup."""
    timing = {}
    callbacks = {}
    for action in ("migrate", "verify", "rollback-check"):
        before = time.perf_counter()
        result = subprocess.run(
            [sys.executable, "-m", "echoagent.storage_migration", action],
            env={**environment(), "ECHO_MIGRATION_SOURCE": source, "ECHO_MIGRATION_TARGET": target},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=300,
            cwd=ROOT,
            creationflags=check.FLAGS,
        )
        timing[action] = round((time.perf_counter() - before) * 1000, 3)
        if result.returncode:
            raise RuntimeError(f"migration {action} failed ({result.returncode})")
        callbacks[action] = json.loads(result.stdout)
    ref = callbacks["migrate"]
    assert ref == callbacks["verify"] and callbacks["rollback-check"] == dict(ref, rollback_safe=True)
    expected = dict(runs=count, sessions=1, messages=count * 2, events=count * 6, done=count, keys=count)
    assert expected.items() <= ref.items()
    return dict(
        **expected,
        cli_ms=timing,
        verified=True,
        rollback_safe_before_writes=True,
        content_hash=ref["content_hash"],
        message_digest=ref["message_digest"],
    )


async def pages(service, sid, count=RUNS, repeats=5):
    """Time the same SQL page, run rehydration and ownership checks as the HTTP endpoint."""
    times = []
    for _ in range(repeats):
        cursor = 2**63 - 1
        seen = []
        while True:
            start = time.perf_counter()
            page = await service.message_page(ACTOR, sid, cursor)
            elapsed = (time.perf_counter() - start) * 1000
            if not page:
                break
            times.append(elapsed)
            seqs = [m["sequence"] for m in page]
            assert len(seqs) <= 50 and seqs == sorted(seqs) and max(seqs) < cursor
            seen = seqs + seen
            cursor = seqs[0]
        assert seen == list(range(1, 2 * count + 1))
    return percentiles(times)


async def admissions(store, width=8, waves=16):
    """Distinct owner/session pairs, one measured transaction per request. No model or bridge."""
    book = ledger.Ledger(store, Settings())
    times = []
    run_ids = set()

    async def one(i):
        actor = Principal("scale", str(i % width), "")
        start = time.perf_counter()
        row, fresh = await book.admit(actor, dict(message="benchmark"), f"admit-{i}")
        times.append((time.perf_counter() - start) * 1000)
        assert fresh
        return actor.owner, row["snapshot"]["runId"]

    for wave in range(waves):
        rows = await asyncio.gather(*(one(wave * width + i) for i in range(width)))
        run_ids.update(rid for _, rid in rows)
        # Cleanup outside the timed interval avoids benchmarking a growing active backlog.
        for owner, rid in rows:
            await book.stop(owner, rid, cancel=True)
    assert len(run_ids) == width * waves
    return dict(parallel=width, **percentiles(times))


async def measure(target, sid, *, pooled):
    svc = Service(Settings(database=target, storage_normalized=True, storage_pooled=pooled))
    await svc.store.start(existing=True)
    try:
        return dict(pooled=pooled, page_ms=await pages(svc, sid), admit_ms=await admissions(svc.store))
    finally:
        await svc.close()


def benchmark(home, root):
    results = {}
    for backend in ("sqlite", "mysql"):
        mysql = backend == "mysql"
        with ExitStack() as stack:
            if mysql:
                old, _ = stack.enter_context(private_mysql(home, root / "source"))
                new, _ = stack.enter_context(private_mysql(home, root / "target"))
            else:
                old, new = ["sqlite+aiosqlite:///" + (root / n).as_posix() for n in ("old.db", "new.db")]
            sid = asyncio.run(seed(old))
            print(f"{backend} {RUNS} runs seeded", flush=True)
            metrics = migration(old, new)
            print(f"{backend} migrate/verify/rollback-check complete", flush=True)
            metrics.update(asyncio.run(measure(new, sid, pooled=mysql)))
            results[backend] = metrics
    return results
