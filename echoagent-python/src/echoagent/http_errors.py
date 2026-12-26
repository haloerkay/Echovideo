"""HTTP-only projection. Never serialize exception text, provider details or input values."""

from .contracts import AgentError

# ApiExceptionHandler.domain is authoritative, even for exceptions raised
# without an explicit status. The last two conflicts are Python's write fences.
_STATUS = {
    401: ("UNAUTHORIZED", "AUTH_CONTEXT_EXPIRED"),
    403: ("FORBIDDEN",),
    404: (
        "RUN_NOT_FOUND",
        "RESULT_NOT_FOUND",
        "SESSION_NOT_FOUND",
        "QA_NOT_FOUND",
        "TRACE_NOT_FOUND",
        "MEMORY_NOT_FOUND",
        "CONTENT_CITATION_NOT_FOUND",
    ),
    409: (
        "IDEMPOTENCY_CONFLICT",
        "CLARIFICATION_CONFLICT",
        "STORAGE_FENCED",
        "QA_CONFLICT",
        "DRAFT_CONFLICT",
        "INDEX_CONFLICT",
        "MODEL_REVISION_UNAVAILABLE",
        "MEMORY_VERSION_CONFLICT",
        "VIDEO_VERSION_CHANGED",
        "STORAGE_VERSION_CONFLICT",
        "STALE_WORKER_LEASE",
    ),
    410: ("EVENTS_EXPIRED",),
    413: ("TRACE_TOO_LARGE",),
    429: ("CAPACITY_EXCEEDED", "MEMORY_QUOTA_EXCEEDED", "CONTENT_QUERY_BUSY"),
    503: (
        "STORAGE_UNAVAILABLE",
        "OBJECT_STORE_UNAVAILABLE",
        "ARTIFACT_UNAVAILABLE",
        "BUSINESS_UNAVAILABLE",
        "BUSINESS_TIMEOUT",
        "QA_UNAVAILABLE",
        "PUBLICATION_UNAVAILABLE",
        "MEMORY_UNAVAILABLE",
        "MODEL_CATALOG_INVALID",
        "VIDEO_CONTENT_UNAVAILABLE",
        "TRACE_UNAVAILABLE",
        "CONTENT_RESULT_UNAVAILABLE",
    ),
    504: ("CONTENT_QUERY_TIMEOUT",),
}
STATUS = {code: status for status, codes in _STATUS.items() for code in codes}

