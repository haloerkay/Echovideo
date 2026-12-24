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
    scoped_preferences: bool = False
    feedback_require_visual: bool = False
    model_discovery: bool = False
    model_first: bool = False
    model_stream: bool = False
    live_chat: bool = False
    model_catalog: str | None = None
    otlp_url: str | None = None
    trace_dir: str | None = None
    artifact_dir: str | None = None
    s3_bucket: str | None = None
    workers: int = 4
    timeout: int = 120
    max_pending: int = 200

    def __post_init__(self):
        if not self.database.startswith(("mysql+asyncmy://", "sqlite+aiosqlite://")):
            raise ValueError("Expected mysql+asyncmy or sqlite+aiosqlite")
        for url in (self.bridge_url, self.model_url, self.otlp_url):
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
        if self.model_catalog and self.model_name:
            raise ValueError("Specify a catalog or a single model")
        if self.artifact_dir and self.s3_bucket:
            raise ValueError("Specify a private file directory or a bucket")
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
            model_discovery=get("ECHO_MODEL_DISCOVERY") == "1",
            model_first=get("ECHO_MODEL_FIRST") == "1",
            model_stream=get("ECHO_MODEL_STREAM") == "1",
            live_chat=get("ECHO_LIVE_CHAT") == "1",
            feedback_require_visual=get("ECHO_FEEDBACK_REQUIRE_VISUAL") == "1",
            model_catalog=get("ECHO_MODEL_CATALOG") or None,
            otlp_url=get("ECHO_OTLP_URL") or None,
            trace_dir=get("ECHO_TRACE_DIR") or None,
            artifact_dir=get("ECHO_ARTIFACT_DIR") or None,
            s3_bucket=get("ECHO_S3_BUCKET") or None,
            allow_publish=get("ECHO_ALLOW_PUBLISH") == "1",
            share_preferences=get("ECHO_MODEL_PREFERENCES") == "1",
            scoped_preferences=get("ECHO_MODEL_SCOPED_PREFERENCES") == "1",
        )
