"""The settings editor's response, and settings-root compatibility."""

from __future__ import annotations

import json

import pytest

from cloud_agent import settings
from cloud_agent.settings import SettingsEncryptionError

ROOT = "sentinel-dedicated-root-key-of-32-bytes"
FALLBACK = "sentinel-fallback-session-key-of-32-bytes"
OTHER_ROOT = "sentinel-different-root-key-of-32-bytes"
TOKEN = "sentinel-admin-token-of-at-least-32-bytes"
INLINE_KEY = "sentinel-inline-github-private-key"
MOUNT_PATH = "/sensitive/mounted/github-app.pem"
PGADMIN_URL = "not a url :: sentinel"

_DEPLOYMENT_ENVS = (
    "AGENT_SETTINGS_ENCRYPTION_KEY",
    "AGENT_SESSION_SECRET",
    "ADMIN_TOKEN",
    "AGENT_GITHUB_APP_PRIVATE_KEY_PATH",
    "AGENT_PGADMIN_BOOTSTRAP_URL",
    "AGENT_PGADMIN_BOOTSTRAP_PUBLIC_URL",
    "AGENT_PGADMIN_BOOTSTRAP_DIR",
)


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch: pytest.MonkeyPatch):
    settings.reset_settings()
    for name in _DEPLOYMENT_ENVS:
        monkeypatch.delenv(name, raising=False)
    yield
    settings.reset_settings()


def test_a_saved_inline_github_key_is_reported_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", ROOT)
    encoded = settings.encode_changes({"github_app_private_key": INLINE_KEY})
    response = settings.settings_response(1, encoded)
    assert response["secret_configured"]["github_app_private_key"] is True


def test_deployment_values_never_reach_the_settings_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", ROOT)
    monkeypatch.setenv("ADMIN_TOKEN", TOKEN)
    monkeypatch.setenv("AGENT_GITHUB_APP_PRIVATE_KEY_PATH", MOUNT_PATH)
    monkeypatch.setenv("AGENT_PGADMIN_BOOTSTRAP_URL", PGADMIN_URL)
    monkeypatch.setenv("AGENT_PGADMIN_BOOTSTRAP_DIR", "/sensitive/pgadmin/volume")

    serialized = json.dumps(settings.settings_response(1, {}))
    for sentinel in (ROOT, TOKEN, MOUNT_PATH, PGADMIN_URL, "/sensitive/pgadmin"):
        assert sentinel not in serialized


def test_only_the_root_key_decrypts_and_the_retired_name_is_not_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The key is the value: moving it to the root key's name reads every setting."""
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", FALLBACK)
    encoded = settings.encode_changes({"github_app_private_key": INLINE_KEY})
    settings.validate_settings_update({}, encoded)
    response = settings.settings_response(1, encoded)
    assert response["secret_configured"]["github_app_private_key"] is True

    monkeypatch.delenv("AGENT_SETTINGS_ENCRYPTION_KEY")
    monkeypatch.setenv("AGENT_SESSION_SECRET", FALLBACK)
    with pytest.raises(SettingsEncryptionError):
        settings.validate_settings_update({}, encoded)

    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", OTHER_ROOT)
    with pytest.raises(SettingsEncryptionError):
        settings.validate_settings_update({}, encoded)
    with pytest.raises(SettingsEncryptionError):
        settings.settings_response(1, encoded)


def test_the_settings_response_keeps_the_settings_update_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", ROOT)
    encoded = settings.encode_changes(
        {"source_control_encryption_key": "sentinel-user-credential-key-of-32-bytes"}
    )
    settings.validate_settings_update({}, encoded)
    response = settings.settings_response(3, encoded)
    assert response["revision"] == 3
    assert set(response) == {
        "revision",
        "definitions",
        "values",
        "secret_configured",
        "setup",
    }
    assert all(
        value is None
        for key, value in response["values"].items()
        if response["secret_configured"].get(key)
    )
