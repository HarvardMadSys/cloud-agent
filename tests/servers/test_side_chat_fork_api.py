"""A Fork made for a side chat says so, and only then is the child marked (#1691)."""

# ruff: noqa: F811
from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _create_job,
    client,
    store,
)

from cloud_agent.application.turns import session_fork
from cloud_agent.domain.session_fork import ForkRefused

if TYPE_CHECKING:
    from httpx import AsyncClient
    from tests.support.fake_storage import FakeStorage


async def _forked_with(
    client: AsyncClient,
    store: FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
    **request: Any,
) -> dict[str, Any]:
    """The arguments the route hands the store for one Fork request."""
    source_id = await _create_job(client)
    store.jobs[source_id].update(state="succeeded", thread_sandbox={"sandbox_id": "asbx_shared"})
    seen: dict[str, Any] = {}

    async def _prepare(**kwargs: Any) -> dict[str, Any]:
        seen.update(kwargs)
        raise ForkRefused("host_removed")

    monkeypatch.setattr(store, "prepare_session_fork", _prepare)
    response = await client.post(f"/v1/agent/jobs/{source_id}/fork", **request)
    assert response.status_code == 409
    return seen


async def test_a_fork_for_a_side_chat_marks_its_child(
    client: AsyncClient, store: FakeStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = await _forked_with(
        client,
        store,
        monkeypatch,
        json={"side_chat": True},
        headers={"Idempotency-Key": "side-chat-request"},
    )

    assert seen["side_chat"] is True
    assert seen["idempotency_key"] == "side-chat-request"


@pytest.mark.parametrize("request_body", [None, {"side_chat": False}])
async def test_an_ordinary_fork_is_no_side_chat(
    client: AsyncClient,
    store: FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
    request_body: dict[str, Any] | None,
) -> None:
    request = {} if request_body is None else {"json": request_body}
    seen = await _forked_with(client, store, monkeypatch, **request)

    assert seen["side_chat"] is False
    assert seen["rewind"] is False


async def test_an_edit_and_rewind_says_so_to_the_store(
    client: AsyncClient, store: FakeStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = await _forked_with(client, store, monkeypatch, json={"rewind": True})

    assert seen["rewind"] is True
    assert seen["side_chat"] is False


async def test_a_fork_request_with_an_unknown_purpose_is_refused(client: AsyncClient) -> None:
    source_id = await _create_job(client)

    response = await client.post(
        f"/v1/agent/jobs/{source_id}/fork", json={"side_chat": "sometimes"}
    )

    assert response.status_code == 422


@pytest.mark.parametrize("requested", [True, False])
async def test_the_fork_log_names_the_mark_the_child_was_made_with(
    caplog: pytest.LogCaptureFixture, requested: bool
) -> None:
    """A replay returns the child its key made, so the log reports that child's mark."""

    class _SessionFork:
        async def prepare_session_fork(self, **_: Any) -> dict[str, Any]:
            # The key's earlier request made a side chat; this one is a replay.
            return {
                "id": "asfork_1",
                "state": "ready",
                "target_side_chat_of": "athr_main",
                "host_receipt": {"copy": None},
            }

        async def finalize_session_fork(self, *, operation_id: str) -> dict[str, Any]:
            return {"id": "ajob_child", "thread_id": "athr_side"}

    store = SimpleNamespace(session_fork=_SessionFork())
    source = {
        "runtime": "claude-code",
        "state": "succeeded",
        "thread_sandbox": {"sandbox_id": "asbx_shared"},
    }

    with caplog.at_level(logging.INFO, logger=session_fork.logger.name):
        forked = await session_fork.fork_settled_turn(
            store,  # type: ignore[arg-type]
            source,
            job_id="ajob_source",
            user_id="user-1",
            idempotency_key="side-chat-request",
            side_chat=requested,
        )

    assert forked.job["id"] == "ajob_child"
    [record] = [r for r in caplog.records if getattr(r, "event", None) == "agent_job_forked"]
    assert getattr(record, "side_chat", None) is True
