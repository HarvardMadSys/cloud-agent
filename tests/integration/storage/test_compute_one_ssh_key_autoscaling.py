"""Autoscaling only ever runs with a verified one SSH key, whichever changes first."""

from __future__ import annotations

from typing import Any

import pytest
from tests.support.audit import BY_ADMIN

from cloud_agent.ports.errors import ConflictCode, StorageConflict

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _save(repo: Any, connection_id: str, provider_id: str, status: str) -> None:
    await repo.save_connection(
        connection_id=connection_id,
        name=connection_id,
        provider_id=provider_id,
        configuration={},
        secret_ciphertext=f"ciphertext-{connection_id}",
        masked_summary="configured",
        status=status,
    )


def _policy(enabled: bool) -> dict[str, Any]:
    return {
        "enabled": enabled,
        "min_hosts": 0,
        "max_hosts": 1,
        "connection_id": "lab-account",
        "configuration": {
            "project": "research",
            "profile_name": "cloud-agent-node",
            "profile_project": "research",
            "duration": 4,
            "ssh_username": "ubuntu",
        },
        "deployment_profiles": ["one-key-route"],
        "sandbox_storage_path": None,
        "renewal_policy": {},
        "scale_up_sustain_seconds": 120,
        "scale_down_idle_seconds": 3600,
        "cooldown_seconds": 600,
        "scale_down_enabled": False,
    }


async def _update(repo: Any, revision: int, *, enabled: bool) -> dict[str, Any]:
    return await repo.update_cloudlab_autoscaling(
        expected_revision=revision,
        policy=_policy(enabled),
        profile_snapshots={"one-key-route": {"id": "one-key-route"}},
        **BY_ADMIN,
    )


async def test_a_policy_is_saved_only_with_a_verified_one_key(host_pool_db, host_pool_store):
    """The policy save reads the one key in its own transaction, not the caller's view."""
    repo = host_pool_store.compute_resources
    await _save(repo, "lab-account", "cloudlab", "verified")
    await _save(repo, "fresh-key", "existing_ssh", "unverified")

    with pytest.raises(StorageConflict) as missing:
        await _update(repo, 0, enabled=True)
    assert missing.value.code is ConflictCode.AUTOSCALING_CONNECTION_UNVERIFIED

    await repo.set_sign_in_key("fresh-key", **BY_ADMIN)
    with pytest.raises(StorageConflict) as unverified:
        await _update(repo, 0, enabled=True)
    assert unverified.value.code is ConflictCode.AUTOSCALING_CONNECTION_UNVERIFIED

    await _save(repo, "checked-key", "existing_ssh", "verified")
    await repo.set_sign_in_key("checked-key", **BY_ADMIN)
    saved = await _update(repo, 0, enabled=True)
    assert saved["policy"]["enabled"] is True


async def test_an_unverified_key_is_not_named_while_autoscaling_is_on(
    host_pool_db, host_pool_store
):
    """Its next acquisition would refuse it, and the named key cannot be checked until paused."""
    repo = host_pool_store.compute_resources
    await _save(repo, "lab-account", "cloudlab", "verified")
    await _save(repo, "checked-key", "existing_ssh", "verified")
    await _save(repo, "fresh-key", "existing_ssh", "unverified")
    await repo.set_sign_in_key("checked-key", **BY_ADMIN)
    await _update(repo, 0, enabled=True)

    with pytest.raises(StorageConflict) as refused:
        await repo.set_sign_in_key("fresh-key", **BY_ADMIN)
    assert refused.value.code is ConflictCode.AUTOSCALING_CONNECTION_UNVERIFIED
    assert await repo.sign_in_key() == "checked-key"

    # Paused, the pool queues nothing, so any saved key may be named.
    await _update(repo, 1, enabled=False)
    assert await repo.set_sign_in_key("fresh-key", **BY_ADMIN) == "fresh-key"
    assert await repo.sign_in_key() == "fresh-key"
