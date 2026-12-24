"""Guard supported operations against the pinned upstream tool/skill inventory."""

import json
from importlib.resources import files

BASELINE = json.loads(files("echoagent").joinpath("baseline.json").read_text())
TOOLS = frozenset(BASELINE["tools"])
GENERAL = {"read_skill", "ask_clarification"}
SKILLS = {k: frozenset(v["tools"]) for k, v in BASELINE["skills"].items()}


def allowed(*skills):
    return (GENERAL.union(*(SKILLS[k] for k in skills))) & TOOLS
