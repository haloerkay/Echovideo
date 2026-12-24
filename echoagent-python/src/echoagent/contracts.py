"""Internal contracts shared across Python workflows. All data payloads are JSON."""

from dataclasses import dataclass, field
from datetime import date, datetime


class AgentError(Exception):
    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class Principal:
    tenant: str
    user: str
    token: str = field(repr=False)  # bare token, short-lived and never persisted

    @property
    def owner(self) -> str:
        return f"{len(self.tenant)}:{self.tenant}{self.user}"


@dataclass
class Task:
    run_id: str
    session_id: str
    principal: Principal
    message: str
    context: dict  # camelCase, {} if absent
    today: date
    previous: dict = field(
        default_factory=dict
    )  # previous Outcome.meta + status, runId, message, context, clarification
    reply_to: str | None = None
    requested_at: datetime | None = None


@dataclass
class Outcome:
    text: str = ""
    clarification: str | None = None
    evidence: list[dict] = field(
        default_factory=list
    )  # [{ "data": {metric fields}}] or other Evidence fact, id/owner/run filled by runtime
    meta: dict = field(default_factory=dict)  # include videoId as str when used
    artifacts: list[dict] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    route: str = "HARNESS"
