"""What ``/v1/agent/config`` says about the owner's own disabled model connections."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from httpx import ASGITransport, AsyncClient
from tests.support.fake_storage import (
    _OWNER,
    FakeStorage,
)
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _build_app,
    _FakeOwners,
)
from tests.support.owners import connection_row
from tests.support.saved_settings import adopt_settings

from cloud_agent import settings
from cloud_agent.api.deps import get_owner_directory
from cloud_agent.application.models import model_sign_in_secret as secret
from cloud_agent.application.weather import WEATHER_SETTING
from cloud_agent.domain.model_sign_in import KEY_BASE_URL, KEY_SECRET
from cloud_agent.domain.subscriptions import enabled_key

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.asyncio


async def _config(
    connections: Callable[[str], list[dict[str, Any]]],
    subscription_models: dict[str, tuple[str, ...]] | None = None,
) -> dict[str, Any]:
    """The owner's config while their connections are ``connections(user_id)``."""
    store = FakeStorage()
    store.owner_listed_models = {_OWNER: subscription_models or {}}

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


async def test_grok_build_is_offered_only_while_its_owners_sign_in_is(monkeypatch) -> None:
    """It runs on no connection, so without the offer nothing could run it."""
    monkeypatch.setattr(settings, "_values", None)
    monkeypatch.setattr(settings, "_revision", -1)

    body = await _config(lambda user: [connection_row(user)])
    assert "grok" not in body["runtimes"]
    assert {"claude-code", "codex"} <= set(body["runtimes"])
    assert body["sign_in_only_runtimes"] == []

    settings.apply_settings(1, settings.encode_changes({enabled_key("grok"): True}))
    body = await _config(lambda user: [])
    assert "grok" in body["runtimes"]
    # The composer keeps it apart, with the other agents a sign-in runs.
    assert body["sign_in_only_runtimes"] == ["grok"]
    (source,) = body["subscription_sources"]
    assert source["id"] == "sub_grok" and source["name"] == "Grok"
    assert source["model_runtimes"] == {
        "grok-4.7": ["grok"],
        "grok-4.6": ["grok"],
        "grok-4.5": ["grok"],
    }
    # A plan runs only in the composer's own-subscription mode, so the other
    # mode still says how to set up a connection.
    assert body["model_connection_required"] is True

    # An agent a connection also runs is never sign-in only, even offered on a plan.
    settings.apply_settings(
        2,
        settings.encode_changes({enabled_key("grok"): True, enabled_key("claude-code"): True}),
    )
    body = await _config(lambda user: [])
    assert "claude-code" in body["runtimes"]
    assert body["sign_in_only_runtimes"] == ["grok"]


async def test_an_owner_is_offered_the_models_their_own_cli_listed(monkeypatch) -> None:
    """No setting lists them: what the owner's signed-in CLI listed replaces the defaults."""
    monkeypatch.setattr(settings, "_values", None)
    monkeypatch.setattr(settings, "_revision", -1)
    settings.apply_settings(
        1, settings.encode_changes({enabled_key("grok"): True, enabled_key("codex"): True})
    )

    body = await _config(lambda user: [], {"codex": ("gpt-6.1-sol", "gpt-6-luna")})
    sources = {source["id"]: source for source in body["subscription_sources"]}
    assert sources["sub_codex"]["models"] == ["gpt-6.1-sol", "gpt-6-luna"]
    assert sources["sub_codex"]["model_runtimes"] == {
        "gpt-6.1-sol": ["codex"],
        "gpt-6-luna": ["codex"],
    }
    # Grok Build listed nothing for this owner yet: its defaults.
    assert sources["sub_grok"]["models"] == ["grok-4.7", "grok-4.6", "grok-4.5"]


async def test_weather_is_offered_until_an_administrator_turns_it_off(monkeypatch) -> None:
    assert (await _config(lambda user: []))["weather_enabled"] is True
    adopt_settings(monkeypatch, {WEATHER_SETTING: False})
    assert (await _config(lambda user: []))["weather_enabled"] is False


async def test_vs_code_is_offered_only_once_an_administrator_turns_it_on(monkeypatch) -> None:
    assert (await _config(lambda user: []))["vscode_enabled"] is False
    adopt_settings(monkeypatch, {"vscode_enabled": True})
    assert (await _config(lambda user: []))["vscode_enabled"] is True


async def test_vs_code_extensions_are_the_administrators_list(monkeypatch) -> None:
    assert "esbenp.prettier-vscode" in (await _config(lambda user: []))["vscode_extensions"]
    adopt_settings(monkeypatch, {"vscode_extensions": ""})
    assert (await _config(lambda user: []))["vscode_extensions"] == []
    adopt_settings(monkeypatch, {"vscode_extensions": "vscodevim.vim, dracula-theme"})
    assert (await _config(lambda user: []))["vscode_extensions"] == [
        "vscodevim.vim",
        "dracula-theme",
    ]
