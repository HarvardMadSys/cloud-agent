"""Host-wide discovery of containers that depend on the packet boundary."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_models import (
    CHAT_PROBE_LABEL,
    ENVIRONMENT_TEST_LABEL,
    EPHEMERAL_SIGN_IN_LABEL,
    ChatSandboxInspection,
    ChatSandboxSpec,
)
from cloud_agent_host.container.docker_engine import DockerTimedOut
from cloud_agent_host.container.exact_container import INSPECT_TIMEOUT_S, exact_stop_unidentified
from cloud_agent_host.supervisor.idle_host_rules import running_deployment_container_ids
from cloud_agent_shared.errors import SandboxError

if TYPE_CHECKING:
    from collections.abc import Iterable

    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager

logger = logging.getLogger("cloud_agent_host.shared_session_supervisor")

#: How long a container identified before may keep the pass, and so the rules' check, waiting.
IDENTIFIED_INSPECT_S = 5.0
#: How long one may go unread before it is stopped after all: longer than the longest copy the host
#: settings allow, an import of 64 GiB at ``ARCHIVE_TIMEOUT_PER_GIB_S``.
UNREAD_STOP_S = 3 * 3600.0


@dataclass(frozen=True)
class GuardedWorkload:
    """One exact running container whose bridge relies on the host rules."""

    spec: ChatSandboxSpec
    inspection: ChatSandboxInspection
    environment_run: bool
    #: Since when (monotonic) Docker lists it as running but does not inspect it in time.
    #: ``inspection`` is then the last one of this exact id, whose labels and mounts never change.
    unread_since: float | None = None


@dataclass(frozen=True)
class GuardedInventory:
    """One host-wide discovery result, retaining uncertainty and failed stops."""

    workloads: tuple[GuardedWorkload, ...] = ()
    unresolved_container_ids: tuple[str, ...] = ()
    complete: bool = True


@dataclass(frozen=True)
class KnownGuardedGroup:
    """One exact identity as the supervisor knows it."""

    spec: ChatSandboxSpec
    inspection: ChatSandboxInspection
    #: A start or a stop is in progress, so Docker may run it whatever it last said.
    transitioning: bool


def sandbox_spec_from_inspection(inspection: ChatSandboxInspection) -> ChatSandboxSpec:
    """Rebuild immutable sandbox identity from Docker-owned labels."""
    try:
        return ChatSandboxSpec.from_labels(inspection.labels)
    except (KeyError, TypeError, ValueError) as exc:
        raise SandboxError(
            f"shared container {inspection.name!r} has incomplete identity labels"
        ) from exc


def _workload(inspection: ChatSandboxInspection) -> GuardedWorkload:
    return GuardedWorkload(
        spec=sandbox_spec_from_inspection(inspection),
        inspection=inspection,
        environment_run=bool(
            inspection.labels.get(ENVIRONMENT_TEST_LABEL)
            or inspection.labels.get(EPHEMERAL_SIGN_IN_LABEL)
        ),
    )


def _identified_before(
    manager: ChatSandboxManager, container_id: str, previous: GuardedInventory
) -> GuardedWorkload | None:
    """What the last pass, or else a start, verified under this exact id.

    Nothing for a start that has not passed its network check, nor for a container the last pass
    tried to stop and could not.
    """
    if (
        manager.exact.guest_unproven(container_id)
        or container_id in previous.unresolved_container_ids
    ):
        return None
    for workload in previous.workloads:
        if workload.inspection.container_id == container_id:
            return workload
    proven = manager.exact.proven.container(container_id)
    return None if proven is None else _workload(proven)


def _running_workload(
    manager: ChatSandboxManager, container_id: str, previous: GuardedInventory
) -> GuardedWorkload | None:
    """Identify one listed container; ``None`` if it needs no rules. Raises if it cannot."""
    before = _identified_before(manager, container_id, previous)
    try:
        inspection = manager.inspect(
            container_id, timeout=INSPECT_TIMEOUT_S if before is None else IDENTIFIED_INSPECT_S
        )
    except DockerTimedOut:
        if before is None:
            raise
        now = time.monotonic()
        since = now if before.unread_since is None else before.unread_since
        if now - since >= UNREAD_STOP_S:
            raise
        return replace(before, unread_since=since)
    if inspection is None or not inspection.running or inspection.labels.get(CHAT_PROBE_LABEL):
        return None
    return _workload(inspection)


def running_guarded_workloads(
    manager: ChatSandboxManager, previous: GuardedInventory = GuardedInventory()
) -> GuardedInventory:
    """Discover the running workloads, keeping a listing or identity that failed in the result.

    Docker locks a container while it copies files into or out of it, and an inspection waits for
    that. So a timeout alone does not stop a container identified before under the same id: it
    stays in the result, and the host rules are still checked for it. Any other container that
    cannot be identified is stopped.
    """
    container_ids = running_deployment_container_ids(manager)
    if container_ids is None:
        return GuardedInventory(complete=False)
    workloads: list[GuardedWorkload] = []
    unresolved: list[str] = []
    for container_id in container_ids:
        try:
            workload = _running_workload(manager, container_id, previous)
        except Exception as exc:
            logger.error(
                "sandbox could not be identified and is being stopped",
                extra={
                    "event": "sandbox_network_unidentified_stop",
                    "container_id": container_id[:12],
                    "error_type": type(exc).__name__,
                    "detail": str(exc)[:300],
                },
            )
            if not exact_stop_unidentified(manager.exact, container_id):
                unresolved.append(container_id)
            continue
        if workload is not None:
            workloads.append(workload)
    return GuardedInventory(
        workloads=tuple(workloads),
        unresolved_container_ids=tuple(unresolved),
    )


def workloads_with_known(
    inventory: GuardedInventory,
    groups: Iterable[KnownGuardedGroup],
) -> list[GuardedWorkload]:
    """Add the exact identities the supervisor knows to be running or changing state."""
    workloads = list(inventory.workloads)
    seen = {workload.inspection.container_id for workload in workloads}
    for group in groups:
        inspection = group.inspection
        if not (inspection.running or group.transitioning):
            continue
        if inspection.container_id in seen:
            continue
        workloads.append(GuardedWorkload(group.spec, inspection, False))
        seen.add(inspection.container_id)
    return workloads


def merge_guarded_inventories(
    previous: GuardedInventory,
    latest: GuardedInventory,
) -> GuardedInventory:
    """Retain exact earlier identities while adding a post-failure snapshot."""
    workloads = list(previous.workloads)
    seen = {workload.inspection.container_id for workload in workloads}
    for workload in latest.workloads:
        if workload.inspection.container_id not in seen:
            workloads.append(workload)
            seen.add(workload.inspection.container_id)
    unresolved = latest.unresolved_container_ids
    if not latest.complete:
        unresolved = tuple(
            dict.fromkeys((*previous.unresolved_container_ids, *latest.unresolved_container_ids))
        )
    return GuardedInventory(tuple(workloads), unresolved, latest.complete)


def host_rule_failure(
    manager: ChatSandboxManager,
    workloads: Iterable[GuardedWorkload],
) -> str | None:
    """Read the host boundary back, twice at most, and return the final failure."""
    specs = [workload.spec for workload in workloads]
    for _attempt in range(2):
        try:
            manager.network.verify_host_rules(specs)
            return None
        except Exception as exc:
            detail = str(exc)[:300]
    return detail


def retry_unresolved_stops(manager: ChatSandboxManager, inventory: GuardedInventory) -> None:
    """Retry every unidentified ID after the host boundary cannot be proven."""
    for container_id in inventory.unresolved_container_ids:
        exact_stop_unidentified(manager.exact, container_id)


def stop_unread(manager: ChatSandboxManager, inventory: GuardedInventory) -> None:
    """Stop every workload Docker did not inspect in time, by id: its own stop would inspect it."""
    for workload in inventory.workloads:
        if workload.unread_since is not None:
            exact_stop_unidentified(manager.exact, workload.inspection.container_id)


def exact_stop_unguarded(
    manager: ChatSandboxManager,
    workload: GuardedWorkload,
    *,
    release_networks: bool,
) -> bool:
    """Stop one discovered exact id, falling back when structured inspection fails."""
    try:
        manager.stop(
            workload.spec,
            expected_container_id=workload.inspection.container_id,
            release_networks=release_networks,
        )
    except Exception:
        logger.exception(
            "unguarded sandbox could not be exact-stopped",
            extra={
                "event": "sandbox_network_exact_stop_failed",
                "sandbox_id": workload.spec.sandbox_id,
                "generation": workload.spec.generation,
                "container_id": workload.inspection.container_id[:12],
                "environment_run": workload.environment_run,
            },
        )
        return exact_stop_unidentified(manager.exact, workload.inspection.container_id)
    return True
