"""Creating the deployment's GitHub App from the dashboard, from the start route to the save."""

from __future__ import annotations

import json
import secrets
from copy import deepcopy
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.servers.test_model_sign_in_api import FakeOAuthStates
from tests.support.services import use_services

from cloud_agent import settings
from cloud_agent.api import admin_github_app as api
from cloud_agent.api.deps import get_storage, verify_admin_access
from cloud_agent.api.errors import install_domain_errors
from cloud_agent.application.integrations import github_app_manifest as flow
from cloud_agent.setting_definition import SettingsRevisionConflict

START = "/admin/agent/source-control/github-app/manifest"
FINISH = "/admin/agent/source-control/github-app/manifest/finish"
_WEB = "https://agents.example.org"
# Drawn per run, like the key below: nothing secret-shaped is committed.
_CLIENT_SECRET = secrets.token_hex(20)
_PEM = (
    rsa.generate_private_key(public_exponent=65537, key_size=2048)
    .private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
    .decode()
)


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "settings-root-key-for-manifest-tests-01")
    settings.apply_settings(1, settings.encode_changes({"web_base_url": _WEB}))
    yield
    settings.reset_settings()


class FakeSettings:
    """``agent_settings``: merges encoded changes, one revision per write."""

    def __init__(self) -> None:
        self.revision = 1
        self.values: dict[str, Any] = settings.encode_changes({"web_base_url": _WEB})
        self.writes: list[dict[str, Any]] = []
        #: Who each update was recorded as.
        self.authors: list[tuple[str, str]] = []

    async def read_settings(self):
        return self.revision, deepcopy(self.values)

    async def update_settings(self, changes, *, actor_id, admin_ip, expected_revision=None):
        if expected_revision is not None and expected_revision != self.revision:
            raise SettingsRevisionConflict
        self.values.update(changes)
        self.writes.append(dict(changes))
        self.authors.append((actor_id, admin_ip))
        self.revision += 1
        return self.revision, deepcopy(self.values)


class FakeAudit:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def record_admin_action(self, **kwargs: Any) -> None:
        self.calls.append(kwargs)


class _Store:
    def __init__(self) -> None:
        self.source_control = FakeOAuthStates()
        self.settings = FakeSettings()
        self.audit = FakeAudit()