# Several Java call sites use the same code but provide different reasons.
# Use fixed, non-identifying defaults and the controller-specific text below.
_MESSAGES = {
    "UNAUTHORIZED": "Login required",
    "AUTH_CONTEXT_EXPIRED": "Submit a new authenticated request",
    "FORBIDDEN": "Video is outside the authenticated scope",
    "RUN_NOT_FOUND": "Run not found",
    "RESULT_NOT_FOUND": "Result not found",
    "SESSION_NOT_FOUND": "Session not found",
    "QA_NOT_FOUND": "Question not found",
    "TRACE_NOT_FOUND": "Trace not found",
    "MEMORY_NOT_FOUND": "Memory is missing or unavailable",
    "CONTENT_CITATION_NOT_FOUND": "Citation is unavailable in this video context",
    "IDEMPOTENCY_CONFLICT": "Idempotency key belongs to a different request",
    "CLARIFICATION_CONFLICT": "Clarification does not belong to this session or was already resumed",
    "STORAGE_FENCED": "The writer no longer owns this operation",
    "QA_CONFLICT": "The question has changed. Reload it before editing.",
    "DRAFT_CONFLICT": "草稿状态已更新，请刷新。",
    "INDEX_CONFLICT": "Concurrent index update",
    "MODEL_REVISION_UNAVAILABLE": "Model does not match the accepted execution policy",
    "MEMORY_VERSION_CONFLICT": "Memory changed; reload before editing",
    "VIDEO_VERSION_CHANGED": "Player media version is unavailable or changed; refresh the video",
    "STORAGE_VERSION_CONFLICT": "The stored record has changed. Reload it before editing.",
    "STALE_WORKER_LEASE": "The worker no longer owns this job",
    "EVENTS_EXPIRED": "Read the final Snapshot; event retention expired",
    "TRACE_TOO_LARGE": "Trace exceeds viewer limits",
    "CAPACITY_EXCEEDED": "Service capacity reached. Try again later.",
    "MEMORY_QUOTA_EXCEEDED": "Personal memory quota reached",
    "CONTENT_QUERY_BUSY": "Content reader is busy; retry shortly",
    "STORAGE_UNAVAILABLE": "Storage is temporarily unavailable",
    "OBJECT_STORE_UNAVAILABLE": "Private object storage is unavailable",
    "ARTIFACT_UNAVAILABLE": "Artifact is missing or inconsistent",
    "BUSINESS_UNAVAILABLE": "Business service unavailable",
    "BUSINESS_TIMEOUT": "Business call deadline exceeded",
    "QA_UNAVAILABLE": "Question service is unavailable",
    "PUBLICATION_UNAVAILABLE": "暂时无法确认发布结果，请先核对发布状态。",
    "MEMORY_UNAVAILABLE": "Personal memory storage is unavailable",
    "MODEL_CATALOG_INVALID": "The model catalog is invalid",
    "VIDEO_CONTENT_UNAVAILABLE": "Video content is unavailable",
    "TRACE_UNAVAILABLE": "Trace archive unavailable",
    "CONTENT_RESULT_UNAVAILABLE": "The requested content is unavailable",
    "CONTENT_QUERY_TIMEOUT": "Content query deadline exceeded",
    "INVALID_REQUEST": "Request validation failed",
    "INVALID_CURSOR": "Invalid history cursor",
    "INVALID_OPERATION_STATE": "No waiting analysis",
    "DRAFT_NOT_FOUND": "草稿不存在。",
    "DRAFT_NOT_READY": "请等待草稿生成完成。",
    "INVALID_DRAFT": "草稿内容无效，请核对后再确认。",
    "NOT_FOUND": "Resource not found",
    "NOTES_NOT_FOUND": "Notes unavailable",
    "NOTES_NOT_READY": "Notes are not ready",
    "NOTES_RETRY_UNAVAILABLE": "This notes job cannot be retried",
    "NOTES_IDEMPOTENCY_CONFLICT": "This key belongs to another notes request",
    "NOTES_SOURCE_CONFLICT": "The source of the notes has changed",
    "MEMORY_DISABLED": "Personal memory is disabled",
    "MEMORY_SOURCE_UNAVAILABLE": "The memory source is unavailable",
    "MEMORY_CONTEXT_CHANGED": "The memory context changed. Reload before continuing.",
    "INVALID_EVIDENCE": "The source data could not be verified",
    "INVALID_PLAYBACK_RANGE": "Invalid playback range",
    "INVALID_ANALYSIS_RANGE": "Invalid analysis range",
    "CONTENT_MEDIA_UNSUPPORTED": "Platform media is outside supported limits",
    "CONTENT_AUDIO_UNAVAILABLE": "No usable audio for this media range",
    "CONTENT_GRANT_EXPIRED": "Content processing grant expired",
    "CONTENT_GRANT_REVOKED": "Platform media permission revoked",
    "INVALID_MODEL_RESPONSE": "The model response could not be verified",
    "MODEL_NOT_AVAILABLE": "Requested model is disabled or unknown",
    "MODEL_UNAVAILABLE": "The model service is unavailable",
    "ARTIFACT_TOO_LARGE": "Artifact exceeds its size limit",
    "PAYLOAD_TOO_LARGE": "Payload exceeds its size limit",
    "VIDEO_MODEL_UNAVAILABLE": "The video model is unavailable",
    "VIDEO_MODEL_TIMEOUT": "Video analysis deadline exceeded",
    "VIDEO_ANALYSIS_CAPACITY_EXCEEDED": "Video understanding is busy",
    "STORAGE_CORRUPT": "Stored record is inconsistent",
    "OPERATION_RESULT_UNKNOWN": "The result is unknown. Check the operation before retrying.",
    "EXECUTION_POLICY_CHANGED": "The execution policy no longer matches the run",
    "RUNNER_LOST": "The interrupted run has no safe recovery point",
    "RUN_INACTIVE": "The run is no longer active",
    "WAITING_AUTH": "The operation needs renewed authorization",
    "DEADLINE_EXCEEDED": "The operation deadline was exceeded",
    "CANCELLED": "The operation was cancelled",
}

