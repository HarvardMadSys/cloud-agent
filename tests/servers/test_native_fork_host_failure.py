"""A native Fork the retaining host fails is answered like any sandbox manager failure."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

# Imported pytest fixtures are intentionally named by test parameters.
# ruff: noqa: F811
import pytest
from httpx import (
    ASGITransport,
    AsyncClient,
    Response,
)
from tests.support.host_calls import UNREADABLE, AnswersCalls, Asked, answers
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _build_app,
    _create_job,
    store,
)

from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent_shared.contract.manager_sessions import END_FORK, FORK_SESSION

if TYPE_CHECKING:
    from tests.support.fake_storage import (
        FakeStorage,
    )

pytestmark = pytest.mark.asyncio


async def _fork(store: FakeStorage, monkeypatch: pytest.MonkeyPatch, manager: Any) -> Response:
    """The answer to Fork on a chat whose host is ``manager``."""
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: manager)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job_id = await _create_job(client)
        source = store.jobs[job_id]
        source["state"] = "succeeded"
        source["thread_sandbox"] = {
            "thread_id": source["thread_id"],
            "sandbox_id": "asbx_shared",
            "host": "runner-a",
            "generation": 1,
            "activation_generation": 1,
            "container_id": "container-shared",
            "runtime_id": "claude-code",
            "runtime_version": "2.1.220",
            "native_session_id": "native-session-source",
            "state": "running",
            "resident_slot_id": 0,
            "resident_slot_capacity": 8,
        }
        return await client.post(
            f"/v1/agent/jobs/{job_id}/fork", headers={"Idempotency-Key": "host-fails"}
        )


@pytest.mark.parametrize(
    ("host_status", "message", "answered", "answered_message"),
    [
        (429, "slow down", 429, "slow down"),
        (500, "host fell over", 503, "host fell over"),
        (
            404,
            "shared chat workspace is not materialized",
            409,
            "This chat has no retained workspace.",
        ),
    ],
)
async def test_a_native_fork_the_host_fails_is_answered_like_any_sandbox_manager_failure(
    store: FakeStorage,
    monkeypatch,
    host_status: int,
    message: str,
    answered: int,
    answered_message: str,
):
    """The host's own failure keeps its bounded status and type while the host may still fork."""

    class SandboxManager(AnswersCalls):
        @answers(FORK_SESSION)
        async def fork(self, _asked: Asked) -> dict[str, Any]:
            raise SandboxManagerError(host_status, message)

        @answers(END_FORK)
        async def end(self, _asked: Asked) -> dict[str, Any]:
            return {"ended": False}

    response = await _fork(store, monkeypatch, SandboxManager())

    assert response.status_code == answered, response.text
    assert response.json() == {
        "detail": {"error": {"type": "workspace_unavailable", "message": answered_message}}
    }


async def test_a_receipt_that_cannot_be_read_leaves_the_fork_in_progress(
    store: FakeStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The host may have made the child, which the same request finds later."""
    ended: list[Asked] = []

    class SandboxManager(AnswersCalls):
        @answers(FORK_SESSION)
        async def fork(self, _asked: Asked) -> dict[str, Any]:
            raise UNREADABLE

        @answers(END_FORK)
        async def end(self, asked: Asked) -> dict[str, Any]:
            ended.append(asked)
            return {"ended": True}

    response = await _fork(store, monkeypatch, SandboxManager())

    assert response.status_code == 502, response.text
    assert response.json()["detail"]["error"]["type"] == "invalid_native_fork_receipt"
    (operation,) = store.session_forks.values()
    assert operation["state"] == "preparing"
    assert ended == []
