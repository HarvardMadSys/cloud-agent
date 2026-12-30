"""Borrow a chat's live CLI process for a turn.

When the lease says a member's resident is ``live``, the runner first probes the sandbox
manager with no credential, which may only borrow, never open, a process. A refused probe
costs a process restart, seconds slower, and the sandbox manager logs what differed. The answer
to an accepted probe names what the process was started with, which its turn masks.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent_host.sandbox_manager_client import SandboxManagerError

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.launch.facets import ResidentLaunch


def probe_live_resident(
    supervisor: Any,
    *,
    lease: dict[str, Any],
    thread_id: str,
    token: str,
    launch: ResidentLaunch,
    call: Callable[..., dict[str, Any]] = lambda ask, *args, **kwargs: ask(*args, **kwargs),
) -> dict[str, Any] | None:
    """Borrow the member's live process if the lease says it has one, and return its descriptor.

    ``call`` makes the call to the sandbox manager, and hears its answer or its error. Without a
    descriptor, the caller rotates this member's grant and resumes its session.
    """
    if lease.get("resident_state") != "live":
        return None
    try:
        return call(
            supervisor.ensure_shared_resident,
            thread_id,
            token=token,
            launch=launch,
            borrow_only=True,
        )
    except SandboxManagerError:
        return None