# Error codes can also come from persisted jobs. Return only recognized names.
# Internal failure details stay in the workflow, not in the HTTP response.
_OTHER_CODES = frozenset(
    """
    ACCOUNT_FROZEN ADAPTER_TIMEOUT ANALYSIS_REVISION_UNAVAILABLE ATTEMPTS_EXHAUSTED
    COMMENT_CONTEXT_TOO_DEEP CONTENT_AUTHORITY_UNAVAILABLE CONTENT_PROCESSING_FAILED
    CONTENT_RETRY_BUDGET_EXHAUSTED DIGEST_UNAVAILABLE EMBEDDING_CALL_BUDGET_EXCEEDED
    EVIDENCE_REQUIRED FEEDBACK_UNIT_TOO_LARGE FULL_ANALYSIS_TOO_LARGE HISTORY_READ_ONLY
    INCOMPLETE_MODEL_RESPONSE INVALID_ANALYSIS INVALID_ANSWER INVALID_ARGUMENTS INVALID_ARTIFACT
    INVALID_CHECKPOINT INVALID_COMMENT_CONTEXT INVALID_FEEDBACK_CONFIGURATION INVALID_LIVE_REQUEST
    INVALID_PLAN_PROPOSAL INVALID_TOOL_CALL INVALID_TRANSACTION INVALID_TRANSCRIPT_TIMING
    INVALID_UPSTREAM_ADMISSION INVALID_UPSTREAM_RUN INVALID_VIDEO_ANALYSIS INVALID_WORKER_LEASE
    MISSING_PLAN_BUDGET MODEL_CALL_BUDGET_EXCEEDED MODEL_REFUSAL MODEL_RESULT_UNKNOWN
    MODEL_TOKEN_BUDGET_EXCEEDED NOTES_BUDGET_EXCEEDED NOTES_CALL_UNKNOWN NOTES_CONTENT_OMITTED
    NOTES_DOCUMENT_TOO_LARGE NOTES_INVALID_DRAFT NOTES_QUALITY_REJECTED NOTES_SYNTHESIS_LIMIT
    NO_PROGRESS OTLP_REJECTED PLAN_BUDGET_BUSY PLAN_SCHEMA_REQUIRED REPORT_NO_TOPICS
    REQUEST_BOUND_TO_PREVIOUS_WRITER RESULT_TOO_LARGE ROUTING_CONFLICT ROUTING_UNAVAILABLE
    STALE_PREPARATION STEP_LIMIT STORAGE_LOCK_ORDER STORAGE_MIGRATION_REQUIRED STORAGE_PROFILE_MISMATCH
    STORAGE_SOURCE_NOT_FOUND TASK_CONSTRAINT_VIOLATION TOOL_FAILURE_LIMIT TOOL_NOT_AVAILABLE
    UPSTREAM_REDIRECT_REJECTED VIDEO_TRANSCRIPTION_REJECTED WORKER_LEASES_DISABLED
    """.split()
)


def _message(code, route):
    route = route.removeprefix("/api/agent")
    if code == "UNAUTHORIZED":
        if "/creator-draft" in route:
            return "请先登录。"
        if "/reports/" in route or "/trace-payloads/" in route or route.startswith("/traces/"):
            return "Bearer authentication required"
        if route.startswith(("/runs", "/sessions")) and not ("/analysis" in route or "/memory" in route):
            return "Bearer authentication is required"
    if code == "FORBIDDEN" and route.endswith("/access"):
        return "Only the video author may open the assistant"
    if code == "RESULT_NOT_FOUND":
        if "/artifacts/" in route:
            return "Artifact not found"
        if "/evidence/" in route:
            return "Evidence not found"
        if route.endswith("/analysis"):
            return "No analysis associated with this run"
        if "/reports/" in route:
            return "Report JSON unavailable" if route.endswith("/json") else "Report not found"
    if code == "INVALID_CURSOR":
        if route.endswith("/events"):
            return "Invalid event cursor"
        if route.endswith("/messages"):
            return "Invalid message cursor"
    if code == "CAPACITY_EXCEEDED" and route.endswith("/events"):
        return "SSE subscriber limit reached"
    return _MESSAGES.get(code, "The operation could not be completed")


def public_error(exc: AgentError, route: str):
    """Return status and error DTO. Only the registered route template affects the wording."""
    code = exc.code
    if type(code) is not str or (code not in _MESSAGES and code not in _OTHER_CODES):
        return 400, {"code": "INVALID_REQUEST", "message": _MESSAGES["INVALID_REQUEST"]}
    status = STATUS.get(code, exc.status)
    if type(status) is not int or status not in (400, 401, 403, 404, 409, 410, 413, 429, 502, 503, 504):
        status = 400
    return status, {"code": code, "message": _message(code, route)}
