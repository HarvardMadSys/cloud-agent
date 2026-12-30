"""The exact status, body and headers of refusals the API builds in shared helpers."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from httpx import ASGITransport, AsyncClient, MockTransport, Response
from tests.support.refusals import raises_http

from cloud_agent.api import (
    _stream_slots,
    admin_hosts,
    admin_profiling_control,
    admin_runtime_upgrades,
    host_archive_requests,
    mcp_connections,
    model_sign_in,
    turns,
)
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage, verify_admin_access
from cloud_agent.api.errors import as_http_exception
from cloud_agent.api.hosts import authenticate_host
from cloud_agent.api.model_connections import verification_failed
from cloud_agent.api.workspace_errors import _sandbox_manager_http_error
from cloud_agent.application.models.model_connection_save import VerificationRefused
from cloud_agent.application.models.model_sign_in import SignInLimitReached
from cloud_agent.domain import conversation_refusals as refusals
from cloud_agent.relays.mcp import relay as mcp_relay
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
)

_NO_DATABASE = {
    "detail": {
        "error": {
            "type": "unavailable",
            "message": "Agent jobs require a configured database.",
        }
    }
}


def _envelope(error_type: str, message: str) -> dict[str, Any]:
    return {"error": {"type": error_type, "message": message}}


@pytest.mark.parametrize(
    ("refusal", "status", "error_type", "message"),
    [
        (
            lambda: as_http_exception(refusals.ConversationChanged()),
            409,
            "conversation_changed",
            "A chat sharing this workspace changed or is still busy. Wait for all chats' "
            "messages to finish, then refresh and try again.",
        ),
        (
            lambda: as_http_exception(refusals.AttachmentsUnavailable()),
            400,
            "invalid_attachment_selection",
            "One or more uploads are no longer available. Attach them again.",
        ),
        (
            lambda: as_http_exception(refusals.AttachmentsUnavailable("One upload expired.")),
            400,
            "invalid_attachment_selection",
            "One upload expired.",
        ),
        (
            turns._question_unreachable,
            503,
            "question_unreachable",
            "Could not reach the agent's questions. Try again.",
        ),
        (
            lambda: as_http_exception(refusals.SendNowNotRunning()),
            409,
            "not_running",
            "The turn has not started, or is stopping; the message stays in line and goes "
            "when it can.",
        ),
        (
            lambda: as_http_exception(refusals.SendNowModelMismatch()),
            409,
            "send_now_model_mismatch",
            "This message chose a different model or source than the running turn; it stays "
            "in line and runs as its own turn on that choice.",
        ),
        (
            lambda: as_http_exception(refusals.SendNowSkillMismatch()),
            409,
            "send_now_skill_mismatch",
            "This message chose different skills than the running turn; it stays in line and "
            "runs as its own turn with them.",
        ),
        (
            lambda: as_http_exception(refusals.SendNowHasAttachments()),
            409,
            "send_now_has_attachments",
            "A message with uploads starts a turn of its own; it cannot join the running one.",
        ),
        (
            turns._mid_turn_input_unsupported,
            409,
            "mid_turn_input_unsupported",
            "This conversation's turn cannot take a message while it runs; the message stays "
            "in line and goes when the turn ends.",
        ),
        (
            lambda: _sandbox_manager_http_error(SandboxManagerError(413, "Too large.")),
            413,
            "workspace_unavailable",
            "Too large.",
        ),
        (
            lambda: _sandbox_manager_http_error(SandboxManagerError(500, "Broken.")),
            503,
            "workspace_unavailable",
            "Broken.",
        ),
    ],
)
def test_a_typed_refusal_keeps_its_status_and_body(
    refusal: Any, status: int, error_type: str, message: str
) -> None:
    refused = refusal()

    assert isinstance(refused, HTTPException)
    assert refused.status_code == status
    assert refused.detail == _envelope(error_type, message)
    assert refused.headers is None


def test_a_refused_stream_says_when_to_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_stream_slots, "max_streams_per_user", lambda: 1)
    slots = _stream_slots.StreamSlots()
    held = slots.acquire("owner-1")
    with pytest.raises(HTTPException) as refused:
        slots.acquire("owner-1")
    held.release()

    assert refused.value.status_code == 429
    assert refused.value.detail == _envelope(
        "too_many_streams",
        "This account already has 1 live updates open. Close a tab or two and try again.",
    )
    assert refused.value.headers == {"Retry-After": "5"}


async def test_a_limited_sign_in_says_when_to_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(model_sign_in, "start_sign_in", AsyncMock(side_effect=SignInLimitReached))
    with raises_http() as refused:
        await model_sign_in.start_model_sign_in(
            user={"user_id": "owner-1"}, store=SimpleNamespace()
        )

    assert refused.value.status_code == 429
    assert refused.value.detail == _envelope(
        "model_sign_in_rate_limited",
        "You started signing in too many times in the last hour. Try again later, or add "
        "the connection by hand.",
    )
    assert refused.value.headers == {"Retry-After": "3600"}


def _questions_app(monkeypatch: pytest.MonkeyPatch, sandbox_manager: Any) -> FastAPI:
    latest = {
        "id": "job-1",
        "user_id": "owner-1",
        "state": "running",
        "current_attempt_id": 41,
    }
    store = SimpleNamespace(
        conversation_queries=SimpleNamespace(latest_turn=AsyncMock(return_value=latest)),
        host_pool=SimpleNamespace(),
    )
    monkeypatch.setattr(
        turns, "sandbox_manager_for_attempt", AsyncMock(return_value=sandbox_manager)
    )
    app = FastAPI()
    app.include_router(turns.router)
    app.dependency_overrides[require_agent_owner] = lambda: {"user_id": "owner-1"}
    app.dependency_overrides[get_storage] = lambda: store
    return app


async def _send(app: FastAPI, method: str, path: str, **kwargs: Any) -> tuple[int, Any]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.request(method, path, **kwargs)
    return response.status_code, response.json()


async def test_an_unreadable_question_is_a_bad_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = MockTransport(lambda _request: Response(200, json={}))
    async with AsyncClient(transport=transport) as to_host:
        manager = SandboxManagerClient("http://host", "token", client=to_host)
        answer = await _send(
            _questions_app(monkeypatch, manager), "GET", "/v1/agent/threads/thread-1/questions"
        )

    assert answer == (
        502,
        {
            "detail": _envelope(
                "invalid_question_response",
                "The agent returned an invalid question. Try again.",
            )
        },
    )


async def test_a_stale_answer_says_the_question_expired(monkeypatch: pytest.MonkeyPatch) -> None:
    answer = await _send(
        _questions_app(monkeypatch, None),
        "POST",
        "/v1/agent/threads/thread-1/questions",
        json={
            "job_id": "job-2",
            "attempt_id": 41,
            "request_id": "request-1",
            "answers": {"target": ["Development"]},
        },
    )

    assert answer == (
        409,
        {
            "detail": _envelope(
                "question_expired",
                "This question's turn has ended or changed. Refresh the questions.",
            )
        },
    )


def _app_without_storage() -> FastAPI:
    app = FastAPI()
    for module in (
        admin_hosts,
        admin_profiling_control,
        admin_runtime_upgrades,
        host_archive_requests,
        mcp_connections,
        mcp_relay,
    ):
        app.include_router(module.router)
    app.dependency_overrides[verify_admin_access] = lambda: "admin-1"
    app.dependency_overrides[authenticate_host] = lambda: {"host": "host-1"}
    app.dependency_overrides[require_agent_owner] = lambda: {"user_id": "owner-1"}
    app.dependency_overrides[get_storage] = lambda: None
    return app


@pytest.mark.parametrize(
    ("method", "path", "body", "expected"),
    [
        ("GET", "/admin/agent/runner-hosts", None, _NO_DATABASE),
        ("GET", "/admin/agent/runtime-upgrades", None, _NO_DATABASE),
        (
            "POST",
            "/v1/agent/host/archive-requests",
            {"bucket": "archives", "operations": [{"action": "head_object", "key": "a"}]},
            _NO_DATABASE,
        ),
        ("GET", "/admin/agent/profiling-control", None, _NO_DATABASE),
        (
            "GET",
            "/v1/agent/mcp/connections",
            None,
            {"detail": _envelope("server_error", "MCP needs a configured database.")},
        ),
        (
            "POST",
            "/v1/agent/mcp",
            {},
            {
                "detail": _envelope(
                    "invalid_request_error",
                    "MCP is unavailable without a configured database.",
                )
            },
        ),
    ],
)
async def test_each_surface_keeps_its_own_answer_without_a_database(
    method: str, path: str, body: Any, expected: Any
) -> None:
    assert await _send(_app_without_storage(), method, path, json=body) == (503, expected)


async def test_an_invalid_body_is_refused_before_the_missing_database() -> None:
    status, _ = await _send(
        _app_without_storage(), "POST", "/v1/agent/host/archive-requests", json={}
    )
    assert status == 422


def test_a_refused_verification_lists_each_checked_model() -> None:
    status = {"model": "m-1", "status": "failed", "message": "No agent can run it.", "runtimes": []}
    refused = verification_failed("Nothing was saved.", VerificationRefused([status]))

    assert refused.status_code == 422
    assert refused.headers is None
    body = JSONResponse(content={"detail": refused.detail}).body
    assert body.startswith(
        b'{"detail":{"error":{"type":"model_connection_verification_failed",'
        b'"models":[{"model":"m-1","status":"failed",'
    )
    assert body.endswith(b'"message":"Nothing was saved."}}}')
