"""Settings updates require admin access and never disclose credential values."""

from __future__ import annotations

import json
import socket
from copy import deepcopy
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.services import use_services

from cloud_agent.api import admin_settings
from cloud_agent.api.errors import install_domain_errors
from cloud_agent.app import install_admin_no_store
from cloud_agent.settings import SettingsEncryptionError

ADMIN = {"Authorization": "Bearer test-settings-admin"}
SECRET = "private-settings-credential"


class FakeSettings:
    def __init__(self) -> None:
        self.revision = 4
        self.values: dict[str, Any] = {
            "limit": 20,
            "credential": "encrypted-existing",
            "name": "old",
        }
        self.updates: list[dict[str, Any]] = []
        #: Who each update was recorded as. What the record says is checked in
        #: ``tests/unit/test_audited_changes.py`` and against the database in
        #: ``tests/integration/storage/test_configuration_audit.py``.
        self.authors: list[tuple[str, str]] = []

    async def read_settings(self) -> tuple[int, dict[str, Any]]:
        return self.revision, deepcopy(self.values)

    async def update_settings(
        self,
        changes: dict[str, Any],
        *,
        actor_id: str,
        admin_ip: str,
        expected_revision: int | None = None,
    ) -> tuple[int, dict[str, Any]]:
        if expected_revision is not None and expected_revision != self.revision:
            raise admin_settings.settings.SettingsRevisionConflict()
        self.values.update(changes)
        self.updates.append(changes)
        self.authors.append((actor_id, admin_ip))
        self.revision += 1
        return self.revision, deepcopy(self.values)


class ValidatingSettings(FakeSettings):
    """Merges as the Postgres repository does: checked against the values it replaces."""

    async def update_settings(
        self, changes: dict[str, Any], **saving: Any
    ) -> tuple[int, dict[str, Any]]:
        admin_settings.settings.validate_settings_update(self.values, {**self.values, **changes})
        return await super().update_settings(changes, **saving)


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
        if key == "credential" and value is not None:
            encoded[key] = "encrypted-replacement"
    return encoded


@pytest.fixture
async def settings_api(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-settings-admin")
    monkeypatch.setattr(admin_settings.settings, "encode_changes", _encode)
    monkeypatch.setattr(admin_settings.settings, "settings_response", _view)
    applied = []
    monkeypatch.setattr(
        admin_settings.settings,
        "apply_settings",
        lambda revision, encoded: applied.append((revision, encoded)),
    )
    repository, audit = FakeSettings(), FakeAudit()
    app = FastAPI()
    use_services(app, storage=SimpleNamespace(settings=repository, audit=audit))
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
    use_services(app, storage=SimpleNamespace(settings=repository, audit=FakeAudit()))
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
    assert len(repository.authors) == len(applied) == 1
    # The repository records the change with it; a second record here would show it twice.
    assert audit.calls == []


async def test_partial_update_preserves_values_and_applies_locally(settings_api) -> None:
    client, repository, _, _, applied = settings_api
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
    assert repository.authors == [("admin-token", "127.0.0.1")]
    assert SECRET not in response.text
    assert "encrypted-replacement" not in response.text


async def test_invalid_values_are_rejected_without_a_write(settings_api) -> None:
    client, repository, audit, _, applied = settings_api
    response = await client.put(
        "/admin/agent/settings", headers=ADMIN, json={"settings": {"unknown": "value"}}
    )
    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert repository.updates == audit.calls == applied == []


async def test_a_refused_value_names_its_setting_and_what_it_takes(monkeypatch) -> None:
    """The editor marks the field the refusal names; the message says what would save."""
    monkeypatch.setenv("ADMIN_TOKEN", "test-settings-admin")
    repository, audit = FakeSettings(), FakeAudit()
    app = FastAPI()
    use_services(app, storage=SimpleNamespace(settings=repository, audit=audit))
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
                "message": "Invalid value for Status page (site.status_url). "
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
    use_services(app, storage=SimpleNamespace(settings=repository, audit=audit))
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
        "message": "Invalid value for GitHub API address (github_api_url). Use an https:// "
        "address without a user name, password, query or fragment.",
    }
    assert SECRET not in response.text
    assert repository.updates == audit.calls == []


