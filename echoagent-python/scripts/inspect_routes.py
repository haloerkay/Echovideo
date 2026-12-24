"""Compare registered routes with the pinned contract. Does not test behavior."""

import re
from pathlib import Path

from echoagent.app import app


def normalized(path):
    return re.sub(r"\{[^}]+\}", "{}", path)


def contracts():
    contract = Path(__file__).resolve().parents[2] / "docs/echoagent-python/01-contracts.md"
    text = contract.read_text(encoding="utf-8")
    methods = re.findall(r"^\| (GET|POST|DELETE|PUT|PATCH) \| `([^`]+)`", text, re.M)
    upstream = {(method, normalized("/api/agent" + path)) for method, path in methods[:49]}
    actual = {
        (method.upper(), normalized(path))
        for path, info in app.openapi()["paths"].items()
        if path.startswith("/api/agent/")
        for method in info
    }
    return upstream, actual


if __name__ == "__main__":
    base, current = contracts()
    print(f"Reference {len(base)}, registered {len(current)}")
    if base != current or len(base) != 49:
        raise SystemExit(f"Missing {base - current}, extra {current - base}")
