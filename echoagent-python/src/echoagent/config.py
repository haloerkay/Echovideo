import os
from collections.abc import Mapping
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
    memory_embedding_port: int | None = None
    memory_embedding_model: str | None = None
    memory_embedding_min_cosine: float = 0.90
    chat_summaries: bool = False
    background_memory: bool = False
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
    memory_embedding_verify_topic: bool = False
    model_guided: bool = False
    model_structured: bool = False
    autonomous: bool = False
    generative_digest: bool = False
    memory_vectors: bool = False
    memory_embedding_dimensions: int | None = None
    memory_consolidation: bool = False
    worker_leases: bool = False
    storage_normalized: bool = False
    storage_pooled: bool = False
    sse_redis_url: str | None = field(default=None, repr=False)
    process_role: str = "all"
    worker_tls_dir: str | None = field(default=None, repr=False)
    adaptive_preparation: bool = False
    joint_recognition: bool = False
    faq_file: str | None = field(default=None, repr=False)
    faq_entries: Mapping[str, tuple[str, str, str]] | None = field(
        default=None, init=False, repr=False, compare=False
    )
    faq_digest: str | None = field(default=None, init=False, repr=False)

    def __post_init__(self):
        if self.faq_file is not None:
            if not self.bridge_url:
                raise ValueError("ECHO_FAQ_FILE requires business mode")
            from . import faq

            entries, digest = faq.load(self.faq_file)
            object.__setattr__(self, "faq_entries", entries)
            object.__setattr__(self, "faq_digest", digest)
        if type(self.adaptive_preparation) is not bool or type(self.joint_recognition) is not bool:
            raise ValueError("Invalid preparation option")
        if self.joint_recognition and not (self.adaptive_preparation and self.autonomous):
            raise ValueError("ECHO_JOINT_RECOGNITION requires ECHO_ADAPTIVE_PREPARATION and ECHO_AUTONOMOUS")
        if self.sse_redis_url is not None:
            from .sse_broker import validate_url

            validate_url(self.sse_redis_url)
        if (
            type(self.storage_pooled) is not bool
            or self.storage_pooled
            and not (self.storage_normalized and self.database.startswith("mysql+asyncmy://"))
        ):
            raise ValueError("ECHO_STORAGE_POOLED requires normalized MySQL storage")
        if self.process_role not in ("all", "api", "worker"):
            raise ValueError("ECHO_PROCESS_ROLE must be all, api or worker")
        if self.process_role != "all":
            if not (self.storage_pooled and self.worker_leases):
                raise ValueError("Separate roles require pooled storage and worker leases")
            if self.bridge_url and not self.worker_tls_dir:
                raise ValueError("Separate business roles require a private ECHO_WORKER_TLS_DIR")
        if type(self.storage_normalized) is not bool:
            raise ValueError("Invalid storage option")
        if type(self.worker_leases) is not bool:
            raise ValueError("Invalid worker lease option")
        if not all(
            type(flag) is bool
            for flag in (self.generative_digest, self.memory_vectors, self.memory_consolidation)
        ):
            raise ValueError("Invalid memory or digest option")
        if self.generative_digest and not (self.chat_summaries and (self.model_name or self.model_catalog)):
            raise ValueError("ECHO_GENERATIVE_DIGEST requires ECHO_CHAT_SUMMARIES=1 and a model")
        dims = self.memory_embedding_dimensions
        if dims is not None and (type(dims) is not int or not 2 <= dims <= 4096):
            raise ValueError("Expected 2 to 4096 memory embedding dimensions")
        if (
            type(self.autonomous) is not bool
            or self.autonomous
            and not (self.model_structured and (self.model_name or self.model_catalog))
        ):
            raise ValueError("ECHO_AUTONOMOUS requires a configured model and ECHO_MODEL_STRUCTURED=1")
        if self.model_structured and not self.model_guided:
            raise ValueError("ECHO_MODEL_STRUCTURED requires ECHO_MODEL_GUIDED=1")
        if self.model_guided and not self.model_first:
            raise ValueError("ECHO_MODEL_GUIDED requires ECHO_MODEL_FIRST=1")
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
        if (
            type(self.memory_embedding_min_cosine) not in (int, float)
            or not 0.5 <= self.memory_embedding_min_cosine <= 1
        ):
            raise ValueError("Expected a memory embedding similarity threshold from 0.5 to 1")
        if self.memory_vectors and not (
            self.share_preferences
            and self.memory_embedding_port
            and dims
            and self.memory_embedding_min_cosine >= 0.90
        ):
            raise ValueError(
                "ECHO_MEMORY_VECTORS requires preferences, a local embedder, dimensions and cosine >= 0.90"
            )
        if self.memory_embedding_port is not None or self.memory_embedding_model is not None:
            from .memory_semantic import validate_config

            validate_config(self.memory_embedding_port, self.memory_embedding_model)
        if not isinstance(self.memory_embedding_verify_topic, bool):
            raise ValueError("Invalid topic verification flag")
        if self.memory_embedding_verify_topic and not self.memory_embedding_port:
            raise ValueError("Topic verification requires a local memory embedding service")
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
            model_guided=get("ECHO_MODEL_GUIDED") == "1",
            model_structured=get("ECHO_MODEL_STRUCTURED") == "1",
            autonomous=get("ECHO_AUTONOMOUS") == "1",
            adaptive_preparation=get("ECHO_ADAPTIVE_PREPARATION") == "1",
            joint_recognition=get("ECHO_JOINT_RECOGNITION") == "1",
            faq_file=get("ECHO_FAQ_FILE") or None,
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
            memory_embedding_port=int(port) if (port := get("ECHO_MEMORY_EMBEDDING_PORT")) else None,
            memory_embedding_model=get("ECHO_MEMORY_EMBEDDING_MODEL") or None,
            memory_embedding_min_cosine=float(get("ECHO_MEMORY_EMBEDDING_MIN_COSINE", "0.90")),
            memory_embedding_verify_topic=get("ECHO_MEMORY_EMBEDDING_VERIFY_TOPIC") == "1",
            chat_summaries=get("ECHO_CHAT_SUMMARIES") == "1",
            generative_digest=get("ECHO_GENERATIVE_DIGEST") == "1",
            memory_vectors=get("ECHO_MEMORY_VECTORS") == "1",
            memory_embedding_dimensions=int(dims)
            if (dims := get("ECHO_MEMORY_EMBEDDING_DIMENSIONS"))
            else None,
            memory_consolidation=get("ECHO_MEMORY_CONSOLIDATION") == "1",
            worker_leases=get("ECHO_WORKER_LEASES") == "1",
            storage_normalized=get("ECHO_STORAGE_NORMALIZED") == "1",
            storage_pooled=get("ECHO_STORAGE_POOLED") == "1",
            sse_redis_url=get("ECHO_SSE_REDIS_URL") or None,
            process_role=get("ECHO_PROCESS_ROLE", "all"),
            worker_tls_dir=get("ECHO_WORKER_TLS_DIR") or None,
            background_memory=get("ECHO_MEMORY_BACKGROUND") == "1",
        )
