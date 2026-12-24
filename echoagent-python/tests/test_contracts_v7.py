"""A Windows checkout must retain the reviewed Java descriptor fingerprints."""

import hashlib
import json
import runpy
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/freeze_contracts.py"


def test_current_contracts_match_imported_inventory():
    freeze = runpy.run_path(str(SCRIPT))
    assert freeze["generate"]() == json.loads(freeze["target"].read_bytes())


@pytest.mark.parametrize("kind", ["tool", "skill"])
def test_only_line_endings_are_normalized(tmp_path, monkeypatch, kind):
    descriptors = runpy.run_path(str(SCRIPT))["descriptors"]
    monkeypatch.setitem(descriptors.__globals__, "agent", tmp_path)
    file = tmp_path / "src/main/resources" / (kind + "s") / "demo" / (kind + ".json")
    file.parent.mkdir(parents=True)
    original = '{\n  "name": "demo",\n  "description": "评论"\n}\n'.encode()
    expected = hashlib.sha256(original).hexdigest()
    for content in (original, original.replace(b"\n", b"\r\n")):
        file.write_bytes(content)
        assert descriptors(kind)["demo"]["sha256"] == expected

    # Even edits outside the selected schema fields must trip the fingerprint.
    file.write_bytes(original.replace("评论".encode(), "弹幕".encode()))
    assert descriptors(kind)["demo"]["sha256"] != expected
