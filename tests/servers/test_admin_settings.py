"""Settings updates require admin access and never disclose credential values."""

from __future__ import annotations

import socket
from copy import deepcopy
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from cloud_agent.api import admin_settings
from cloud_agent.app import install_admin_no_store
from cloud_agent.settings import SettingsEncryptionError

ADMIN = {"Authorization": "Bearer test-settings-admin"}
SECRET = "private-settings-credential"


class NoKeptLogins:
    """Saving settings forgets the kept sign-ins of every agent no longer kept: none here."""

    async def purge_logins(self, *, runtimes: list[str]) -> int:
        return 0


class FakeSettings:
    def __init__(self) -> None:
        self.revision = 4
        self.values: dict[str, Any] = {
            "limit": 20,
            "credential": "encrypted-existing",
            "name": "old",
        }
        self.updates: list[dict[str, Any]] = []

    async def read_settings(self) -> tuple[int, dict[str, Any]]:
        return self.revision, deepcopy(self.values)

    async def update_settings(
        self, changes: dict[str, Any], *, expected_revision: int | None = None
    ) -> tuple[int, dict[str, Any], dict[str, Any]]:
        if expected_revision is not None and expected_revision != self.revision:
            raise admin_settings.settings.SettingsRevisionConflict()
        previous = deepcopy(self.values)
        self.values.update(changes)
        self.updates.append(changes)
        self.revision += 1
        return self.revision, deepcopy(self.values), previous


class ValidatingSettings(FakeSettings):
    """Merges as the Postgres repository does: checked against the values it replaces."""

    async def update_settings(
        self, changes: dict[str, Any], *, expected_revision: int | None = None
    ) -> tuple[int, dict[str, Any], dict[str, Any]]:
        admin_settings.settings.validate_settings_update(self.values, {**self.values, **changes})
        return await super().update_settings(changes, expected_revision=expected_revision)


class FakeAudit:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def record_admin_action(self, **kwargs: Any) -> None:
        self.calls.append(kwargs)


def _view(revision: int, encoded: dict[str, Any]) -> dict[str, Any]:
    return {
        "revision": revision,
        "definitions": [],
        "values": {**encoded, "credential": None},
        "secret_configured": {"credential": bool(encoded.get("credential"))},
    }


def _encode(values: dict[str, Any]) -> dict[str, Any]:
    encoded = dict(values)
    for key, value in encoded.items():
        if key not in {"limit", "credential", "name"}:
            raise ValueError("Unknown setting.")
        if key == "limit" and (type(value) is not int or value < 1):
            raise ValueError("Limit must be a positive integer.")
        if key == "credential" and value is not None:
            encoded[key] = "encrypted-replacement"
    return encoded


