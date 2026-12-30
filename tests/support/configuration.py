"""A save of the configuration, for the storage tests that need a setting saved."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

from tests.support.audit import BY_ADMIN

from cloud_agent.application.compute.autoscaling_save import save_with_pool
from cloud_agent.application.compute.compute_resources import ComputeCommands
from cloud_agent.application.configuration import checked_edits
from cloud_agent.domain.configuration import Edit
from cloud_agent.ports.external.host_bootstrap import DeploymentProfile
from cloud_agent.providers.compute.compute_registry import ComputeProviderRegistry, build_registry
from cloud_agent.providers.compute.compute_secrets import ComputeSecretStore

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any

    from cloud_agent.domain.configuration import DocumentName
    from cloud_agent.storage.assembly import Storage

#: What a pool of CloudLab servers needs besides its account, SSH key and server setups.
CLOUDLAB_POOL = {
    "enabled": True,
    "max_hosts": 1,
    "cloudlab.project": "research",
    "cloudlab.profile_project": "research",
    "cloudlab.profile_name": "cloud-agent-node",
    "cloudlab.ssh_username": "ubuntu",
}

_SETUP = {
    "source_bundle": "/test/source.tar",
    "source_sha256": "a" * 64,
    "deployment_sha": "b" * 40,
    "environment_ref": "stored-profile:test:environment",
}


async def save_settings(
    store: Storage,
    document: DocumentName,
    changes: Mapping[str, Any],
    *,
    reviewed: int | None = None,
    target: str | None = None,
) -> int:
    """Save ``changes`` as the Settings pages do, and return the document's revision after it."""
    edit = Edit(document, changes, target, reviewed)
    checked, refused = checked_edits([edit])
    [saved] = await store.configuration.save(checked, refused=refused, **BY_ADMIN)
    return saved.revision


async def save_pool(
    store: Storage,
    changes: Mapping[str, Any],
    *,
    setups: Mapping[str, Mapping[str, Any]] | None = None,
    commands: ComputeCommands | None = None,
) -> dict[str, Any]:
    """Save ``changes`` of auto-scaling as the Settings pages do; the pool after it.

    ``setups`` are the server setups that are ready, each with what it has of its own. Without them,
    every one the pool has or gets is ready. The real providers check the policy, or those of
    ``commands``; none is asked for anything.
    """
    compute = store.compute_resources
    if commands is None:
        commands = await _commands(store, changes, setups)
    defaults = await compute.compute_defaults_revision()
    edit = Edit("autoscaling", changes, defaults_revision=defaults)
    checked, refused = checked_edits([edit])
    await save_with_pool(store, commands, checked, refused, **BY_ADMIN)
    return await compute.get_cloudlab_autoscaling()


async def _commands(
    store: Storage, changes: Mapping[str, Any], setups: Mapping[str, Mapping[str, Any]] | None
) -> ComputeCommands:
    compute = store.compute_resources
    if setups is None:
        saved = (await compute.get_cloudlab_autoscaling())["policy"]
        named = str(changes.get("deployment_profiles") or "").replace(",", " ").split()
        setups = {name: {} for name in [*named, *saved["deployment_profiles"]]}
    secrets = ComputeSecretStore(compute, key="x" * 32)
    registry = build_registry(resolver=secrets, transport=SimpleNamespace())
    # Without the address of CloudLab's API there would be no such provider.
    offered = [replace(one, available=lambda: True) for one in registry._entries.values()]
    commands = ComputeCommands(
        store=store, registry=ComputeProviderRegistry(offered), secrets=secrets
    )
    commands.deployment_profiles = AsyncMock(
        return_value={
            name: DeploymentProfile.model_validate({"id": name, "label": name, **_SETUP, **own})
            for name, own in setups.items()
        }
    )
    return commands
