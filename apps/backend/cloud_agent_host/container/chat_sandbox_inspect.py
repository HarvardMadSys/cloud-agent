"""Docker reads for retained chat sandboxes and their group networks.

One ``docker inspect`` process answers for many references, at a small fraction of a process each.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from cloud_agent_host.container.chat_sandbox_models import ChatSandboxInspection, ChatSandboxStatus
from cloud_agent_host.container.sandbox import SandboxError

if TYPE_CHECKING:
    import builtins
    import subprocess
    from collections.abc import Callable, Sequence

    Run = Callable[..., subprocess.CompletedProcess[str]]

#: References per Docker process, which bounds its argv and its output.
INSPECT_BATCH = 100

#: How Docker says it found no object for one reference.
_NOT_FOUND = ("no such container", "no such object", "no such network", "not found")


def inspect_many(
    run: Run, docker_binary: str, refs: Sequence[str]
) -> builtins.list[dict[str, Any]]:
    """Inspect each container in ``refs``; return what Docker found.

    One that went away is only absent; any other failure raises.
    """
    found: builtins.list[dict[str, Any]] = []
    for batch in _batches(refs):
        found.extend(_inspect_batch(run, docker_binary, "container", batch))
    return found


def inspect_each(
    run: Run, docker_binary: str, refs: Sequence[str]
) -> tuple[builtins.list[dict[str, Any]], dict[str, SandboxError]]:
    """Inspect each network in ``refs``; one that Docker cannot read costs only itself.

    Docker fails a whole batch for one such object, so a failed batch is inspected again one
    reference at a time. Returns what Docker found, and each failed reference's error.
    """
    found: builtins.list[dict[str, Any]] = []
    failed: dict[str, SandboxError] = {}
    batches = _batches(refs)
    while batches:
        batch = batches.pop(0)
        try:
            found.extend(_inspect_batch(run, docker_binary, "network", batch))
        except SandboxError as exc:
            if len(batch) == 1:
                failed[batch[0]] = exc
            else:
                batches[:0] = [[ref] for ref in batch]
    return found, failed


def _batches(refs: Sequence[str]) -> builtins.list[builtins.list[str]]:
    """``refs`` without repeats, in groups of at most :data:`INSPECT_BATCH`."""
    unique = list(dict.fromkeys(refs))
    return [unique[first : first + INSPECT_BATCH] for first in range(0, len(unique), INSPECT_BATCH)]


def _inspect_batch(
    run: Run, docker_binary: str, kind: str, batch: Sequence[str]
) -> builtins.list[dict[str, Any]]:
    result = run([docker_binary, kind, "inspect", *batch], timeout=30)
    errors = [line.lower() for line in result.stderr.splitlines() if line.strip()]
    only_missing = errors and all(
        any(marker in line for marker in _NOT_FOUND) and any(ref.lower() in line for ref in batch)
        for line in errors
    )
    if result.returncode != 0 and not only_missing:
        raise SandboxError(f"Docker {kind} inspect failed: " + result.stderr.strip()[:300])
    try:
        payload = json.loads(result.stdout or "[]")
    except json.JSONDecodeError as exc:
        raise SandboxError(f"Docker returned an invalid {kind} inspection") from exc
    if not isinstance(payload, list) or not all(isinstance(raw, dict) for raw in payload):
        raise SandboxError(f"Docker returned an invalid {kind} inspection")
    return payload


def containers_by_ref(
    run: Run, docker_binary: str, container_ids: Sequence[str]
) -> dict[str, dict[str, Any]]:
    """Inspect many containers in one call, keyed by the id asked for; a missing one is absent.

    Docker exits non-zero when any id is missing while still answering for the rest, which is normal
    here: Compose can replace an endpoint in between.
    """
    wanted = list(dict.fromkeys(str(container_id) for container_id in container_ids))
    if not wanted:
        return {}
    result = run([docker_binary, "container", "inspect", *wanted], timeout=30)
    try:
        payload = json.loads(result.stdout or "[]")
    except json.JSONDecodeError:
        return {}
    if not isinstance(payload, list):
        return {}

    found: dict[str, dict[str, Any]] = {}
    for raw in payload:
        if not isinstance(raw, dict):
            continue
        identifier = str(raw.get("Id") or "")
        name = str(raw.get("Name") or "").removeprefix("/")
        for container_id in wanted:
            if container_id in found:
                continue
            # A caller may hold a full id, a short id, or a name.
            if container_id in (identifier, name) or identifier.startswith(container_id):
                found[container_id] = raw
                break
    return found


def container_status(state: dict[str, Any]) -> ChatSandboxStatus:
    """Read Docker's container state as a lifecycle status."""
    if bool(state.get("Paused")):
        return ChatSandboxStatus.PAUSED
    raw = str(state.get("Status") or "").lower()
    if raw == "exited":
        return ChatSandboxStatus.STOPPED
    try:
        return ChatSandboxStatus(raw)
    except ValueError:
        return ChatSandboxStatus.UNKNOWN


def container_inspection(raw: Any) -> ChatSandboxInspection:
    """Read one ``docker container inspect`` object; a malformed one raises."""
    try:
        config = raw.get("Config") or {}
        labels = config.get("Labels") or {}
        mounts = raw.get("Mounts") or []
        state = raw.get("State") or {}
        network_settings = (raw.get("NetworkSettings") or {}).get("Networks") or {}
        networks = network_settings.keys()
        return ChatSandboxInspection(
            container_id=str(raw["Id"]),
            name=str(raw.get("Name") or "").removeprefix("/"),
            status=container_status(state),
            running=bool(state.get("Running")),
            # The exact reference passed to ``docker create``; ``Image`` is the resolved local layer
            # id, which cannot be compared with a registry digest.
            image=str(config.get("Image") or raw.get("Image") or ""),
            labels={str(key): str(value) for key, value in labels.items()},
            mounts=tuple(dict(mount) for mount in mounts),
            networks=tuple(sorted(str(network) for network in networks)),
            network_ids=tuple(
                sorted(
                    (
                        str(network),
                        str((endpoint or {}).get("NetworkID") or ""),
                    )
                    for network, endpoint in network_settings.items()
                )
            ),
            sandbox_runtime=str((raw.get("HostConfig") or {}).get("Runtime") or ""),
            tmpfs=tuple(
                sorted(str(path) for path in (raw.get("HostConfig") or {}).get("Tmpfs") or {})
            ),
            started_at=str(state.get("StartedAt") or ""),
        )
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
        raise SandboxError("Docker returned an invalid chat sandbox inspection") from exc