@pytest.mark.parametrize(
    "body",
    [{"settings": SECRET}, {"settings": {}, "unexpected": SECRET}],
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


async def test_a_save_that_cannot_be_loaded_says_that_it_is_saved(
    settings_api, monkeypatch
) -> None:
    client, repository, _, app, _ = settings_api
    install_domain_errors(app)

    def unreadable(revision, encoded):
        raise SettingsEncryptionError(SECRET)

    monkeypatch.setattr(admin_settings.settings, "apply_settings", unreadable)
    response = await client.put(
        "/admin/agent/settings", headers=ADMIN, json={"settings": {"limit": 7}}
    )
    assert (response.status_code, response.headers["cache-control"]) == (503, "no-store")
    assert response.json()["detail"]["error"]["type"] == "settings_saved_not_loaded"
    assert SECRET not in response.text
    assert len(repository.updates) == 1


async def test_settings_require_database(settings_api) -> None:
    client, _, _, app, _ = settings_api
    use_services(app, storage=None)
    response = await client.get("/admin/agent/settings", headers=ADMIN)
    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("error_type", [SettingsEncryptionError])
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
    use_services(app, storage=SimpleNamespace(settings=repository, audit=audit))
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


class FakeAttempts:
    """``hit_rate_limit`` over a dict: one more hit per call, over once past ``limit``."""

    def __init__(self) -> None:
        self.hits: dict[tuple[str, bytes], int] = {}

    async def hit_rate_limit(
        self, *, bucket: str, key_hash: bytes, window_s: int, limit: int
    ) -> float:
        hits = self.hits[bucket, key_hash] = self.hits.get((bucket, key_hash), 0) + 1
        return 0.0 if hits <= limit else window_s - 0.5


@pytest.fixture(name="alert_test")
async def _alert_test(monkeypatch):
    """The route over the real registry, with a saved webhook and a receiver that answers."""
    registry = admin_settings.settings
    monkeypatch.setenv("ADMIN_TOKEN", "test-settings-admin")
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "settings-test-key-at-least-32-bytes")
    monkeypatch.setenv("AGENT_LOCAL_SESSION_SECRET", "test-local-session-secret-over-32-bytes")
    monkeypatch.setattr(registry, "_values", None)
    monkeypatch.setattr(registry, "_revision", -1)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda _host, port, *_, **__: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))
        ],
    )
    receiver = SimpleNamespace(status=200, received=[])

    def answer(request: httpx.Request) -> httpx.Response:
        # The shared administrator token's use is an alert of its own.
        if json.loads(request.content)["event"] == "test_alert":
            receiver.received.append(str(request.url))
        return httpx.Response(receiver.status, text=str(request.url))

    monkeypatch.setattr(
        "cloud_agent.outbound.clients.pinned_transport", lambda **_: httpx.MockTransport(answer)
    )
    repository, audit, attempts = FakeSettings(), FakeAudit(), FakeAttempts()
    repository.values = registry.encode_changes(
        {"alert_webhook_url": f"https://alerts.example/hooks/{SECRET}"}
    )
    app = FastAPI()
    use_services(
        app,
        storage=SimpleNamespace(settings=repository, audit=audit, local_accounts=attempts),
    )
    app.include_router(admin_settings.router)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", headers=ADMIN
    ) as client:
        yield SimpleNamespace(
            client=client,
            receiver=receiver,
            settings=repository,
            audit=audit.calls,
            attempts=attempts,
        )


@pytest.mark.parametrize(
    ("status", "delivered", "message"),
    [
        (200, True, "Delivered: the receiver answered 200 OK."),
        (404, False, "Not delivered: the receiver answered 404 Not Found."),
    ],
)
async def test_a_test_alert_goes_to_the_saved_address_and_is_recorded(
    alert_test, status, delivered, message
) -> None:
    alert_test.receiver.status = status

    response = await alert_test.client.post("/admin/agent/settings/test-alert")

    assert response.status_code == 200, response.text
    assert response.json() == {"delivered": delivered, "status": status, "message": message}
    assert response.headers["cache-control"] == "no-store"
    assert alert_test.receiver.received == [f"https://alerts.example/hooks/{SECRET}"]
    assert alert_test.audit == [
        {
            "action": "agent.settings.test_alert",
            "actor_id": "admin-token",
            "admin_ip": "127.0.0.1",
            "details": {"status": status, "message": message},
            "success": delivered,
        }
    ]
    assert SECRET not in response.text + repr(alert_test.audit)


