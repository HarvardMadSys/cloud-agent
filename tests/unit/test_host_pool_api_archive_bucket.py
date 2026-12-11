"""The archive policy a heartbeat sends a host: its bucket, and never its access key."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

# Imported pytest fixtures are intentionally named by test parameters.
# ruff: noqa: F811
from tests.unit.test_host_pool_api import (  # noqa: F401 - the shared pytest fixture
    _enabled_archive,
    _enroll,
    client,
)

from cloud_agent.sandbox_archive.sandbox_archive_credentials import archive_settings_payload
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy


@pytest.mark.parametrize("enabled", [True, False])
async def test_a_host_is_sent_the_saved_bucket(client, enabled):
    """Every host archives to the bucket the policy names, whether or not archives are on."""
    async_client, store = client
    credential = await _enroll(async_client, store)
    _enabled_archive(store, s3_uri="s3://example-archives/cloud-agent/sandbox")
    store.archive_settings.update(enabled=enabled)

    response = await async_client.post(
        "/v1/agent/host/heartbeat",
        json={},
        headers={"Authorization": f"Bearer {credential}"},
    )

    assert response.status_code == 200
    delivered = response.json()["sandbox_archive_settings"]
    assert delivered["enabled"] is enabled
    assert delivered["s3_uri"] == "s3://example-archives/cloud-agent/sandbox"
    assert delivered["revision"] == 5


async def test_a_heartbeat_carries_the_archive_policy_and_never_its_access_key(client):
    """A saved key stays in the control plane, which signs each host's archive requests."""
    async_client, store = client
    credential = await _enroll(async_client, store)
    key_id, secret = "AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
    stored = SandboxArchivePolicy.from_mapping(
        {
            "enabled": True,
            "region": "us-east-1",
            "aws_access_key_id": key_id,
            "aws_secret_access_key": secret,
            "revision": 6,
        }
    )
    # The store's read model, as the database store answers it: with the key.
    store.archive_settings = archive_settings_payload(stored, datetime.now(UTC))

    response = await async_client.post(
        "/v1/agent/host/heartbeat",
        json={},
        headers={"Authorization": f"Bearer {credential}"},
    )

    assert response.status_code == 200
    assert key_id not in response.text
    assert secret not in response.text
    delivered = response.json()["sandbox_archive_settings"]
    key_fields = {"aws_access_key_id", "aws_secret_access_key", "aws_secret_access_key_configured"}
    assert not key_fields & delivered.keys()
    # The flag spares the policy the KMS key and bucket owner, so the host
    # reads it whole: the stored policy, less its key.
    assert delivered["access_key_auth"] is True
    received = SandboxArchivePolicy.from_mapping(delivered)
    assert received == stored
    assert (received.aws_access_key_id, received.aws_secret_access_key) == ("", "")
