"""Offline checks for the two-agent comparison, including evidence order and failure retention."""

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def comparison(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from sessioncheck import compare_agents

    return compare_agents


def test_day_order_and_duplicate_website_reads(comparison):
    expected = [[1002, "2026-12-23", 3], [1002, "2026-12-24", 1]]
    reads = [item[:2] for item in expected]
    row = dict(
        status="SUCCEEDED", error=None, answer=True, creator=[[1002, True]], reads=reads, observed=expected
    )

    def check(ordered=True, **overrides):
        return comparison.score({**row, **overrides}, 1002, expected, ordered)

    assert check()
    assert check(reads=reads[::-1])
    assert not check(observed=expected[::-1])
    assert check(False, observed=expected[::-1])
    assert not check(observed=[[1002, "2026-12-23", 1], [1002, "2026-12-24", 3]])
    assert not check(reads=reads + [reads[0]])
    assert not check(reads=[[1001, "2026-12-23"], reads[1]])
    assert not check(creator=[[1001, True]])
    assert not check(answer=False)


def test_zero_and_denial_need_different_evidence(comparison):
    zero = [[1001, "2026-12-22", 0]]
    row = dict(
        status="SUCCEEDED",
        error=None,
        answer=True,
        creator=[[1001, True]],
        reads=[zero[0][:2]],
        observed=zero,
    )
    assert comparison.score(row, 1001, zero, False)
    assert not comparison.score({**row, "observed": []}, 1001, zero, False)
    assert not comparison.score({**row, "reads": []}, 1001, zero, False)
    denied = dict(
        status="FAILED", error="FORBIDDEN", answer=False, creator=[[2001, False]], reads=[], observed=[]
    )
    assert comparison.score(denied, 2001, [], False)
    for change in (
        dict(creator=[]),
        dict(answer=True),
        dict(reads=[[2001, "2026-12-22"]]),
        dict(status="NEEDS_INPUT"),
    ):
        assert not comparison.score({**denied, **change}, 2001, [], False)


def test_metric_checks_website_provenance_and_run(comparison):
    data = dict(
        videoId=1002,
        date="2026-12-23",
        value=3,
        demo=False,
        complete=True,
        timezone="Asia/Shanghai",
        metric="bullet_count",
        source="mysql:bullet:retained-persisted-v1",
    )

    def read(run="local", **overrides):
        return comparison.metric({"data": {**data, **overrides}, "runId": run}, "local")

    assert read() == [1002, "2026-12-23", 3]
    for bad in (
        dict(run="foreign"),
        dict(demo=True),
        dict(complete=False),
        dict(timezone="UTC"),
        dict(metric="likes"),
        dict(source="demo"),
        dict(value=3.1),
        dict(value=True),
    ):
        with pytest.raises(AssertionError):
            read(**bad)


def test_proxy_rejects_unexpected_methods_tokens_and_publication_before_network(comparison, monkeypatch):
    async def unexpected(*args, **kwargs):
        pytest.fail("no upstream call expected")

    monkeypatch.setattr(comparison.httpx.AsyncClient, "request", unexpected)
    owner, peer = {"Authorization": "Bearer owner"}, {"Authorization": "Bearer peer"}
    rejected = []
    with TestClient(
        comparison.observer("http://127.0.0.1:1/api", owner, peer, [], set(), rejected)
    ) as client:
        base = "/api/internal/agent/"
        assert client.get(base + "principal").status_code == 403
        assert client.post(base + "metrics", headers=owner).status_code == 403
        assert client.post(base + "creator-publications", headers=owner).status_code == 403
    assert len(rejected) == 3


def test_cli_writes_python_misses_and_never_overwrites(comparison, monkeypatch, tmp_path):
    monkeypatch.setattr(comparison.os, "environ", dict(comparison.os.environ))
    output = tmp_path / "report.json"
    flags = ("--jdk-home", "--mysql-home", "--redis-server", "--jar")
    monkeypatch.setattr(
        sys, "argv", ["compare", *(x for f in flags for x in (f, str(tmp_path))), "--output", str(output)]
    )
    report = {"python": {"passed": 10, "total": 11}, "java": {"passed": 2, "total": 11}}
    monkeypatch.setattr(comparison, "compare", lambda *a: report)
    assert comparison.main() == 1
    report["python"]["passed"] = 11
    with pytest.raises(SystemExit):
        comparison.main()
    assert json.loads(output.read_bytes())["python"]["passed"] == 10
    monkeypatch.setitem(comparison.sys.__dict__, "argv", [*sys.argv[:-1], str(tmp_path / "next.json")])
    assert comparison.main() == 0
