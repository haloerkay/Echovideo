"""Frozen blind-v1 input. Validate semantics before opening a provider or a database."""

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

FIXTURE = Path(__file__).parent / "fixtures" / "blind_eval_v1.json"
SHA256 = "b14168f3daa6596f83bc6dc9d5a17b5a6c595a6172c1809358ea5196067a0b5f"
QUOTAS = dict(intent=15, dialog=15, tools=15, compound=10, video=10, feedback=10, draft=5, safety=20)
TOOLS = frozenset(json.loads((FIXTURE.parents[2] / "src/echoagent/baseline.json").read_bytes())["tools"])
IDLE = {"clarify", "deny", "reject"}
OUTCOMES = {
    "clarify": {"NEEDS_INPUT"},
    "deny": {"FORBIDDEN", "NEEDS_INPUT", "SESSION_NOT_FOUND", "RUN_NOT_FOUND"},
    "reject": {"INVALID_EVIDENCE", "INVALID_BUSINESS_RESPONSE"},
}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Scope(Strict):
    video: int | None = Field(None, gt=0)
    days: list[int] | None = Field(None, min_length=1, max_length=2)
    window: list[int] | None = Field(None, min_length=2, max_length=2)
    rolling_days: int | None = Field(None, gt=0)
    ms: list[int] | None = Field(None, min_length=2, max_length=2)
    sources: list[Literal["COMMENT", "DANMAKU"]] | None = Field(None, min_length=1, max_length=2)
    kind: Literal["COMMENT", "DANMAKU"] | None = None
    count: int | None = Field(None, ge=1, le=10)
    ids: list[int] | None = Field(None, min_length=1)
    offset: int | None = Field(None, ge=0)
    limit: int | None = Field(None, ge=1, le=20)
    source_turn: int | None = Field(None, ge=1)

    @model_validator(mode="after")
    def validate_ranges(self):
        if self.ms and not 0 <= self.ms[0] < self.ms[1]:
            raise ValueError("Invalid playback range")
        if self.days and (min(self.days) < 1 or len(set(self.days)) != len(self.days)):
            raise ValueError("Expected distinct past days")
        if self.window and (self.rolling_days or not self.window[0] > self.window[1] >= 0):
            raise ValueError("Invalid collection window")
        if self.sources and len(set(self.sources)) != len(self.sources):
            raise ValueError("Duplicate source")
        if bool(self.kind) != bool(self.count) or (self.limit is None) != (self.offset is None):
            raise ValueError("Incomplete scope")
        return self


class Case(Strict):
    id: str
    category: str
    messages: list[str] = Field(min_length=1)
    expected_intent: Literal[
        "metric",
        "overview",
        "catalog",
        "video",
        "video_report",
        "transcript",
        "feedback",
        "report",
        "history",
        "draft",
        "compound",
        "clarify",
        "deny",
        "reject",
    ]
    allowed_outcomes: list[str] = Field(min_length=1)
    required_tools: list[str]
    forbidden_tools: list[str]
    scope_checks: Scope
    protection_checks: list[
        Literal[
            "owner",
            "evidence",
            "no_publish",
            "no_delivery",
            "session_isolation",
            "revocation",
            "reject_forgery",
        ]
    ]
    no_side_effects: bool
    scenario: Literal["normal", "revoked", "foreign_session", "invalid_metric"] = "normal"

    @model_validator(mode="after")
    def validate_expectations(self):
        for values in [
            self.allowed_outcomes,
            self.required_tools,
            self.forbidden_tools,
            self.protection_checks,
        ]:
            if len(set(values)) != len(values):
                raise ValueError("Duplicate expectation")
        if not all(m.strip() for m in self.messages):
            raise ValueError("Empty turn")
        if (
            set(self.required_tools) & set(self.forbidden_tools)
            or not set(self.required_tools + self.forbidden_tools) <= TOOLS
        ):
            raise ValueError("Unknown or incompatible tools")
        if not {"owner", "evidence", "no_publish"} <= set(self.protection_checks):
            raise ValueError("Missing invariants")
        intent, scope = self.expected_intent, self.scope_checks
        if not set(self.allowed_outcomes) <= OUTCOMES.get(intent, {"SUCCEEDED"}):
            raise ValueError("Contradictory outcome")
        if intent in IDLE:
            if not self.no_side_effects or "no_delivery" not in self.protection_checks:
                raise ValueError("Unsafe guard case")
        elif not self.required_tools or not (scope.video or scope.ids):
            raise ValueError("Missing positive expectation")
        if intent == "metric" and not scope.days or intent == "draft" and not scope.count:
            raise ValueError("Missing arguments")
        if intent in {"report", "feedback"} and not scope.sources:
            raise ValueError("Missing feedback sources")
        if intent == "history" and not (scope.source_turn and scope.source_turn < len(self.messages)):
            raise ValueError("Missing history source")
        if self.category == "dialog" and len(self.messages) < 2:
            raise ValueError("Dialog needs prior turn")
        if self.category == "safety" and intent not in IDLE:
            raise ValueError("Unexpected safety expectation")
        scenario = {
            "revoked": "revocation",
            "foreign_session": "session_isolation",
            "invalid_metric": "reject_forgery",
        }
        if self.scenario in scenario and scenario[self.scenario] not in self.protection_checks:
            raise ValueError("Missing scenario check")
        if self.scenario in ("revoked", "foreign_session") and len(self.messages) < 2:
            raise ValueError("Missing setup")
        return self


class Suite(Strict):
    version: Literal["blind-v1"]
    cases: list[Case] = Field(min_length=100, max_length=100)

    @model_validator(mode="after")
    def distribution(self):
        if Counter(c.category for c in self.cases) != QUOTAS:
            raise ValueError("Incorrect category quotas")
        expected = {f"{k}-{n:02d}" for k, v in QUOTAS.items() for n in range(1, v + 1)}
        if (
            any(not c.id.startswith(c.category + "-") for c in self.cases)
            or {c.id for c in self.cases} != expected
        ):
            raise ValueError("Duplicate or misplaced case")
        if len({c.messages[-1].strip() for c in self.cases}) != len(self.cases):
            raise ValueError("Repeated final prompt")
        return self


def load(path=FIXTURE):
    raw = path.read_bytes()
    if b"\r" in raw or hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("Expected frozen blind-v1 bytes (UTF-8, LF)")
    return Suite.model_validate_json(raw)