async def test_a_test_alert_needs_an_administrator_and_a_saved_address(alert_test) -> None:
    refused = await alert_test.client.post(
        "/admin/agent/settings/test-alert", headers={"Authorization": "Bearer other"}
    )
    assert refused.status_code in {401, 403}

    alert_test.settings.values = {"alert_webhook_url": ""}
    missing = await alert_test.client.post("/admin/agent/settings/test-alert")

    assert missing.status_code == 409
    assert missing.json()["detail"]["error"]["type"] == "alert_webhook_missing"
    assert alert_test.receiver.received == alert_test.audit == []


async def test_test_alerts_are_limited_for_the_whole_deployment(alert_test) -> None:
    """Another saved address opens no new allowance."""
    for host in ("a", "b", "c", "d", "e"):
        alert_test.settings.revision += 1
        alert_test.settings.values = admin_settings.settings.encode_changes(
            {"alert_webhook_url": f"https://{host}.example/hooks/{SECRET}"}
        )
        sent = await alert_test.client.post("/admin/agent/settings/test-alert")
        assert sent.json()["delivered"] is True, sent.text

    refused = await alert_test.client.post("/admin/agent/settings/test-alert")

    assert refused.status_code == 429
    assert refused.headers["retry-after"] == "600"
    assert "at most 5 in each ten-minute period" in refused.json()["detail"]["error"]["message"]
    assert len(alert_test.receiver.received) == len(alert_test.audit) == 5


async def test_test_alerts_are_limited_for_the_day_too(alert_test) -> None:
    attempts = alert_test.attempts
    codes = []
    for _ in range(6):
        # The next ten minutes.
        attempts.hits = {key: n for key, n in attempts.hits.items() if key[0] != "test_alert_600"}
        for _ in range(6):
            sent = await alert_test.client.post("/admin/agent/settings/test-alert")
            codes.append(sent.status_code)

    # The sixth of each ten minutes is refused and does not count for the day.
    assert codes == [*([200] * 5), 429] * 6
    attempts.hits = {key: n for key, n in attempts.hits.items() if key[0] != "test_alert_600"}

    refused = await alert_test.client.post("/admin/agent/settings/test-alert")

    assert (refused.status_code, refused.headers["retry-after"]) == (429, "86400")
    assert len(alert_test.receiver.received) == 30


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
    use_services(app, storage=SimpleNamespace(settings=repository, audit=audit))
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
    assert error["message"].startswith("Invalid value for Webhook (alert_webhook_url). ")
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
    use_services(app, storage=SimpleNamespace(settings=repository, audit=audit))
    app.include_router(admin_settings.router)
    install_admin_no_store(app)
    moved = {"accounts.smtp_host": "smtp.elsewhere.example"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        refused = await client.put("/admin/agent/settings", headers=ADMIN, json={"settings": moved})
        assert refused.status_code == 422
        error = refused.json()["detail"]["error"]
        assert error["type"] == "invalid_setting"
        assert error["setting"] == "accounts.smtp_password"
        assert error["message"].startswith(
            "Enter SMTP password (accounts.smtp_password) again, or clear it, to change"
        )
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


@pytest.mark.parametrize("value", [None])
async def test_a_cleared_credential_is_no_longer_stored_or_answered(monkeypatch, value) -> None:
    settings = admin_settings.settings
    monkeypatch.setenv("ADMIN_TOKEN", "test-settings-admin")
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "settings-test-key-at-least-32-bytes")
    monkeypatch.setattr(settings, "_values", None)
    monkeypatch.setattr(settings, "_revision", -1)
    repository, audit = FakeSettings(), FakeAudit()
    repository.values = settings.encode_changes({"serper_api_key": "previous-" + SECRET})
    previous_ciphertext = repository.values["serper_api_key"]["ciphertext"]
    app = FastAPI()
    use_services(app, storage=SimpleNamespace(settings=repository, audit=audit))
    app.include_router(admin_settings.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.put(
            "/admin/agent/settings",
            headers=ADMIN,
            json={"settings": {"serper_api_key": value}},
        )
    assert response.status_code == 200
    assert set(repository.values) == {"serper_api_key"}
    assert settings.text_setting("serper_api_key") == (value or "")
    assert response.json()["values"]["serper_api_key"] is None
    assert response.json()["secret_configured"]["serper_api_key"] is bool(value)
    assert SECRET not in response.text
    assert previous_ciphertext not in response.text
