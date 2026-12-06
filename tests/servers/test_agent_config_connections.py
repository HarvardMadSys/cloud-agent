"""What ``/v1/agent/config`` says about the owner's own disabled model connections."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from httpx import ASGITransport, AsyncClient
from tests.servers.test_agent_jobs_api import (  # noqa: F401 -- autouse fixtures
    _OWNER,
    FakeStorage,
    _api_key_secret,
    _build_app,
    _FakeOwners,
)
from tests.support.owners import connection_row

from cloud_agent.api.deps import get_owner_directory
from cloud_agent.application import model_sign_in_secret as secret
from cloud_agent.domain.model_sign_in import KEY_BASE_URL, KEY_SECRET

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.asyncio


async def _config(connections: Callable[[str], list[dict[str, Any]]]) -> dict[str, Any]:
    """The owner's config while their connections are ``connections(user_id)``."""
    store = FakeStorage()

    async def listed(*, user_id):
        return connections(user_id)

    store.list_model_connections = listed  # type: ignore[method-assign]
    app = _build_app(store)
    app.dependency_overrides[get_owner_directory] = _FakeOwners
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        response = await client.get("/v1/agent/config")
    assert response.status_code == 200, response.text
    return response.json()


async def test_a_disabled_connection_that_could_run_is_counted(monkeypatch) -> None:
    """An owner whose only connection is disabled is asked to enable it, not to add one."""
    body = await _config(lambda user: [connection_row(user, enabled=False)])
    assert body["model_connections"] == []
    assert body["model_connection_required"] is True
    assert body["disabled_model_connections"] == 1

    # Enabling a connection with no verified model would not let anything run.
    body = await _config(lambda user: [{**connection_row(user, enabled=False), "model_checks": {}}])
    assert body["model_connection_required"] is True
    assert body["disabled_model_connections"] == 0

    # Nor is one counted while the deployment has switched connections off.
    monkeypatch.setenv("AGENT_MODEL_CONNECTIONS_ENABLED", "0")
    body = await _config(lambda user: [connection_row(user, enabled=False)])
    assert body["disabled_model_connections"] == 0


async def test_an_enabled_connection_is_not_counted() -> None:
    body = await _config(lambda user: [connection_row(user)])
    assert body["model_connection_required"] is False
    assert body["disabled_model_connections"] == 0


async def test_kept_models_says_whether_a_connection_could_take_one(monkeypatch) -> None:
    """The composer asks what the provider keeps only for a connection on its origin."""
    values = {KEY_BASE_URL: "https://provider.example/v1", KEY_SECRET: "s" * 40}
    monkeypatch.setattr(secret, "text_setting", lambda key: values.get(key, ""))

    assert (await _config(lambda user: [connection_row(user)]))["kept_models"] is True
    assert (await _config(lambda user: [connection_row(user, enabled=False)]))[
        "kept_models"
    ] is False
    assert (await _config(lambda user: []))["kept_models"] is False

    values[KEY_SECRET] = ""
    assert (await _config(lambda user: [connection_row(user)]))["kept_models"] is False
    values[KEY_SECRET] = "s" * 40
    monkeypatch.setenv("AGENT_MODEL_CONNECTIONS_ENABLED", "0")
    assert (await _config(lambda user: [connection_row(user)]))["kept_models"] is False
