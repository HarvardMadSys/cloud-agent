"""A Fork made for a side chat says so, and only then is the child marked (#1691).

The store's own handling of the mark (the owner's lists leave a side chat out,
and its conversation's archive and delete take it along) is tested on real
Postgres in ``tests/integration/storage/test_side_chat_threads.py``.
"""

# ruff: noqa: F811
from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _create_job,
    client,
    store,
)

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
        return {"error": "host_removed"}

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


@pytest.mark.parametrize("request_body", [None, {}, {"side_chat": False}])
async def test_an_ordinary_fork_is_no_side_chat(
    client: AsyncClient,
    store: FakeStorage,
    monkeypatch: pytest.MonkeyPatch,
    request_body: dict[str, Any] | None,
) -> None:
    request = {} if request_body is None else {"json": request_body}
    seen = await _forked_with(client, store, monkeypatch, **request)

    assert seen["side_chat"] is False


async def test_a_fork_request_with_an_unknown_purpose_is_refused(client: AsyncClient) -> None:
    source_id = await _create_job(client)

    response = await client.post(
        f"/v1/agent/jobs/{source_id}/fork", json={"side_chat": "sometimes"}
    )

    assert response.status_code == 422
