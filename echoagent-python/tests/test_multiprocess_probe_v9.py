"""Exercise probe checks without requiring system daemons in ordinary CI."""

import json
import sys
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from echoagent.config import Settings
from echoagent.service import Service
from echoagent.storage_migration import run


@pytest.fixture
def probe(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import multiprocess_check
    import multiprocess_scale

    return multiprocess_check, multiprocess_scale


def test_no_live_environment(probe, monkeypatch):
    _, scale = probe
    for name in (
        "ECHO_DATABASE",
        "ECHO_SSE_REDIS_URL",
        "ECHO_MODEL_TOKEN",
        "ECHO_ALLOW_PUBLISH",
        "MYSQL_PWD",
    ):
        monkeypatch.setenv(name, "sensitive")
    assert "sensitive" not in scale.environment().values()


@pytest.mark.parametrize("args", [["--cluster-only"], ["--cluster-only", "--scale-only"], ["--scale-only"]])
def test_probe_options_fail_closed(probe, tmp_path, monkeypatch, args):
    driver, _ = probe
    out = tmp_path / "exists.json"
    if args == ["--scale-only"]:
        out.write_text("preserve", encoding="utf8")
    monkeypatch.setattr(sys, "argv", ["check", "--mysql-home", str(tmp_path), "--output", str(out), *args])
    with pytest.raises(SystemExit) as exc:
        driver.main()
    assert exc.value.code == 2
    if out.exists():
        assert out.read_text(encoding="utf8") == "preserve"


@pytest.mark.parametrize("values", [[], [1, float("nan")], [-1], [float("inf")]])
def test_invalid_timings_rejected(probe, values):
    _, scale = probe
    with pytest.raises(ValueError):
        scale.percentiles(values)


def test_nearest_rank(probe):
    _, scale = probe
    assert scale.percentiles(range(100, 0, -1)) == dict(p50=50, p95=95, p99=99, samples=100)


def response(content):
    return httpx.Response(
        200,
        request=httpx.Request("GET", "http://probe.invalid"),
        headers={"content-type": "text/event-stream"},
        content=content,
    )


@pytest.mark.parametrize(
    "bad",
    [
        "id:1\n",
        "data:{}\nid:2\nid:1\n",
        'id:2\nevent:DONE\ndata:{"sequence":1,"type":"DONE"}\n\n',
        'id:1\nevent:ERROR\ndata:{"sequence":1,"type":"DONE"}\n\n',
    ],
)
async def test_truncated_duplicate_and_inconsistent_sse_rejected(probe, bad):
    driver, _ = probe
    with pytest.raises(AssertionError):
        _ = [f async for f in driver.frames(response(bad))]


async def test_sse_verdict_requires_matching_sql_and_unique_sequence(probe):
    driver, _ = probe
    rid = str(uuid4())
    event = dict(sequence=1, type="DONE", data=dict(run_id=rid, status="SUCCEEDED"))
    sql_row = json.dumps(event)
    body = f"id:1\nevent:DONE\ndata:{sql_row}\n\n"
    frames = [f async for f in driver.frames(response(body))]
    assert driver.verify(lambda _: sql_row, rid, frames)["sql_match"]
    with pytest.raises(AssertionError):
        driver.verify(lambda _: "{}", rid, frames)
    for invalid in (
        [],
        [dict(event, sequence=2)],
        [event, dict(event, sequence=2)],
        [dict(event, data=dict(run_id=rid, status="CANCELLED"))],
        [dict(event, data=dict(run_id=str(uuid4()), status="SUCCEEDED"))],
    ):
        with pytest.raises(AssertionError):
            driver.verify(lambda _: sql_row, rid, invalid)


async def test_scale_seed_reconciles_and_pages_without_gaps(probe, tmp_path):
    _, scale = probe
    old, new = [f"sqlite+aiosqlite:///{(tmp_path / filename).as_posix()}" for filename in ("in.db", "out.db")]
    count = 26
    sid = await scale.seed(old, count)
    data = await run("migrate", old, new)
    assert data["runs"] == data["done"] == data["keys"] == count
    assert data["events"] == 6 * count and data["messages"] == 2 * count
    assert data == await run("verify", old, new)
    assert dict(data, rollback_safe=True) == await run("rollback-check", old, new)
    svc = Service(Settings(database=new, storage_normalized=True))
    await svc.store.start(existing=True)
    try:
        assert (await scale.pages(svc, sid, count, repeats=1))["samples"] == 2
        admission = await scale.admissions(svc.store, width=3, waves=2)
        assert admission["samples"] == 6 and admission["parallel"] == 3
    finally:
        await svc.close()
