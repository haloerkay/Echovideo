"""The public projection is independent of exception payloads and worker status codes."""

import re
from pathlib import Path
from typing import Annotated
from unittest.mock import AsyncMock
from uuid import UUID

import httpx
import pytest
from fastapi import Header, HTTPException
from sqlalchemy.exc import SQLAlchemyError

from echoagent.app import build_app
from echoagent.contracts import AgentError
from echoagent.http_errors import STATUS, public_error

BASE = "/api/agent"
RUN = f"/runs/{UUID(int=1)}"
JAVA = (
    Path(__file__).resolve().parents[2]
    / "EchoVideo/agent/src/main/java/com/tianmu/agent/api/ApiExceptionHandler.java"
)
JAVA_STATUS = {
    "UNAUTHORIZED": 401,
    "FORBIDDEN": 403,
    "NOT_FOUND": 404,
    "CONFLICT": 409,
    "GONE": 410,
    "PAYLOAD_TOO_LARGE": 413,
    "TOO_MANY_REQUESTS": 429,
    "SERVICE_UNAVAILABLE": 503,
    "GATEWAY_TIMEOUT": 504,
}
PRIVATE = "private-site-value-932"
VALIDATION = {"code": "INVALID_REQUEST", "message": "Request validation failed"}


def java_codes():
    source = JAVA.read_text(encoding="utf-8")
    cases = re.findall(r"case\s+([^;]+?)\s*->\s*HttpStatus\.(\w+)\s*;", source)
    return {code: JAVA_STATUS[tag] for names, tag in cases for code in re.findall(r'"([A-Z_]+)"', names)}


def test_all_java_status_codes_and_both_python_conflicts_are_accounted_for():
    expected = java_codes()
    assert len(expected) == 37
    assert STATUS == {**expected, "STORAGE_VERSION_CONFLICT": 409, "STALE_WORKER_LEASE": 409}


@pytest.fixture
async def client():
    api = build_app()
    svc = AsyncMock()
    api.state.service = svc

    @api.get("/fault")
    async def fault():
        raise api.state.failure

    @api.get("/validation")
    async def validate(boom: Annotated[str, Header()]):
        raise HTTPException(status_code=422, detail=boom)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url="http://localhost") as c:
        yield c, api.state


@pytest.mark.parametrize("code", [*java_codes(), "STORAGE_VERSION_CONFLICT", "STALE_WORKER_LEASE"])
async def test_java_domain_mapping_not_the_raise_site_default(client, code):
    c, state = client
    error = AgentError(code)
    assert error.status == 400 and str(error) == code
    error.__cause__ = ValueError(PRIVATE)
    error.add_note(PRIVATE)
    state.failure = error
    response = await c.get("/fault")
    assert response.status_code == java_codes().get(code, 409)
    result = response.json()
    assert set(result) == {"code", "message"} and result["code"] == code
    assert len(result["message"].split()) >= 2 or "。" in result["message"]
    assert result["message"] != code and PRIVATE not in response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-type"] == "application/json"
    assert error.status == 400


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("INVALID_DRAFT", 400),
        ("NOTES_NOT_FOUND", 400),
        ("NOT_FOUND", 404),
        ("MEMORY_CONTEXT_CHANGED", 409),
        ("OPERATION_RESULT_UNKNOWN", 409),
        ("PAYLOAD_TOO_LARGE", 413),
        ("VIDEO_ANALYSIS_CAPACITY_EXCEEDED", 429),
        ("VIDEO_MODEL_TIMEOUT", 503),
    ],
)
def test_keep_python_extensions_and_explicit_status(code, status):
    result, body = public_error(AgentError(code, status), "/fault")
    assert result == status
    assert body["code"] == code and body["message"] != code


@pytest.mark.parametrize(
    "failure",
    [
        AgentError("Bearer " + PRIVATE),
        AgentError("CODE\n" + PRIVATE),
        AgentError("https://untrusted.invalid/?auth=" + PRIVATE),
        AgentError("UNRECOGNIZED_UPSTREAM_SECRET"),
        AgentError("UNRECOGNIZED_UPSTREAM_SECRET", 503),
        AgentError(None),
        AgentError(["UNAUTHORIZED"]),
        AgentError("INVALID_REQUEST", 422),
        AgentError("INVALID_REQUEST", 403.0),
    ],
)
async def test_unknown_or_corrupt_code_never_echoed(client, failure):
    c, state = client
    state.failure = failure
    failure.args = (PRIVATE,)
    response = await c.get("/fault")
    assert response.status_code == 400 and response.json() == VALIDATION


