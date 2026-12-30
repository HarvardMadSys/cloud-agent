"""Autoscaling only ever runs with a verified one SSH key, whichever changes first."""

from __future__ import annotations

from typing import Any

import pytest
from tests.support.configuration import CLOUDLAB_POOL, save_pool, save_settings

from cloud_agent.domain.configuration import SettingsRefused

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


_POOL = {
    **CLOUDLAB_POOL,
    "connection_id": "lab-account",
    "deployment_profiles": "one-key-route",
}


async def _sign_in_with(store: Any, key: str) -> None:
    await save_settings(store, "compute", {"ssh_connection_id": key})


async def _refused(save: Any) -> list[tuple[str, str]]:
    with pytest.raises(SettingsRefused) as refused:
        await save
    return [(one.key, one.message) for one in refused.value.refusals]


async def test_a_policy_is_saved_only_with_a_verified_one_key(host_pool_db, host_pool_store):
    """The policy save reads the one key in its own transaction, not the caller's view."""
    store, repo = host_pool_store, host_pool_store.compute_resources
    await _save(repo, "lab-account", "cloudlab", "verified")
    await _save(repo, "fresh-key", "existing_ssh", "unverified")

    why = "Auto-scaling signs in with it."
    assert await _refused(save_pool(store, _POOL)) == [
        ("ssh_connection_id", f"Choose the SSH key of new servers. {why}")
    ]
    await _sign_in_with(store, "fresh-key")
    assert await _refused(save_pool(store, _POOL)) == [
        ("ssh_connection_id", f"Check this SSH key first. {why}")
    ]

    await _save(repo, "checked-key", "existing_ssh", "verified")
    await _sign_in_with(store, "checked-key")
    saved = await save_pool(store, _POOL)
    assert saved["policy"]["enabled"] is True


async def test_an_unverified_key_is_not_named_while_autoscaling_is_on(
    host_pool_db, host_pool_store
):
    """Its next acquisition would refuse it, and the named key cannot be checked until paused."""
    store, repo = host_pool_store, host_pool_store.compute_resources
    await _save(repo, "lab-account", "cloudlab", "verified")
    await _save(repo, "checked-key", "existing_ssh", "verified")
    await _save(repo, "fresh-key", "existing_ssh", "unverified")
    await _sign_in_with(store, "checked-key")
    await save_pool(store, _POOL)

    message = "Check this SSH key first: auto-scaling is on and signs in with it."
    assert await _refused(_sign_in_with(store, "fresh-key")) == [("ssh_connection_id", message)]
    assert await repo.sign_in_key() == "checked-key"

    # Paused, the pool queues nothing, so any saved key may be named.
    await save_pool(store, {"enabled": False})
    await _sign_in_with(store, "fresh-key")
    assert await repo.sign_in_key() == "fresh-key"
