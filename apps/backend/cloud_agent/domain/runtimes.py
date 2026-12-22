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

    A thread keeps its version so its native session stays readable. A selection this host's image
    lacks falls through rather than parking the queue. ``None`` when the host never reported a
    version.
    """
    if thread_version:
        return thread_version
    choice = selected.get(runtime)
    if isinstance(choice, str) and choice:
        offered = available.get(runtime)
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