class GitHub:
    """The conversion and the bot lookup: records each request and answers as told."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status = 201
        self.body: Any = {
            "id": 4436561,
            "slug": "example-agents",
            "name": "Example Agents",
            "owner": {"login": "example-org"},
            "html_url": "https://github.com/apps/example-agents",
            "client_id": "Iv23liExample0123",
            "client_secret": _CLIENT_SECRET,
            "webhook_secret": None,
            "pem": _PEM,
        }
        self.bot_status = 200

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path.startswith("/users/"):
            if self.bot_status != 200:
                return httpx.Response(self.bot_status, json={"message": "Not Found"})
            return httpx.Response(200, json={"id": 311076219, "login": "example-agents[bot]"})
        return httpx.Response(self.status, json=self.body)


@pytest.fixture(autouse=True)
def github(monkeypatch) -> GitHub:
    endpoint = GitHub()
    monkeypatch.setattr(flow, "github_transport", lambda: httpx.MockTransport(endpoint.handler))
    return endpoint


def _app(store: _Store, admin: str = "admin-1") -> FastAPI:
    app = FastAPI()
    app.include_router(api.router)
    install_domain_errors(app)
    app.dependency_overrides[get_storage] = lambda: store
    app.dependency_overrides[verify_admin_access] = lambda: admin
    return app


async def _post(store: _Store, path: str, body: dict[str, Any], admin: str = "admin-1"):
    async with AsyncClient(
        transport=ASGITransport(app=_app(store, admin)), base_url="http://test"
    ) as client:
        return await client.post(path, json=body)


async def _start(store: _Store, admin: str = "admin-1", **body: Any) -> dict[str, Any]:
    response = await _post(store, START, {"name": "Example Agents", **body}, admin)
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    started = response.json()
    url = urlsplit(started["action_url"])
    return {
        "page": f"{url.scheme}://{url.netloc}{url.path}",
        "state": parse_qs(url.query)["state"][0],
        "manifest": json.loads(started["manifest"]),
    }


async def test_the_manifest_names_this_deployment_and_asks_for_no_webhook():
    """The App asks for these permissions and none over workflow files."""
    # The page sends an empty login for the administrator's own account.
    started = await _start(_Store(), organization="")

    assert started["page"] == "https://github.com/settings/apps/new"
    assert started["manifest"] == {
        "name": "Example Agents",
        "url": _WEB,
        "redirect_url": f"{_WEB}/admin/settings/github-app",
        "callback_urls": [f"{_WEB}/connected?provider=github"],
        "request_oauth_on_install": True,
        "setup_on_update": False,
        "public": True,
        "hook_attributes": {"url": _WEB, "active": False},
        "default_events": [],
        "default_permissions": flow.PERMISSIONS,
    }
    # Exactly these: contents, pull requests and repository creation to write, no workflows.
    assert flow.PERMISSIONS == {
        "actions": "write",
        "checks": "read",
        "contents": "write",
        "issues": "write",
        "metadata": "read",
        "pull_requests": "write",
        "repository_creation": "write",
        "statuses": "read",
    }


async def test_an_organization_gets_its_own_page_and_a_private_app_stays_private():
    """Spaces around a login are dropped."""
    started = await _start(_Store(), organization=" example-org ", public=False)

    assert started["page"] == "https://github.com/organizations/example-org/settings/apps/new"
    assert started["manifest"]["public"] is False


@pytest.mark.parametrize(
    ("body", "error"),
    [
        ({"name": "x" * 35}, "github_app_name_invalid"),
        ({"name": "Agents", "organization": "../evil"}, "github_app_owner_invalid"),
        # Only white space: stripped, it would name the administrator's own account.
        # The page's JavaScript trim keeps U+0085, so it sends that.
        ({"name": "Agents", "organization": "   "}, "github_app_owner_invalid"),
        ({"name": "Agents", "organization": "\u0085"}, "github_app_owner_invalid"),
    ],
)
async def test_a_bad_name_or_owner_is_refused_before_any_state(body, error):
    store = _Store()
    response = await _post(store, START, body)

    assert response.status_code == 400
    assert response.json()["detail"]["error"]["type"] == error
    assert store.source_control.rows == {}


async def test_without_a_web_address_nothing_starts():
    settings.apply_settings(2, settings.encode_changes({"web_base_url": ""}))
    store = _Store()
    response = await _post(store, START, {"name": "Agents"})

    assert response.json()["detail"]["error"]["type"] == "github_app_manifest_unavailable"
    assert store.source_control.rows == {}


async def test_a_github_server_other_than_github_com_is_refused():
    settings.apply_settings(
        2,
        settings.encode_changes(
            {"web_base_url": _WEB, "github_api_url": "https://github.example.org/api/v3"}
        ),
    )
    response = await _post(_Store(), START, {"name": "Agents"})

    assert response.json()["detail"]["error"]["type"] == "github_app_manifest_unsupported"


async def test_replacing_a_configured_app_needs_confirmation():
    settings.apply_settings(
        2, settings.encode_changes({"web_base_url": _WEB, "github_app_id": "77"})
    )
    store = _Store()

    refused = await _post(store, START, {"name": "Agents"})
    assert refused.status_code == 409
    assert refused.json()["detail"]["error"]["type"] == "github_app_configured"
    assert store.source_control.rows == {}

    await _start(store, replace=True)
    assert len(store.source_control.rows) == 1


async def test_starts_are_limited_per_administrator():
    store = _Store()
    for _ in range(flow.STARTS_PER_HOUR):
        await _start(store)

    limited = await _post(store, START, {"name": "Agents"})
    assert limited.status_code == 429
    assert limited.headers["Retry-After"] == "3600"
    await _start(store, admin="admin-2")


async def test_finish_saves_every_credential_in_one_write_and_answers_none(github):
    store = _Store()
    started = await _start(store)

    response = await _post(store, FINISH, {"code": "a1b2c3", "state": started["state"]})

    assert response.status_code == 201, response.text
    assert response.headers["Cache-Control"] == "no-store"
    created = response.json()
    assert created == {
        "app_id": 4436561,
        "slug": "example-agents",
        "name": "Example Agents",
        "owner": "example-org",
        "html_url": "https://github.com/apps/example-agents",
        "install_url": "https://github.com/apps/example-agents/installations/new",
        "coauthor": ("Example Agents <311076219+example-agents[bot]@users.noreply.github.com>"),
        "revision": 2,
    }
    assert _CLIENT_SECRET not in response.text and "PRIVATE KEY" not in response.text
    conversion = github.requests[0]
    assert conversion.method == "POST"
    assert str(conversion.url) == "https://api.github.com/app-manifests/a1b2c3/conversions"

    assert len(store.settings.writes) == 1
    write = store.settings.writes[0]
    assert set(write) == {
        "github_app_id",
        "github_app_client_id",
        "github_app_client_secret",
        "github_app_private_key",
        "github_app_install_url",
        "github_coauthor",
    }
    # Secrets are stored encrypted, never as sent.
    assert _CLIENT_SECRET not in json.dumps(write) and "PRIVATE KEY" not in json.dumps(write)

    # Applied at once: the App reads as configured with its key.
    assert settings.text_setting("github_app_id") == "4436561"
    assert settings.text_setting("github_app_client_id") == "Iv23liExample0123"
    assert settings.setting_env("AGENT_GITHUB_APP_PRIVATE_KEY") == _PEM.strip() + "\n"
    assert settings.setting_env("AGENT_GITHUB_APP_CLIENT_SECRET") == _CLIENT_SECRET

    # The saved settings are recorded with the save, in the same name.
    assert store.settings.authors == [("admin-1", "127.0.0.1")]
    (audit,) = store.audit.calls
    assert audit["action"] == "agent.source_control.github_app_created"
    assert audit["details"]["app_id"] == 4436561
    assert _CLIENT_SECRET not in json.dumps(audit, default=str)


def _configure(store: _Store, app_id: str) -> None:
    """What another administrator, or another replica, saves."""
    store.settings.values["github_app_id"] = app_id
    store.settings.revision += 1


@pytest.mark.parametrize("before", ["", "77"])
async def test_an_app_configured_after_the_start_is_not_replaced(github, before):
    store = _Store()
    if before:
        _configure(store, before)
        settings.apply_settings(*await store.settings.read_settings())
    started = await _start(store, replace=bool(before))
    _configure(store, "88")

    response = await _post(store, FINISH, {"code": "a1b2c3", "state": started["state"]})

    assert response.status_code == 409
    assert response.json()["detail"]["error"]["type"] == "github_app_changed"
    assert github.requests == [] and store.settings.writes == []
    assert store.settings.values["github_app_id"] == "88"


async def test_the_app_that_was_to_be_replaced_is(github):
    store = _Store()
    _configure(store, "77")
    settings.apply_settings(*await store.settings.read_settings())
    started = await _start(store, replace=True)

    response = await _post(store, FINISH, {"code": "a1b2c3", "state": started["state"]})

    assert response.status_code == 201, response.text
    assert store.settings.values["github_app_id"] == "4436561"


async def test_an_app_configured_during_the_exchange_is_kept_and_the_new_one_named(
    github, monkeypatch
):
    store = _Store()
    started = await _start(store)

    def configured_meanwhile(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            _configure(store, "88")
        return github.handler(request)

    monkeypatch.setattr(flow, "github_transport", lambda: httpx.MockTransport(configured_meanwhile))
    response = await _post(store, FINISH, {"code": "a1b2c3", "state": started["state"]})

    assert response.status_code == 409
    error = response.json()["detail"]["error"]
    assert error["type"] == "github_app_changed"
    assert "delete it at https://github.com/apps/example-agents" in error["message"]
    assert _CLIENT_SECRET not in response.text
    assert store.settings.values["github_app_id"] == "88" and store.audit.calls == []


async def test_a_bot_github_does_not_name_yet_leaves_the_co_author_alone(github):
    github.bot_status = 404
    store = _Store()
    started = await _start(store)

    response = await _post(store, FINISH, {"code": "a1b2c3", "state": started["state"]})

    assert response.status_code == 201
    assert response.json()["coauthor"] == ""
    assert "github_coauthor" not in store.settings.writes[0]


async def test_a_state_works_once_and_only_for_its_administrator(github):
    store = _Store()
    started = await _start(store)

    other = await _post(store, FINISH, {"code": "a1b2c3", "state": started["state"]}, "admin-2")
    assert other.status_code == 400
    assert other.json()["detail"]["error"]["type"] == "github_app_manifest_state_invalid"
    assert github.requests == []

    # The other administrator's attempt did not spend it.
    first = await _post(store, FINISH, {"code": "a1b2c3", "state": started["state"]})
    assert first.status_code == 201
    again = await _post(store, FINISH, {"code": "a1b2c3", "state": started["state"]})
    assert again.json()["detail"]["error"]["type"] == "github_app_manifest_state_invalid"
    assert len(store.settings.writes) == 1


@pytest.mark.parametrize("code", ["../../user", "x" * 129])
async def test_a_code_that_is_not_one_is_never_sent(github, code):
    store = _Store()
    started = await _start(store)

    response = await _post(store, FINISH, {"code": code, "state": started["state"]})

    assert response.json()["detail"]["error"]["type"] == "github_app_manifest_code_invalid"
    assert github.requests == []


async def test_a_spent_code_saves_nothing(github):
    github.status = 404
    store = _Store()
    started = await _start(store)

    response = await _post(store, FINISH, {"code": "a1b2c3", "state": started["state"]})

    assert response.status_code == 400
    assert response.json()["detail"]["error"]["type"] == "github_app_manifest_code_invalid"
    assert store.settings.writes == []
    assert settings.text_setting("github_app_id") == ""


@pytest.mark.parametrize(
    "change",
    [
        {"pem": "-----BEGIN RSA PRIVATE KEY-----\nnot a key\n-----END RSA PRIVATE KEY-----\n"},
        {"id": "4436561"},
        {"client_secret": ""},
    ],
)
async def test_an_answer_this_service_cannot_use_saves_nothing(github, change):
    github.body = {**github.body, **change}
    store = _Store()
    started = await _start(store)

    response = await _post(store, FINISH, {"code": "a1b2c3", "state": started["state"]})

    assert response.status_code == 503
    assert response.json()["detail"]["error"]["type"] == "github_app_manifest_invalid_upstream"
    assert store.settings.writes == []
    assert settings.text_setting("github_app_id") == ""


async def test_a_save_that_fails_after_the_conversion_names_the_app_to_delete(github, monkeypatch):
    store = _Store()
    started = await _start(store)

    async def refuse(changes, **_saving):
        raise settings.SettingsEncryptionError("no key")

    monkeypatch.setattr(store.settings, "update_settings", refuse)
    response = await _post(store, FINISH, {"code": "a1b2c3", "state": started["state"]})

    assert response.status_code == 503
    error = response.json()["detail"]["error"]
    assert error["type"] == "github_app_manifest_save_failed"
    assert "https://github.com/apps/example-agents" in error["message"]
    assert _CLIENT_SECRET not in response.text
    assert store.audit.calls == []


async def test_an_app_that_was_saved_is_not_to_be_deleted(github, monkeypatch):
    """Its credentials are here, although the settings could not be loaded."""
    store = _Store()
    started = await _start(store)

    def unreadable(revision, encoded):
        raise settings.SettingsEncryptionError("unreadable")

    monkeypatch.setattr(settings, "apply_settings", unreadable)
    response = await _post(store, FINISH, {"code": "a1b2c3", "state": started["state"]})

    assert response.status_code == 503
    error = response.json()["detail"]["error"]
    assert error["type"] == "settings_saved_not_loaded"
    assert "Delete it" not in error["message"]
    assert len(store.settings.writes) == 1


async def test_both_routes_need_an_administrator(monkeypatch, github):
    monkeypatch.setenv("ADMIN_TOKEN", "test-manifest-admin")
    store = _Store()
    app = FastAPI()
    app.include_router(api.router)
    install_domain_errors(app)
    use_services(app, storage=store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for path, body in ((START, {"name": "Agents"}), (FINISH, {"code": "c", "state": "s"})):
            response = await client.post(path, json=body)
            assert response.status_code == 401
        allowed = await client.post(
            START,
            json={"name": "Agents"},
            headers={"Authorization": "Bearer test-manifest-admin"},
        )
    assert allowed.status_code == 200
    assert store.source_control.rows
    assert github.requests == []
