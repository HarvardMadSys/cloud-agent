"""Which CLI version an attempt runs, and why."""

from __future__ import annotations

from typing import Any

from cloud_agent.logging_utils import get_logger

logger = get_logger(__name__)

#: An agent update record (``agent_runner_policy.runtime_upgrades``) made by Admin's Update button.
KIND_UPDATE = "update"
#: One made by an admin's own choice of version; the Settings page shows it only if it fails.
KIND_SELECTION = "selection"


def resolve_runtime_version(
    *,
    runtime: str,
    thread_version: str | None,
    selected: dict[str, Any],
    available: dict[str, Any],
    host_default: dict[str, Any],
) -> str | None:
    """Which CLI version this attempt runs: its thread's, else the selected one, else the host's.

    Only for a thread that has no sandbox yet: one that has keeps its container's version. So
    ``thread_version`` is what an attempt was stamped with that never got as far as a sandbox, and no
    session was written with it. It, like a selection, falls through when this host lacks it, rather
    than parking the queue. ``None`` when the host never reported a version.
    """
    offered = available.get(runtime)
    if thread_version and (not isinstance(offered, list) or thread_version in offered):
        return thread_version
    if thread_version:
        logger.warning(
            "Runtime version of the thread's earlier attempts not offered by the claiming host",
            extra={
                "event": "agent_runtime_version_unavailable",
                "runtime": runtime,
                "thread_version": thread_version,
            },
        )
    choice = selected.get(runtime)
    if isinstance(choice, str) and choice:
        if isinstance(offered, list) and choice in offered:
            return choice
        logger.warning(
            "Runtime version selection not offered by the claiming host",
            extra={
                "event": "agent_runtime_version_unavailable",
                "runtime": runtime,
                "selected": choice,
            },
        )
    default = host_default.get(runtime)
    return default if isinstance(default, str) and default else None
