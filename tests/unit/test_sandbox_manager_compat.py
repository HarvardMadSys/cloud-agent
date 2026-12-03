"""Existing configurations and native host addresses survive the service rename."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from cloud_agent import settings
from cloud_agent.schemas import HostRegisterRequest
from cloud_agent.source_control.source_control import SourceControlCipher
from cloud_agent_host.container.chat_sandbox_markers import INITIAL_ARCHIVE_MARKER_ROOT


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch):
    settings.reset_settings()
    for name in ("AGENT_SANDBOX_MANAGER_TOKEN", "AGENT_SANDBOX_MANAGER_URL_ALLOWED_HOSTS"):
        monkeypatch.delenv(name, raising=False)
    yield
    settings.reset_settings()


def test_existing_encrypted_credential_keeps_its_storage_key_and_encryption_domain(monkeypatch):
    root_key = "sandbox-manager-test-root-key-at-least-32-bytes"
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", root_key)
    cipher = SourceControlCipher(
        root_key, domain=b"cloud-agent/admin-settings/v1/workspace_broker_token"
    )
    stored = {
        "workspace_broker_token": {"ciphertext": cipher.encrypt("old-manager-credential")},
        "broker_url_allowed_hosts": "node.example",
    }
    settings.apply_settings(1, stored)
    assert settings.text_setting("sandbox_manager_token") == "old-manager-credential"
    assert settings.text_setting("sandbox_manager_url_allowed_hosts") == "node.example"
    view = settings.settings_response(1, stored)
    assert view["values"]["sandbox_manager_token"] is None
    assert view["secret_configured"]["sandbox_manager_token"] is True
    assert "workspace_broker_token" not in view["values"]
    changed = settings.encode_changes({"sandbox_manager_token": "new-manager-credential"})
    assert set(changed) == {"workspace_broker_token"}
    assert (
        cipher.decrypt(changed["workspace_broker_token"]["ciphertext"]) == "new-manager-credential"
    )
    assert settings.encode_changes({"sandbox_manager_token": None}) == {
        "workspace_broker_token": ""
    }


def test_previous_settings_clients_can_update_the_same_secret(monkeypatch):
    monkeypatch.setenv(
        "AGENT_SETTINGS_ENCRYPTION_KEY", "test-root-key-longer-than-thirty-two-bytes"
    )
    changed = settings.encode_changes({"workspace_broker_token": "legacy-client-update"})
    settings.apply_settings(1, changed)
    assert settings.text_setting("sandbox_manager_token") == "legacy-client-update"
    with pytest.raises(ValueError, match="only once"):
        settings.encode_changes({"sandbox_manager_token": "new", "workspace_broker_token": "old"})


def test_host_enrollment_takes_the_address_as_sandbox_manager_url():
    request = HostRegisterRequest.model_validate(
        {
            "enroll_token": "test-token",
            "name": "node-a",
            "slots_total": 2,
            "sandbox_manager_url": "https://node.example:8092",
        }
    )
    assert request.sandbox_manager_url == "https://node.example:8092"


def test_host_enrollment_no_longer_takes_the_address_as_broker_url():
    """Every host sends ``sandbox_manager_url``; the old name alone is a missing address."""
    with pytest.raises(ValidationError, match="sandbox_manager_url"):
        HostRegisterRequest.model_validate(
            {
                "enroll_token": "test-token",
                "name": "node-a",
                "slots_total": 2,
                "broker_url": "https://node.example:8092",
            }
        )


def test_existing_containers_keep_their_durable_archive_fences():
    assert INITIAL_ARCHIVE_MARKER_ROOT == "/var/lib/freeinference-broker"