@pytest.fixture
async def settings_api(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-settings-admin")
    monkeypatch.setattr(admin_settings.settings, "encode_changes", _encode)
    monkeypatch.setattr(admin_settings.settings, "settings_response", _view)
    monkeypatch.setattr(
        admin_settings.settings,
        "SETTINGS_BY_STORAGE_KEY",
        {key: SimpleNamespace(key=key) for key in ("limit", "credential", "name")},
    )
    applied = []
    monkeypatch.setattr(
        admin_settings.settings,
        "apply_settings",
        lambda revision, encoded: applied.append((revision, encoded)),
    )
    repository, audit = FakeSettings(), FakeAudit()
    app = FastAPI()
    app.state.storage = SimpleNamespace(
        settings=repository, audit=audit, subscription_logins=NoKeptLogins()
    )
    app.include_router(admin_settings.router)
    install_admin_no_store(app)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, repository, audit, app, applied


async def test_settings_reads_and_writes_require_admin(settings_api) -> None:
    client, repository, audit, _, applied = settings_api
    for method in ("GET", "PUT"):
        response = await client.request(
            method, "/admin/agent/settings", json={"settings": {"limit": 7}}
        )
        assert response.status_code == 401
        assert response.headers["cache-control"] == "no-store"
    assert repository.updates == audit.calls == applied == []


async def test_settings_read_hides_secrets_and_is_not_cached(settings_api) -> None:
    client, _, audit, _, _ = settings_api
    response = await client.get("/admin/agent/settings", headers=ADMIN)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["values"]["credential"] is None
    assert response.json()["secret_configured"]["credential"] is True
    assert "encrypted-existing" not in response.text
    assert audit.calls == []


async def test_recovery_access_can_read_missing_setup_before_any_sign_in(monkeypatch) -> None:
    from cloud_agent import settings

    settings.reset_settings()
    monkeypatch.setenv("ADMIN_TOKEN", "test-settings-admin")
    for definition in settings.SETTINGS:
        if definition.env:
            monkeypatch.delenv(definition.env, raising=False)
    monkeypatch.delenv("AGENT_SETTINGS_ENCRYPTION_KEY", raising=False)
    repository = FakeSettings()
    repository.values = {}
    app = FastAPI()
    app.state.storage = SimpleNamespace(
        settings=repository, audit=FakeAudit(), subscription_logins=NoKeptLogins()
    )
    app.include_router(admin_settings.router)
    install_admin_no_store(app)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.get("/admin/agent/settings")).status_code == 401
            response = await client.get("/admin/agent/settings", headers=ADMIN)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        snapshot = response.json()
        assert snapshot["setup"]["required"] is True
        assert snapshot["values"]["control_signing_secret"] is None
        assert snapshot["secret_configured"]["control_signing_secret"] is False
        assert snapshot["setup"]["bootstrap_missing"][0]["key"] == "AGENT_SETTINGS_ENCRYPTION_KEY"
    finally:
        settings.reset_settings()


async def test_a_change_reviewed_before_another_admin_saved_is_refused(settings_api) -> None:
    """What the review showed as current must still be current when it applies."""
    client, repository, audit, _, applied = settings_api
    reviewed = (await client.get("/admin/agent/settings", headers=ADMIN)).json()["revision"]
    repository.values["name"] = "saved by another admin"
    repository.revision += 1

    response = await client.put(
        "/admin/agent/settings",
        headers=ADMIN,
        json={"settings": {"name": "reviewed"}, "expected_revision": reviewed},
    )

    assert response.status_code == 409
    assert response.headers["cache-control"] == "no-store"
    assert repository.values["name"] == "saved by another admin"
    assert repository.updates == audit.calls == applied == []


async def test_a_change_reviewed_against_the_current_revision_applies(settings_api) -> None:
    client, repository, audit, _, applied = settings_api
    reviewed = (await client.get("/admin/agent/settings", headers=ADMIN)).json()["revision"]

    response = await client.put(
        "/admin/agent/settings",
        headers=ADMIN,
        json={"settings": {"name": "reviewed"}, "expected_revision": reviewed},
    )

    assert response.status_code == 200
    assert response.json()["revision"] == reviewed + 1
    assert repository.values["name"] == "reviewed"
    assert len(audit.calls) == len(applied) == 1


