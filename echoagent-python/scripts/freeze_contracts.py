"""Freeze and check public descriptors only. No prompts or live data."""

import hashlib
import json
import sys
from pathlib import Path

project = Path(__file__).resolve().parents[1]
upstream = project.parent / "EchoVideo"
agent = upstream / "agent"
target = project / "src/echoagent/baseline.json"


def descriptors(name):
    paths = sorted((agent / "src/main/resources" / (name + "s")).glob("*/" + name + ".json"))
    items = {}
    for path in paths:
        # The pinned Git blobs use LF. Ignore checkout CRLF, but retain all
        # other bytes, including whitespace and unprojected descriptor fields.
        raw = path.read_bytes().replace(b"\r\n", b"\n")
        spec = json.loads(raw)
        assert path.parent.name == spec["name"]
        items[spec["name"]] = {
            "sha256": hashlib.sha256(raw).hexdigest(),
            **{k: spec[k] for k in ("version", "tools", "inputSchema") if k in spec},
        }
    return items


def generate():
    # Provenance of the imported source tree, independent of the enclosing
    # EchoVideo HEAD. Descriptor hashes below are computed from the local files.
    revision = "a9fefd49560f81ecfe11364281d4678161daa8b5"
    scenarios = json.loads((agent / "eval/scenarios.json").read_text(encoding="utf-8"))["cases"]
    tools = descriptors("tool")
    skills = descriptors("skill")
    assert len(tools) == 21 and len(skills) == 8 and len(scenarios) == 24
    assert all(t in tools for s in skills.values() for t in s["tools"])
    return {"source": revision, "tools": tools, "skills": skills, "scenarios": [s["id"] for s in scenarios]}


if __name__ == "__main__":
    payload = json.dumps(generate(), indent=2, ensure_ascii=False) + "\n"
    if "--check" in sys.argv:
        if not target.exists() or target.read_text(encoding="utf-8") != payload:
            raise SystemExit("Contract drift. Review the pinned source and descriptors.")
        print("Pinned upstream contract inventory matches")
    else:
        target.write_text(payload, encoding="utf-8", newline="\n")
