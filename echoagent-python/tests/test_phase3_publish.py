"""Check the isolated write probe's evidence before running its separate Java/MySQL test."""

from pathlib import Path

from echoagent.video.materials import valid_facts


async def test_write_probe_passes_current_delivery_contract(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from writecheck.verify import synthetic

    facts = await synthetic()
    source = {"videoId": 1001, "sourceVersion": "b" * 64}
    assert valid_facts(facts, source, 0, 30000, "synthetic-writecheck")
    assert not valid_facts(facts, source, 0, 29999, "synthetic-writecheck")
