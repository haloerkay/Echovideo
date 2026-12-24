import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Settings:
    database: str = field(default="sqlite+aiosqlite:///:memory:", repr=False)
    bridge_url: str | None = None
    model_url: str | None = None
    model_token: str | None = field(default=None, repr=False)
    model_name: str | None = None
    allow_publish: bool = False
    share_preferences: bool = False
    workers: int = 4
    timeout: int = 120
    max_pending: int = 200

    def __post_init__(self):
        if not self.database.startswith(("mysql+asyncmy://", "sqlite+aiosqlite://")):
            raise ValueError("Expected mysql+asyncmy or sqlite+aiosqlite")
        for url in (self.bridge_url, self.model_url):
            if url:
                parsed = urlsplit(url)
                if (
                    not parsed.hostname
                    or parsed.scheme not in ("http", "https")
                    or parsed.username
                    or parsed.password
                    or parsed.query
                    or parsed.fragment
                ):
                    raise ValueError("Invalid service URL")
        if any([self.model_name, self.model_url, self.model_token]) and not all(
            [self.model_url, self.model_name, self.model_token]
        ):
            raise ValueError("Incomplete model settings")
        if self.workers < 1 or self.max_pending < self.workers or self.timeout <= 0:
            raise ValueError("Invalid limits")

    @classmethod
    def env(cls):
        get = os.environ.get
        mode = get("ECHO_MODE", "demo")
        bridge = get("ECHO_BRIDGE_URL", "").strip().rstrip("/")
        if mode not in {"demo", "business"} or (mode == "business") != bool(bridge):
            raise ValueError("Set ECHO_MODE=business together with ECHO_BRIDGE_URL")
        return cls(
            database=get("ECHO_DATABASE", cls.database),
            bridge_url=bridge or None,
            model_url=get("ECHO_MODEL_URL", "").rstrip("/") or None,
            model_name=get("ECHO_MODEL_NAME"),
            model_token=get("ECHO_MODEL_TOKEN"),
            allow_publish=get("ECHO_ALLOW_PUBLISH") == "1",
            share_preferences=get("ECHO_MODEL_PREFERENCES") == "1",
        )