async def test_partial_update_preserves_values_applies_locally_and_audits_safely(
    settings_api,
) -> None:
    client, repository, audit, _, applied = settings_api
    response = await client.put(
        "/admin/agent/settings",
        headers=ADMIN,
        json={"settings": {"limit": 7, "credential": SECRET}},
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["values"] == {"limit": 7, "credential": None, "name": "old"}
    assert repository.values["credential"] == "encrypted-replacement"
    assert applied == [(5, repository.values)]
    assert audit.calls[0]["actor_id"] == "admin-token"
    assert audit.calls[0]["action"] == "agent.settings.update"
    assert audit.calls[0]["details"]["changes"] == {
        "limit": {"previous": 20, "value": 7},
        "credential": {"previous": "[redacted]", "value": "[redacted]"},
    }
    assert SECRET not in response.text + repr(audit.calls)
    assert "encrypted-replacement" not in response.text + repr(audit.calls)


async def test_secret_reset_is_recorded_without_exposing_previous_credential(settings_api) -> None:
    client, _, audit, _, _ = settings_api
    response = await client.put(
        "/admin/agent/settings", headers=ADMIN, json={"settings": {"credential": None}}
    )
    assert response.status_code == 200
    assert response.json()["secret_configured"]["credential"] is False
    assert audit.calls[0]["details"]["changes"]["credential"] == {
        "previous": "[redacted]",
        "value": None,
    }


@pytest.mark.parametrize("values", [{"limit": 0}, {"limit": True}, {"unknown": "value"}])
async def test_invalid_values_are_rejected_without_a_write(settings_api, values) -> None:
    client, repository, audit, _, applied = settings_api
    response = await client.put("/admin/agent/settings", headers=ADMIN, json={"settings": values})
    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert repository.updates == audit.calls == applied == []


async def test_a_refused_value_names_its_setting_and_what_it_takes(monkeypatch) -> None:
    """The editor marks the field the refusal names; the message says what would save."""
    monkeypatch.setenv("ADMIN_TOKEN", "test-settings-admin")
    repository, audit = FakeSettings(), FakeAudit()
    app = FastAPI()
    app.state.storage = SimpleNamespace(
        settings=repository, audit=audit, subscription_logins=NoKeptLogins()
    )
    app.include_router(admin_settings.router)
    install_admin_no_store(app)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.put(
            "/admin/agent/settings",
            headers=ADMIN,
            json={"settings": {"site.status_url": "status page please"}},
        )
    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "detail": {
            "error": {
                "type": "invalid_setting",
                "setting": "site.status_url",
                "message": "Invalid value for Status page URL (site.status_url). "
                "Use an http:// or https:// address without a fragment.",
            }
        }
    }
    assert repository.updates == audit.calls == []


@pytest.mark.parametrize(
    "url",
    [
        "http://github.example.org/api/v3",
        f"https://x-access-token:{SECRET}@github.example.org/api/v3",
        "https://github.example.org/api/v3#" + SECRET,
    ],
)
async def test_a_github_api_url_its_credentials_could_leak_through_is_refused(
    monkeypatch, url
) -> None:
    """The App's JWT, installation tokens and owners' tokens all go to this URL."""
    monkeypatch.setenv("ADMIN_TOKEN", "test-settings-admin")
    repository, audit = FakeSettings(), FakeAudit()
    app = FastAPI()
    app.state.storage = SimpleNamespace(
        settings=repository, audit=audit, subscription_logins=NoKeptLogins()
    )
    app.include_router(admin_settings.router)
    install_admin_no_store(app)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.put(
            "/admin/agent/settings", headers=ADMIN, json={"settings": {"github_api_url": url}}
        )
    assert response.status_code == 422
    assert response.json()["detail"]["error"] == {
        "type": "invalid_setting",
        "setting": "github_api_url",
        "message": "Invalid value for GitHub API URL (github_api_url). Use an https:// "
        "address without a user name, password, query or fragment.",
    }
    assert SECRET not in response.text
    assert repository.updates == audit.calls == []


@pytest.mark.parametrize(
    "body",
    [{"settings": SECRET}, {"settings": {}, "unexpected": SECRET}, [SECRET]],
)
async def test_malformed_bodies_never_echo_submitted_secrets(settings_api, body) -> None:
    client, repository, _, _, _ = settings_api
    response = await client.put("/admin/agent/settings", headers=ADMIN, json=body)
    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert SECRET not in response.text
    assert repository.updates == []


async def test_secret_encryption_failure_is_safe_and_does_not_write(
    settings_api, monkeypatch
) -> None:
    client, repository, audit, _, applied = settings_api

    def unavailable(values):
        raise SettingsEncryptionError(SECRET)

    monkeypatch.setattr(admin_settings.settings, "encode_changes", unavailable)
    response = await client.put(
        "/admin/agent/settings", headers=ADMIN, json={"settings": {"credential": SECRET}}
    )
    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert SECRET not in response.text
    assert repository.updates == audit.calls == applied == []


async def test_settings_require_database(settings_api) -> None:
    client, _, _, app, _ = settings_api
    app.state.storage = None
    response = await client.get("/admin/agent/settings", headers=ADMIN)
    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("error_type", [SettingsEncryptionError, ValueError])
