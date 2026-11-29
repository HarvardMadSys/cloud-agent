"""The sign-in provider's secret: sent to that provider's origin, and to nothing else."""

from __future__ import annotations

import httpx
import pytest

from cloud_agent import settings
from cloud_agent.application import model_connection_check as check, model_sign_in_secret as secret
from cloud_agent.domain.model_sign_in import (
    KEY_BASE_URL,
    KEY_SECRET,
    MODEL_SIGN_IN_SETTINGS,
    configured_provider,
)
from cloud_agent.setting_definition import SettingTooShort

_SECRET = "s3cret-" + "a" * 32
_BASE_URL = "https://api.provider.example/v1"


@pytest.fixture
def configured(monkeypatch):
    """The provider's Base URL and the deployment's secret, as an administrator saved them."""
    values = {KEY_BASE_URL: _BASE_URL, KEY_SECRET: _SECRET}
    monkeypatch.setattr(secret, "text_setting", lambda key: values.get(key, ""))
    return values


# -- where it goes -------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        _BASE_URL,
        "https://api.provider.example/v1/chat/completions",
        # Claude Code's SDK drops one trailing /v1 and appends its own path.
        "https://api.provider.example/v1/messages",
        "https://api.provider.example/anthropic/v1/models?limit=1000",
        "https://API.Provider.Example:443/v1/models",
    ],
)
def test_a_request_to_the_providers_origin_carries_the_secret(configured, url) -> None:
    assert secret.secret_headers(url) == {"X-Application-Secret": _SECRET}
    assert secret.keeps_key_from_sandbox(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://other.example/v1",
        # Names that only look like the provider's.
        "https://api.provider.example.evil.example/v1",
        "https://evil.example/api.provider.example/v1",
        "https://api.provider.example@evil.example/v1",
        "https://provider.example/v1",
        # The same host, another port or scheme.
        "https://api.provider.example:8443/v1",
        "http://api.provider.example/v1",
        "not a url",
        "",
    ],
)
def test_a_request_anywhere_else_never_does(configured, url) -> None:
    assert secret.secret_headers(url) == {}
    assert not secret.keeps_key_from_sandbox(url)


@pytest.mark.parametrize(
    "values",
    [
        {KEY_BASE_URL: _BASE_URL, KEY_SECRET: ""},
        {KEY_BASE_URL: _BASE_URL, KEY_SECRET: "   "},
        {KEY_BASE_URL: "", KEY_SECRET: _SECRET},
        {KEY_BASE_URL: "http://api.provider.example/v1", KEY_SECRET: _SECRET},
    ],
)
def test_without_both_settings_nothing_changes(monkeypatch, values) -> None:
    monkeypatch.setattr(secret, "text_setting", lambda key: values.get(key, ""))
    assert secret.secret_headers(_BASE_URL) == {}
    assert not secret.keeps_key_from_sandbox(_BASE_URL)


def test_an_unconfigured_deployment_relays_no_owner_connection() -> None:
    """The settings' defaults: every owner connection hands its key to its own sandbox."""
    assert not secret.keeps_key_from_sandbox(_BASE_URL)


# -- the control plane's own calls ---------------------------------------------------


async def _sent(url: str) -> httpx.Request:
    seen: list[httpx.Request] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    async with check._client(httpx.MockTransport(handle)) as client:
        await client.get(url, headers={"authorization": "Bearer sk-owner"})
    return seen[0]


@pytest.mark.asyncio
async def test_verification_and_listings_send_it_to_the_provider(configured) -> None:
    request = await _sent("https://api.provider.example/v1/models")
    assert request.headers["x-application-secret"] == _SECRET
    assert request.headers["authorization"] == "Bearer sk-owner"


@pytest.mark.asyncio
async def test_a_check_of_any_other_connection_sends_nothing(configured) -> None:
    request = await _sent("https://other.example/v1/models")
    assert "x-application-secret" not in request.headers


@pytest.mark.asyncio
async def test_a_caller_cannot_put_another_secret_in_its_place(configured) -> None:
    seen: list[httpx.Request] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    async with check._client(httpx.MockTransport(handle)) as client:
        await client.get(_BASE_URL, headers={"X-Application-Secret": "something-else"})
    assert seen[0].headers.get_list("x-application-secret") == [_SECRET]


# -- the setting ----------------------------------------------------------------------


def _setting():
    return settings.SETTINGS_BY_KEY[KEY_SECRET]


def test_the_secret_is_a_write_only_setting_with_no_environment_variable() -> None:
    setting = _setting()
    assert setting in MODEL_SIGN_IN_SETTINGS
    assert setting.secret and setting.env is None and setting.default == ""
    assert setting.definition()["secret"] is True


def test_it_is_optional_and_held_to_what_a_header_carries() -> None:
    setting = _setting()
    assert setting.validate("") == ""
    assert setting.validate(_SECRET) == _SECRET
    with pytest.raises(SettingTooShort):
        setting.validate("a" * 31)
    for bad in ("a" * 20 + " " + "a" * 20, "a" * 40 + "\n", "é" * 40):
        with pytest.raises(ValueError, match="Application secret") as refused:
            setting.validate(bad)
        # The message never repeats what was typed.
        assert bad not in str(refused.value)


def test_sign_in_works_without_a_secret() -> None:
    provider = configured_provider(
        {
            "model_sign_in.name": "Example Inference",
            "model_sign_in.authorize_url": "https://console.provider.example/authorize/key",
            "model_sign_in.key_url": "https://console.provider.example/v1/auth/keys",
            "model_sign_in.base_url": _BASE_URL,
            "model_sign_in.models": "model-a",
        }
    )
    assert provider is not None and provider.base_url == _BASE_URL
