"""Internal contracts shared across Python workflows. All data payloads are JSON."""

from dataclasses import dataclass, field, replace
from datetime import date, datetime


def model_text(answer: dict) -> str:
    """The user may see historical quotes. The session only remembers delivery."""
    if answer.get("userOnlyText") is True:
        return "已向用户展示上次报告中关键词命中的原话与可核实的回复上文。"
    return answer["text"]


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
    # Supplied by the authorized video directory, never a browser-provided date.
    published_at: str | None = None

    def read_scope(self):
        """Only resolved public inputs may cross a checkpoint, never credentials or evidence."""
        return {"message": self.message, "context": self.context, "reply_to": self.reply_to}

    def with_read_scope(self, scope):
        if (
            not isinstance(scope, dict)
            or scope.keys() != self.read_scope().keys()
            or not isinstance(scope["message"], str)
            or not isinstance(scope["context"], dict)
            or (scope["reply_to"] is not None and scope["reply_to"] != self.reply_to)
        ):
            raise AgentError("INVALID_OPERATION_STATE")
        return replace(self, **scope)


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