async def test_unreadable_stored_configuration_returns_a_safe_error(
    settings_api, monkeypatch, error_type
) -> None:
    client, _, _, _, _ = settings_api

    def unreadable(revision, encoded):
        raise error_type(SECRET)

    monkeypatch.setattr(admin_settings.settings, "settings_response", unreadable)
    response = await client.get("/admin/agent/settings", headers=ADMIN)
    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert SECRET not in response.text


async def test_real_registry_encrypts_secrets_and_exposes_only_configured_status(
    monkeypatch,
) -> None:
    settings = admin_settings.settings
    monkeypatch.setenv("ADMIN_TOKEN", "test-settings-admin")
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "settings-test-key-at-least-32-bytes")
    monkeypatch.setattr(settings, "_values", None)
    monkeypatch.setattr(settings, "_revision", -1)
    repository, audit = FakeSettings(), FakeAudit()
    repository.values = {"max_attempts": 3}
    app = FastAPI()
    app.state.storage = SimpleNamespace(
        settings=repository, audit=audit, subscription_logins=NoKeptLogins()
    )
    app.include_router(admin_settings.router)
    install_admin_no_store(app)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.put(
            "/admin/agent/settings",
            headers=ADMIN,
            json={"settings": {"max_attempts": 2, "serper_api_key": SECRET}},
        )
    assert response.status_code == 200
    assert response.json()["values"]["serper_api_key"] is None
    assert response.json()["secret_configured"]["serper_api_key"] is True
    assert SECRET not in response.text + repr(repository.values) + repr(audit.calls)
    assert set(repository.values["serper_api_key"]) == {"ciphertext"}
    assert settings.text_setting("serper_api_key") == SECRET
    assert settings.integer_setting("max_attempts") == 2


async def _save_alert_webhook(
    monkeypatch, url: str, address: str
) -> tuple[Any, FakeSettings, FakeAudit]:
    """Submit ``url`` to the real registry, with every name resolving to ``address``."""
    settings = admin_settings.settings
    monkeypatch.setenv("ADMIN_TOKEN", "test-settings-admin")
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "settings-test-key-at-least-32-bytes")
    monkeypatch.setattr(settings, "_values", None)
    monkeypatch.setattr(settings, "_revision", -1)
    family = socket.AF_INET6 if ":" in address else socket.AF_INET

    def getaddrinfo(_host: str, port: Any, *_args: Any, **_kwargs: Any) -> list[Any]:
        sockaddr = (address, port, 0, 0) if family == socket.AF_INET6 else (address, port)
        return [(family, socket.SOCK_STREAM, 6, "", sockaddr)]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    repository, audit = FakeSettings(), FakeAudit()
    repository.values = {}
    app = FastAPI()
    app.state.storage = SimpleNamespace(
        settings=repository, audit=audit, subscription_logins=NoKeptLogins()
    )
    app.include_router(admin_settings.router)
    install_admin_no_store(app)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.put(
            "/admin/agent/settings", headers=ADMIN, json={"settings": {"alert_webhook_url": url}}
        )
    return response, repository, audit


@pytest.mark.parametrize(
    ("url", "address"),
    [
        (f"http://127.0.0.1:9000/hooks/{SECRET}", "127.0.0.1"),
        (f"https://alerts.example/hooks/{SECRET}", "10.0.0.5"),
        (f"https://alerts.example/hooks/{SECRET}", "169.254.169.254"),
        (f"https://alerts.example/hooks/{SECRET}", "::ffff:127.0.0.1"),
    ],
)
async def test_an_alert_webhook_reaching_no_public_address_is_refused_unsaved(
    monkeypatch, url, address
) -> None:
    """The control plane POSTs to whatever is saved here; each delivery is refused the same way."""
    response, repository, audit = await _save_alert_webhook(monkeypatch, url, address)

    assert response.status_code == 422
    error = response.json()["detail"]["error"]
    assert (error["type"], error["setting"]) == ("invalid_setting", "alert_webhook_url")
    assert error["message"].startswith("Invalid value for Alert webhook URL (alert_webhook_url). ")
    assert SECRET not in response.text
    assert repository.updates == audit.calls == []