async def test_storage_error_has_no_statement_or_connection_details(client):
    c, state = client
    state.failure = SQLAlchemyError(PRIVATE)
    response = await c.get("/fault")
    assert response.status_code == 503
    assert response.json() == {"code": "STORAGE_UNAVAILABLE", "message": "Storage is temporarily unavailable"}


@pytest.mark.parametrize(
    ("url", "code", "message"),
    [
        (RUN, "UNAUTHORIZED", "Bearer authentication is required"),
        (RUN + "/creator-draft", "UNAUTHORIZED", "请先登录。"),
        (RUN + "/analysis", "UNAUTHORIZED", "Login required"),
        (RUN + "/reports/doc", "UNAUTHORIZED", "Bearer authentication required"),
        (RUN + "/memory-jobs", "UNAUTHORIZED", "Login required"),
        ("/traces/test", "UNAUTHORIZED", "Bearer authentication required"),
        ("/videos/1001/access", "FORBIDDEN", "Only the video author may open the assistant"),
        (RUN + "/artifacts/access", "FORBIDDEN", "Video is outside the authenticated scope"),
        (RUN + "/analysis", "RESULT_NOT_FOUND", "No analysis associated with this run"),
        (RUN + "/evidence/abc", "RESULT_NOT_FOUND", "Evidence not found"),
        (RUN + "/artifacts/abc", "RESULT_NOT_FOUND", "Artifact not found"),
        (RUN + "/reports/doc", "RESULT_NOT_FOUND", "Report not found"),
        (RUN + "/reports/doc/json", "RESULT_NOT_FOUND", "Report JSON unavailable"),
        (RUN + "/events", "CAPACITY_EXCEEDED", "SSE subscriber limit reached"),
        (RUN + "/events", "INVALID_CURSOR", "Invalid event cursor"),
        (f"/sessions/{UUID(int=1)}/messages", "INVALID_CURSOR", "Invalid message cursor"),
    ],
)
async def test_registered_controller_message_not_user_supplied_path(client, url, code, message):
    c, state = client
    state.service.authenticate.side_effect = AgentError(code)
    response = await c.get(BASE + url)
    assert response.status_code == java_codes().get(code, 400)
    assert response.json() == {"code": code, "message": message}


@pytest.mark.parametrize(
    ("method", "url", "options"),
    [
        ("GET", BASE + "/runs/" + PRIVATE, {}),
        ("GET", BASE + RUN + "/events", {"headers": {"Last-Event-ID": PRIVATE}}),
        ("GET", BASE + "/videos/mine", {"params": {"limit": PRIVATE}}),
        ("POST", BASE + "/runs", {"json": {"message": PRIVATE, "secret": PRIVATE}}),
        ("POST", BASE + "/runs", {"json": {"message": PRIVATE}, "headers": {"Idempotency-Key": "bad key"}}),
        ("POST", BASE + "/runs", {"content": b'{"bad":"' + PRIVATE.encode()}),
        (
            "POST",
            BASE + "/runs",
            {"content": b"\xff" + PRIVATE.encode(), "headers": {"Content-Type": "application/json"}},
        ),
        ("GET", "/validation", {"headers": {"boom": PRIVATE}}),
    ],
)
async def test_invalid_body_header_path_query_never_returns_framework_422(client, method, url, options):
    c, state = client
    response = await c.request(method, url, **options)
    assert response.status_code == 400 and response.json() == VALIDATION
    state.service.authenticate.assert_not_called()


async def test_framework_method_and_missing_route_still_behave_normally(client):
    c, _ = client
    assert (await c.get("/no-route")).status_code == 404
    denied = await c.delete(BASE + "/runs")
    assert denied.status_code == 405 and "POST" in denied.headers["allow"]
