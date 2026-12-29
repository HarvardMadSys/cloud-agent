"""What this host advertises, and the proof it attaches to every claim.

Proved from this process's own facts, never from a sibling replica's heartbeat.
"""

from __future__ import annotations

import os
import pathlib
import secrets
from typing import TYPE_CHECKING, Any

from cloud_agent_host.container.sandbox import ContainerBackend, SandboxBackend
from cloud_agent_host.runtimes import get_runtime, registered_runtimes
from cloud_agent_host.runtimes.live import driver_for
from cloud_agent_host.service.host_runtime import default_slots
from cloud_agent_host.service.local_settings import host_setting
from cloud_agent_shared.model_connections import (
    MODEL_CONTEXT_CAPABILITY,
    MODEL_RELAY_CAPABILITY,
    MODEL_RELAY_URL_ENV,
)
from cloud_agent_shared.shared_protocol import (
    CLOSED_REPOSITORIES_CAPABILITY,
    FORK_HELPER_CAPABILITY,
    LOST_RUN_CLEANUP_CAPABILITY,
    SHARED_SANDBOX_CAPABILITY,
    SHARED_SANDBOX_HELPER_PINS,
    SHARED_SANDBOX_RUNTIME_PINS,
    WORKSPACE_COPY_CAPABILITY,
    mid_turn_input_capability,
    shared_deployment_capability,
)

if TYPE_CHECKING:
    from collections.abc import Mapping


def _shared_live_ready_file() -> str:
    """The deployment-readiness marker ``sandbox_host.sh`` writes.

    ``pending:<sha>`` while a rollout is still checking the host, the bare
    ``<sha>`` once it has passed.
    """
    return (os.environ.get("AGENT_SHARED_LIVE_READY_FILE") or "").strip()


def _steerable_runtime_capabilities() -> list[str]:
    """Mid-turn input capabilities of the registered runtimes."""
    return [
        mid_turn_input_capability(runtime_id)
        for runtime_id in registered_runtimes()
        if driver_for(get_runtime(runtime_id)).mid_turn
    ]


def _shared_live_host_capabilities(
    backend: SandboxBackend,
    stamp: dict[str, Any],
) -> list[str]:
    """The capabilities this replica may advertise; empty means not a shared-live host."""
    if not isinstance(backend, ContainerBackend):
        return []
    # The deployment check attests through this before any turn has been claimed.
    try:
        default_slots()
    except ValueError:
        return []
    if not (os.environ.get("AGENT_SANDBOX_MANAGER_URL") or "").strip():
        return []
    if not (os.environ.get("AGENT_SANDBOX_MANAGER_TOKEN") or "").strip():
        return []
    digest = stamp.get("sandbox_image_digest")
    if not isinstance(digest, str) or not digest.strip():
        return []
    versions = stamp.get("runtime_versions")
    if not isinstance(versions, dict) or any(
        versions.get(runtime_id) != version
        for runtime_id, version in SHARED_SANDBOX_RUNTIME_PINS.items()
    ):
        return []
    helpers = stamp.get("helper_versions")
    if not isinstance(helpers, dict) or any(
        helpers.get(helper_id) != version
        for helper_id, version in SHARED_SANDBOX_HELPER_PINS.items()
    ):
        return []
    steerable = _steerable_runtime_capabilities()
    capabilities = [
        # A live resident session is also what makes a turn's final message
        # readable for a goal report: the settle path that ends the turn is
        # the one that reports it whole, before anything bounds it.
        SHARED_SANDBOX_CAPABILITY,
        FORK_HELPER_CAPABILITY,
        WORKSPACE_COPY_CAPABILITY,
        CLOSED_REPOSITORIES_CAPABILITY,
        LOST_RUN_CLEANUP_CAPABILITY,
        # Named per runtime: the sandbox manager of this same deployment takes a
        # message into a running turn only through a driver that wires it.
        *steerable,
    ]
    deployment_sha = (os.environ.get("AGENT_DEPLOYMENT_SHA") or "").strip()
    ready_file = _shared_live_ready_file()
    if deployment_sha and ready_file:
        try:
            ready_sha = pathlib.Path(ready_file).read_text().strip()
        except OSError:
            ready_sha = ""
        if secrets.compare_digest(ready_sha, deployment_sha):
            capabilities.append(shared_deployment_capability(deployment_sha))
    return capabilities


def _environment_host_capabilities(backend: SandboxBackend, stamp: dict[str, Any]) -> list[str]:
    """What this host advertises, at enrollment, on every heartbeat and in every claim."""
    capabilities = _shared_live_host_capabilities(backend, stamp)
    if capabilities:
        capabilities.append(MODEL_CONTEXT_CAPABILITY)
    # Only a host whose sandboxes reach the model relay runs a relayed connection.
    if capabilities and (os.environ.get(MODEL_RELAY_URL_ENV) or "").strip():
        capabilities.append(MODEL_RELAY_CAPABILITY)
    return capabilities


def _shared_live_deployment_ready(
    backend: SandboxBackend,
    stamp: dict[str, Any],
) -> bool:
    """Whether this replica may claim: a pending one waits until its host checks pass."""
    deployment_sha = (os.environ.get("AGENT_DEPLOYMENT_SHA") or "").strip()
    if not deployment_sha:
        return False
    return shared_deployment_capability(deployment_sha) in _shared_live_host_capabilities(
        backend, stamp
    )


def claim_attestation(
    backend: SandboxBackend,
    *,
    sandbox_archive_settings_applied_revision: int | None = None,
    host_settings: Mapping[str, float] | None = None,
    storage_low: bool = False,
) -> dict[str, Any]:
    """Build the exact-replica proof required for every claim.

    ``host_settings`` are what a turn claimed now would be handed. With ``storage_low``, which
    also stands for low memory, the claim asks only for turns of sandboxes this host already holds.
    """
    stamp = backend.version_stamp()
    stamp["runner_capabilities"] = _environment_host_capabilities(backend, stamp)
    # So the control plane can warn about a new untrusted group with no quota.
    # Zero, or a value the turn would refuse, is none.
    try:
        stamp["sandbox_disk_limit_mib"] = int(host_setting("sandbox_disk_mib", host_settings))
    except ValueError:
        stamp["sandbox_disk_limit_mib"] = 0
    stamp["storage_low"] = storage_low
    if sandbox_archive_settings_applied_revision is not None:
        stamp["sandbox_archive_settings_applied_revision"] = (
            sandbox_archive_settings_applied_revision
        )
    return stamp