async def test_an_alert_webhook_on_a_public_address_is_saved(monkeypatch) -> None:
    url = f"https://alerts.example/hooks/{SECRET}"
    response, repository, _ = await _save_alert_webhook(monkeypatch, url, "93.184.216.34")

    assert response.status_code == 200
    assert response.json()["secret_configured"]["alert_webhook_url"] is True
    assert admin_settings.settings.text_setting("alert_webhook_url") == url
    assert len(repository.updates) == 1


async def test_a_saved_smtp_password_goes_to_a_new_host_only_when_entered_again(
    monkeypatch,
) -> None:
    """The password is write-only: moving the mail transport must not take it along unseen."""
    settings = admin_settings.settings
    monkeypatch.setenv("ADMIN_TOKEN", "test-settings-admin")
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "settings-test-key-at-least-32-bytes")
    monkeypatch.setattr(settings, "_values", None)
    monkeypatch.setattr(settings, "_revision", -1)
    repository, audit = ValidatingSettings(), FakeAudit()
    repository.values = settings.encode_changes(
        {
            "accounts.smtp_host": "smtp.example.edu",
            "accounts.smtp_username": "mailer",
            "accounts.smtp_password": SECRET,
        }
    )
    stored = deepcopy(repository.values)
    app = FastAPI()
    app.state.storage = SimpleNamespace(
        settings=repository, audit=audit, subscription_logins=NoKeptLogins()
    )
    app.include_router(admin_settings.router)
    install_admin_no_store(app)
    moved = {"accounts.smtp_host": "smtp.elsewhere.example"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        refused = await client.put("/admin/agent/settings", headers=ADMIN, json={"settings": moved})
        assert refused.status_code == 422
        error = refused.json()["detail"]["error"]
        assert error["type"] == "invalid_setting"
        assert error["setting"] == "accounts.smtp_password"
        assert error["message"].startswith("Enter SMTP password again, or clear it, to change")
        assert repository.values == stored and repository.updates == audit.calls == []

        entered = await client.put(
            "/admin/agent/settings",
            headers=ADMIN,
            json={"settings": {**moved, "accounts.smtp_password": SECRET}},
        )
    assert entered.status_code == 200
    assert settings.text_setting("accounts.smtp_host") == "smtp.elsewhere.example"
    assert settings.text_setting("accounts.smtp_password") == SECRET
    assert SECRET not in refused.text + entered.text + repr(audit.calls)


@pytest.mark.parametrize("field", ["sandbox_manager_token", "workspace_broker_token"])
@pytest.mark.parametrize("value", [SECRET, None])
async def test_renamed_manager_credential_updates_preserve_storage_and_redact_audit(
    monkeypatch, field, value
) -> None:
    settings = admin_settings.settings
    monkeypatch.setenv("ADMIN_TOKEN", "test-settings-admin")
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "settings-test-key-at-least-32-bytes")
    monkeypatch.setattr(settings, "_values", None)
    monkeypatch.setattr(settings, "_revision", -1)
    repository, audit = FakeSettings(), FakeAudit()
    repository.values = settings.encode_changes({"sandbox_manager_token": "previous-" + SECRET})
    previous_ciphertext = repository.values["workspace_broker_token"]["ciphertext"]
    app = FastAPI()
    app.state.storage = SimpleNamespace(
        settings=repository, audit=audit, subscription_logins=NoKeptLogins()
    )
    app.include_router(admin_settings.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.put(
            "/admin/agent/settings", headers=ADMIN, json={"settings": {field: value}}
        )
    assert response.status_code == 200
    assert set(repository.values) == {"workspace_broker_token"}
    assert settings.text_setting("sandbox_manager_token") == (value or "")
    assert response.json()["values"]["sandbox_manager_token"] is None
    assert response.json()["secret_configured"]["sandbox_manager_token"] is bool(value)
    assert audit.calls[0]["details"]["changes"] == {
        "sandbox_manager_token": {
            "previous": "[redacted]",
            "value": "[redacted]" if value else None,
        }
    }
    assert SECRET not in response.text + repr(audit.calls)
    assert previous_ciphertext not in response.text + repr(audit.calls)
