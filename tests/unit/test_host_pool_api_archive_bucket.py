"""The archive bucket a heartbeat sends a host."""

from __future__ import annotations

import pytest

# Imported pytest fixtures are intentionally named by test parameters.
# ruff: noqa: F811
from tests.unit.test_host_pool_api import (  # noqa: F401 - the shared pytest fixture
    _enabled_archive,
    _enroll,
    client,
)


@pytest.mark.parametrize("enabled", [True, False])
async def test_a_host_is_sent_the_saved_bucket(client, enabled):
    """Every host archives to the bucket the policy names, whether or not archives are on."""
    async_client, store = client
    credential = await _enroll(async_client, store)
    _enabled_archive(store, s3_uri="s3://example-archives/cloud-agent/sandbox")
    store.archive_settings.update(enabled=enabled)

    response = await async_client.post(
        "/v1/agent/host/heartbeat",
        json={"capabilities": ["sandbox-checkpoints-v1"]},
        headers={"Authorization": f"Bearer {credential}"},
    )

    assert response.status_code == 200
    delivered = response.json()["sandbox_archive_settings"]
    assert delivered["enabled"] is enabled
    assert delivered["s3_uri"] == "s3://example-archives/cloud-agent/sandbox"
    assert delivered["revision"] == 5
